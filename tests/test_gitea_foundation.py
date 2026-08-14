"""地基三件套的直接单测：有界传输 / TTL 缓存 / 访问判据。

这些性质在上层是"看不见"的——丢了 single-flight、少了上限、can_admin 判错，功能
照样跑通，只在并发或攻击下才现形。所以必须在这一层钉死，不能只靠间接覆盖。
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from blade_hub.gitea import transfer
from blade_hub.gitea.access import SkillsAccess
from blade_hub.gitea.ttl_cache import TtlCache


# ---------------------------------------------------------------------------
# transfer：上限必须在"读进内存"之前生效
# ---------------------------------------------------------------------------


def _transport(monkeypatch, chunks: list[bytes], status: int = 200):
    """把 transfer 内部的 client 换成读预设分片的 mock。"""
    read = {"count": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        async def stream():
            for c in chunks:
                read["count"] += 1
                yield c

        return httpx.Response(status, content=stream(), request=request)

    monkeypatch.setattr(
        transfer,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    return read


async def test_fetch_bounded_stops_reading_at_the_limit(monkeypatch):
    """超限要在读到那一片时就停——不能先把几个 G 收完再判断。

    分片必须大于 transfer 的读取粒度，否则 httpx 会把小片合并成一片交出来，
    整个上游早就被读干净了，这个断言也就测不到东西。
    """
    big = 100 * 1024
    read = _transport(monkeypatch, [b"a" * big, b"b" * big, b"c" * big])

    with pytest.raises(transfer.UpstreamTooLarge):
        await transfer.fetch_bounded("http://x/a.zip", token="t", max_bytes=150 * 1024)

    assert read["count"] < 3  # 没把剩下的读完


async def test_fetch_bounded_returns_content_within_limit(monkeypatch):
    _transport(monkeypatch, [b"hello", b"world"])
    got = await transfer.fetch_bounded("http://x/a.zip", token="t", max_bytes=1024)
    assert got == b"helloworld"


async def test_fetch_bounded_surfaces_upstream_status(monkeypatch):
    _transport(monkeypatch, [b""], status=404)
    with pytest.raises(transfer.UpstreamStatus) as exc:
        await transfer.fetch_bounded("http://x/a.zip", token="t", max_bytes=1024)
    assert exc.value.status == 404


async def test_open_stream_truncates_beyond_limit(monkeypatch):
    """流式路径超限时停止吐出，而不是继续替攻击者搬砖。"""
    big = 100 * 1024
    _transport(monkeypatch, [b"a" * big, b"b" * big, b"c" * big])
    upstream = await transfer.open_stream(
        "http://x/v.mp4", token="t", max_bytes=150 * 1024
    )
    body = b"".join([chunk async for chunk in upstream.body()])
    assert len(body) < 3 * big  # 没把整个上游吐完


# ---------------------------------------------------------------------------
# TtlCache：TTL / 有界 / single-flight 三个性质缺一不可
# ---------------------------------------------------------------------------


async def test_cache_coalesces_concurrent_misses():
    """并发 miss 只回源一次——没有它，一次流量突发就是 N 倍的上游调用。"""
    cache: TtlCache[str, str] = TtlCache(ttl_seconds=60, max_entries=8)
    calls = 0

    async def loader():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return "v", True

    got = await asyncio.gather(*(cache.get_or_load("k", loader) for _ in range(10)))

    assert got == ["v"] * 10
    assert calls == 1


async def test_cache_evicts_and_stays_bounded():
    """key 来自用户可控的仓库名；不设上限就是只涨不跌。"""
    cache: TtlCache[int, int] = TtlCache(ttl_seconds=60, max_entries=4)
    for i in range(50):
        cache.put(i, i)
    assert len(cache._entries) <= 4


async def test_cache_expires_and_drops_stale_entries():
    """过期条目要在下次写入时被清掉，而不是留着占名额——被删/改名的仓库再也不会
    回来覆盖自己的 key。"""
    cache: TtlCache[str, str] = TtlCache(ttl_seconds=-1, max_entries=8)
    cache.put("old", "v")
    assert cache.peek("old") is None
    cache.put("new", "v")
    assert list(cache._entries) == ["new"]


async def test_cache_does_not_store_uncacheable_results():
    """降级结果照常交给本次请求用，但不能当成 TTL 内的权威值。"""
    cache: TtlCache[str, str] = TtlCache(ttl_seconds=60, max_entries=8)

    async def degraded():
        return "partial", False

    assert await cache.get_or_load("k", degraded) == "partial"
    assert cache.peek("k") is None


async def test_cache_waiters_do_not_hang_when_loader_raises():
    """leader 抛错（含取消）时 future 必须落定，否则搭车的人永远挂着。"""
    cache: TtlCache[str, str] = TtlCache(ttl_seconds=60, max_entries=8)
    started = asyncio.Event()

    async def boom():
        started.set()
        await asyncio.sleep(0.01)
        raise RuntimeError("boom")

    leader = asyncio.create_task(cache.get_or_load("k", boom))
    await started.wait()
    follower = asyncio.create_task(cache.get_or_load("k", boom))

    with pytest.raises(RuntimeError):
        await leader
    assert await asyncio.wait_for(follower, timeout=1) is None


# ---------------------------------------------------------------------------
# can_write：写守卫与 DTO 的"能管理吗"必须同源
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "user, gitea_username, expected",
    [
        (None, None, False),            # 匿名 → admin token
        (object(), None, False),        # 已登录但 PAT 未配发 → 也降级到 admin token
        (object(), "alice", True),      # 真实用户带自己的 PAT
    ],
)
def test_can_write_requires_both_user_and_pat(user, gitea_username, expected):
    access = SkillsAccess(object(), "tok", user, gitea_username)  # type: ignore[arg-type]
    assert access.can_write is expected


async def test_cache_stores_negative_results():
    """loader 说"查过了、确实没有"时也要缓存——用 None 表示未命中会让这类 key
    每次都回源。"""
    cache: TtlCache[str, str] = TtlCache(ttl_seconds=60, max_entries=8)
    calls = 0

    async def absent():
        nonlocal calls
        calls += 1
        return None, True

    assert await cache.get_or_load("k", absent) is None
    assert await cache.get_or_load("k", absent) is None
    assert calls == 1


async def test_cancelling_one_waiter_does_not_abort_the_others():
    """搭车者被取消（比如客户端断开）不该把共享 future 一起取消，否则会连累所有
    其他等待者——而 loader 明明还在跑、而且很可能会成功。"""
    cache: TtlCache[str, str] = TtlCache(ttl_seconds=60, max_entries=8)
    started = asyncio.Event()

    async def slow():
        started.set()
        await asyncio.sleep(0.05)
        return "v", True

    leader = asyncio.create_task(cache.get_or_load("k", slow))
    await started.wait()
    doomed = asyncio.create_task(cache.get_or_load("k", slow))
    survivor = asyncio.create_task(cache.get_or_load("k", slow))
    await asyncio.sleep(0)  # 让两个搭车者都挂上去

    doomed.cancel()

    assert await leader == "v"
    assert await asyncio.wait_for(survivor, timeout=1) == "v"


async def test_clear_invalidates_loads_already_in_flight():
    """clear() 之前就启动的回源不许写回缓存——否则「删掉再重建同名资源」时，旧内容
    会被一个在途的旧回源重新填上，继续端出整整一个 TTL。"""
    cache: TtlCache[str, str] = TtlCache(ttl_seconds=60, max_entries=8)
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow():
        started.set()
        await release.wait()
        return "old", True

    task = asyncio.create_task(cache.get_or_load("k", slow))
    await started.wait()
    cache.clear()          # 模板被删除 / 重建
    release.set()

    assert await task == "old"      # 本次请求照常拿到结果
    assert cache.peek("k") is None  # 但它没有污染清空后的缓存


async def test_clear_does_not_break_single_flight_for_the_next_load():
    """clear() 之后新装上的 future 不能被旧 loader 的收尾摘掉。

    摘错了的话，single-flight 恰好在缓存被失效（上传/删除）时失灵——后续每个请求
    各自另起一轮回源，整个列表的上游请求成倍放大。
    """
    cache: TtlCache[str, str] = TtlCache(ttl_seconds=60, max_entries=8)
    old_started = asyncio.Event()
    old_release = asyncio.Event()
    new_started = asyncio.Event()
    new_release = asyncio.Event()
    loads = 0

    async def old():
        await old_release.wait()
        return "old", True

    async def new():
        nonlocal loads
        loads += 1
        new_started.set()
        await new_release.wait()
        return "new", True

    old_task = asyncio.create_task(cache.get_or_load("k", old))
    await asyncio.sleep(0)
    old_started.set()

    cache.clear()                                     # 上传/删除导致失效
    new_task = asyncio.create_task(cache.get_or_load("k", new))
    await new_started.wait()

    old_release.set()                                 # 旧 loader 现在才收尾
    await old_task

    # 旧 loader 收尾后，新的那把仍该在登记里——后来者应当搭车而不是另起一轮
    follower = asyncio.create_task(cache.get_or_load("k", new))
    await asyncio.sleep(0)
    new_release.set()

    assert await new_task == "new"
    assert await follower == "new"
    assert loads == 1
