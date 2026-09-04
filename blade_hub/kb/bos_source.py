"""网盘弱同步：bh 用**用户自己的** bo 令牌调 Blade OS 的文件接口，把网盘文件复制进库。

方向是 bh 拉 bos，不是 bos 推 bh：只在用户在场（点了「从网盘选择」/「刷新」）时发生，
不需要服务票、队列、对账。bos 侧零知识库代码，只是它本来就有的 /api/v1/files/*。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import HTTPException, Request, status

from ..auth import deps as auth_deps
from ..endpoints import optional_service_url

_TIMEOUT = 30.0
_MAX_BYTES = 50 * 1024 * 1024


class BosSourceError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(slots=True)
class BosStat:
    path: str
    name: str
    size: int
    mtime: int


class BosFiles:
    """一次请求内复用：base 来自内部投影 ``optional_service_url("os")``，token 原样转发用户的。"""

    def __init__(self, base: str, token: str | None) -> None:
        self.base = base.rstrip("/")
        self.token = token

    @classmethod
    def from_request(cls, request: Request) -> "BosFiles":
        base = optional_service_url("os")
        if not base:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "当前环境没有接入 Blade OS 网盘")
        auth = auth_deps.get_auth()
        token = auth_deps._extract_token(request, auth.config.cookie.name) if auth is not None else None
        return cls(base, token)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    async def _get(self, client: httpx.AsyncClient, endpoint: str, **params: Any) -> httpx.Response:
        try:
            r = await client.get(f"{self.base}/api/v1/files/{endpoint}", params=params, headers=self._headers())
        except httpx.HTTPError as exc:
            raise BosSourceError(f"连接 Blade OS 失败：{exc}") from exc
        if r.status_code == 404:
            raise BosSourceError("网盘里已不存在", status_code=404)
        if r.status_code in (401, 403):
            raise BosSourceError("没有访问网盘的权限，请重新登录", status_code=r.status_code)
        if r.status_code >= 400:
            raise BosSourceError(f"Blade OS 返回 {r.status_code}", status_code=r.status_code)
        return r

    async def list_dir(self, path: str, client: httpx.AsyncClient | None = None) -> dict:
        if client is not None:  # 展开目录树时复用同一个连接池，别每列一个目录就新建一个
            return (await self._get(client, "list", path=path)).json()
        async with self.client() as c:
            return (await self._get(c, "list", path=path)).json()

    async def stat_any(self, client: httpx.AsyncClient, path: str) -> dict:
        """stat 的原始结果（文件或目录都行；展开目录用）。"""
        return (await self._get(client, "stat", path=path)).json()

    async def stat(self, client: httpx.AsyncClient, path: str) -> BosStat:
        d = (await self._get(client, "stat", path=path)).json()
        if d.get("is_dir"):
            raise BosSourceError("是目录，不是文件", status_code=400)
        return BosStat(path=path, name=str(d.get("name") or path.rsplit("/", 1)[-1]), size=int(d.get("size") or 0), mtime=int(d.get("modified") or 0))

    async def download(self, client: httpx.AsyncClient, path: str, *, limit: int = _MAX_BYTES) -> bytes:
        """流式下载并封顶：limit 是调用方这一批剩余的预算（不超过单文件 50MB），按实际收到的字节数判。"""
        limit = min(limit, _MAX_BYTES)
        try:
            async with client.stream("GET", f"{self.base}/api/v1/files/download", params={"path": path}, headers=self._headers()) as resp:
                if resp.status_code == 404:
                    raise BosSourceError("网盘里已不存在", status_code=404)
                if resp.status_code >= 400:
                    raise BosSourceError(f"Blade OS 返回 {resp.status_code}", status_code=resp.status_code)
                buf = bytearray()
                async for part in resp.aiter_bytes():
                    buf.extend(part)
                    if len(buf) > limit:
                        if limit < _MAX_BYTES:
                            raise BosSourceError("整批超过 200MB 上限，剩余文件请分批加入", status_code=413)
                        raise BosSourceError("文件超过 50MB 上限", status_code=413)
                return bytes(buf)
        except httpx.HTTPError as exc:
            raise BosSourceError(f"连接 Blade OS 失败：{exc}") from exc

    def client(self) -> httpx.AsyncClient:
        # trust_env=False：内网调用带着用户令牌，不能因为环境里有 HTTP(S)_PROXY 就绕道代理
        # （同 solutions/blade_os.py 的做法）。
        return httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False)
