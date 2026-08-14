"""带 TTL、有界、并发合并的小缓存。

把三件事绑在一个类里是刻意的——它们缺一个就会出事，而分开写总有人只写一半：

- **TTL**：内容会变，缓存必须会过期。
- **有界 + 清过期**：key 来自用户可控的仓库名，被删/改名/失去可见性的 key 再也不会
  被访问到、也就永远不会被覆盖。不设上限就是只涨不跌，最终撑爆 worker。
- **single-flight**：冷启动或 TTL 刚过时，N 个并发请求会看到同一个 miss 并各自回源。
  信号量只能把这些重复工作排队，并不消除它。

**它不做权限**。缓存的是"这个仓库的内容"，与"谁能看到它"无关：调用方必须先用调用者
自己的凭证确认可见性，再来问缓存。因人而异的字段一律不进来。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Hashable
from typing import Generic, TypeVar

logger = logging.getLogger(__name__)

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")

# 「没这条」与「这条的值就是 None」必须分得开。loader 可以明确地说"这个 key 查过了、
# 确实没有可用内容"（比如仓库里根本没有合法 manifest）——那是个稳定事实，值得缓存；
# 用 None 表示"未命中"就会让这类 key 每次请求都重新回源一遍。
_MISS = object()


class TtlCache(Generic[K, V]):
    def __init__(self, *, ttl_seconds: float, max_entries: int):
        self._ttl = ttl_seconds
        self._max = max_entries
        self._entries: dict[K, tuple[float, V]] = {}
        self._inflight: dict[K, asyncio.Future] = {}
        # 失效代数：clear() 递增它，在途的回源结果如果诞生于上一代就不许写回。
        self._generation = 0

    def clear(self) -> None:
        """清空缓存。

        只清 entries 是不够的：clear() 之前就启动的回源仍在跑，它稍后会 put() 回来，
        把刚清掉的缓存重新填上。删除模板后立刻重建同名 slug 时，key 里是分支名而不是
        commit sha，于是旧 manifest 会被继续端出整整一个 TTL。递增代数把那些结果作废。
        """
        self._entries.clear()
        self._inflight.clear()
        self._generation += 1

    def _lookup(self, key: K) -> object:
        """命中返回值本身（可能是 None），未命中/过期返回 _MISS。"""
        hit = self._entries.get(key)
        if hit is None or time.monotonic() - hit[0] > self._ttl:
            return _MISS
        return hit[1]

    def peek(self, key: K) -> V | None:
        """便捷读法：分不清"没有"和"值是 None"，只给不在乎这个区别的调用方用。"""
        found = self._lookup(key)
        return None if found is _MISS else found  # type: ignore[return-value]

    def put(self, key: K, value: V | None) -> None:
        now = time.monotonic()
        # 顺手清过期：否则再也不会被访问的 key 会一直占着名额
        for stale in [k for k, (ts, _) in self._entries.items() if now - ts > self._ttl]:
            self._entries.pop(stale, None)
        # dict 保插入序，超限弹最老的
        while len(self._entries) >= self._max:
            self._entries.pop(next(iter(self._entries)), None)
        self._entries[key] = (now, value)

    async def get_or_load(
        self, key: K, loader: Callable[[], Awaitable[tuple[V | None, bool]]]
    ) -> V | None:
        """命中就返回；否则调 loader，并让同 key 的并发调用共享这一次。

        ``loader`` 返回 ``(值, 是否可缓存)``——读取降级（少了一部分内容）时仍要把结果
        交给本次请求用，但不能当成 TTL 内的权威值。
        """
        found = self._lookup(key)
        if found is not _MISS:
            return found  # type: ignore[return-value]

        inflight = self._inflight.get(key)
        if inflight is not None:
            # shield 是必须的：直接 await 这个共享 future 时，任何一个搭车者被取消
            # （比如客户端断开）都会把取消传进 future 本身，于是**其他所有**搭车者
            # 跟着被取消——尽管 loader 还在跑、而且很可能会成功。
            return await asyncio.shield(inflight)

        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._inflight[key] = fut
        generation = self._generation
        try:
            value, cacheable = await loader()
        except BaseException:
            # 含 CancelledError：必须把 future 落定，否则搭车的人永远挂着
            if not fut.done():
                fut.set_result(None)
            raise
        else:
            # 注意：value 为 None 时也要存——那代表"查过了、确实没有"，
            # 不存的话这个 key 会被反复回源。是否值得缓存由 loader 用
            # cacheable 表态，不由值是不是 None 决定。
            # generation 变了说明期间有人 clear 过：这份结果属于旧世界，只交给本次
            # 请求用，不许写回缓存——否则删除后立刻重建同名 slug 时，旧 manifest 会被
            # 一个「clear 之前就已启动」的回源重新填回来，继续端出整整一个 TTL。
            if cacheable and generation == self._generation:
                self.put(key, value)
            if not fut.done():
                fut.set_result(value)
            return value
        finally:
            # 只摘掉**自己**那把。clear() 会把登记清空，随后的请求可能已经为同一个 key
            # 装上了新的 future；无条件 pop 会把那把新的摘掉，于是后续请求各自另起一轮
            # 回源——single-flight 恰好在缓存被失效（上传/删除）时失灵，整个列表的
            # manifest/tree 请求成倍放大。
            if self._inflight.get(key) is fut:
                self._inflight.pop(key, None)
