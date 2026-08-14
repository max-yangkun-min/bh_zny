"""从 Gitea 搬字节的唯一入口——**有界 + 流式**。

为什么要单独一层：Gitea 里的内容是用户可控的（用户对自己 namespace 下的 repo 有写
权限，还能绕过应用的上传上限直接 git push）。任何"先 `await client.get(...)` 拿到
完整响应体、再检查大小"的写法都已经把内存吃进去了，检查形同虚设；任何忘了检查的
路径就是一个 OOM 入口。

所以：所有把 Gitea 字节搬给调用方的路径都必须过这里，且**必须显式给出上限**——
`max_bytes` 没有默认值，写不出"忘了限制"的代码。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

import httpx

from ..config import settings

logger = logging.getLogger(__name__)

# 单次读取的分片大小。够大以免 syscall 太碎，够小以免单片就撑爆内存。
_CHUNK_BYTES = 64 * 1024


class UpstreamTooLarge(Exception):
    """上游内容超过调用方给定的上限。"""


class UpstreamUnavailable(Exception):
    """连不上 Gitea / 传输中断。"""


class UpstreamStatus(Exception):
    """上游返回了非预期状态码。``status`` 是原始状态码。"""

    def __init__(self, status: int):
        super().__init__(f"upstream status {status}")
        self.status = status


def _client() -> httpx.AsyncClient:
    # trust_env=False：不吃系统代理，内网 gitea 不该被 HTTP_PROXY 劫走。
    return httpx.AsyncClient(trust_env=False, timeout=settings.gitea_http_timeout)


async def fetch_bounded(url: str, *, token: str, max_bytes: int) -> bytes:
    """完整取回一段字节，但**边读边计数**，超过 max_bytes 立刻中断并抛。

    给"必须拿到完整内容才能干活"的场景用（例如下载归档要整包重打包）。与先
    `.content` 后判断的区别是：这里最多只会驻留 max_bytes，几个 G 的响应在读到
    上限那一刻就被掐断，不会先落进内存。
    """
    buf = bytearray()
    try:
        async with _client() as client:
            async with client.stream(
                "GET", url, headers={"Authorization": f"token {token}"}
            ) as upstream:
                if upstream.status_code != 200:
                    raise UpstreamStatus(upstream.status_code)
                async for chunk in upstream.aiter_bytes(_CHUNK_BYTES):
                    buf.extend(chunk)
                    if len(buf) > max_bytes:
                        raise UpstreamTooLarge(f"> {max_bytes} bytes")
    except httpx.HTTPError as exc:
        raise UpstreamUnavailable(str(exc)) from exc
    return bytes(buf)


class StreamedUpstream:
    """已经拿到响应头、body 待迭代的上游响应。

    调用方先看 `status` / `headers` 决定怎么回，再把 `body()` 交给
    StreamingResponse。连接由 `body()` 迭代结束时关闭；若决定不用，必须 `close()`。
    """

    def __init__(self, client: httpx.AsyncClient, response: httpx.Response, max_bytes: int):
        self._client = client
        self._response = response
        self._max_bytes = max_bytes

    @property
    def status(self) -> int:
        return self._response.status_code

    @property
    def headers(self) -> httpx.Headers:
        return self._response.headers

    async def close(self) -> None:
        await self._response.aclose()
        await self._client.aclose()

    async def body(self) -> AsyncIterator[bytes]:
        sent = 0
        try:
            async for chunk in self._response.aiter_bytes(_CHUNK_BYTES):
                sent += len(chunk)
                if sent > self._max_bytes:
                    # 已经吐出去的收不回来，但要停在这里——继续读只是替攻击者搬砖。
                    logger.warning(
                        "上游内容超过 %d 字节，中断传输 %s", self._max_bytes, self._response.url
                    )
                    return
                yield chunk
        finally:
            await self.close()


async def open_stream(
    url: str, *, token: str, max_bytes: int, extra_headers: dict[str, str] | None = None
) -> StreamedUpstream:
    """打开一个流式上游响应。调用方负责 `close()` 或迭代 `body()`。

    `extra_headers` 用来透传 Range——素材要支持拖动进度条。
    """
    headers = {"Authorization": f"token {token}"}
    if extra_headers:
        headers.update(extra_headers)
    client = _client()
    try:
        response = await client.send(
            client.build_request("GET", url, headers=headers), stream=True
        )
    except httpx.HTTPError as exc:
        await client.aclose()
        raise UpstreamUnavailable(str(exc)) from exc
    return StreamedUpstream(client, response, max_bytes)
