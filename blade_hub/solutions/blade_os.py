"""解决方案部署 → blade-os 集成客户端。

「上线/部署」一个 install_required 的解决方案 = 调 blade-os 的统一服务上线接口
``POST /api/v1/services/managed``(spec 260623-unified-service-lifecycle),kind=deployment。
blade-os 拿到 solution_id + registry_base 后,自己回拉本服务的归档
(``GET {registry_base}/api/solutions/{org}/{name}/download``)、解 compose、起容器、探活。

本模块只负责"把请求发过去 + 把状态读回来",不持有部署状态——blade-os 以
(kind=deployment, name="org/name") 单实例托管,本服务按 name 查回即可,无需自建表。
"""

from __future__ import annotations

import logging

import httpx

from ..config import settings
from ..endpoints import optional_service_url

logger = logging.getLogger(__name__)

_KIND = "deployment"
_ICON_DATA_MAX_BYTES = 512 * 1024  # 与 blade-os apps/install 的 icon.data 上限一致


class BladeOsError(RuntimeError):
    """调 blade-os 失败(不可达 / 非预期响应)。路由层映射成 502/503。"""


class BladeOsNotConfigured(BladeOsError):
    """内部投影里没有 blade-os 地址——部署能力整体关闭。"""


def deployment_name(org: str, name: str) -> str:
    return f"{org}/{name}"


def _client() -> httpx.AsyncClient:
    """service-token 客户端——仅用于「读共享托管状态 / 上线下线」这类系统级编排
    (deploy/list/find/teardown),不用于按用户安装(那是用户隔离的,见 _user_client)。"""
    base_url = optional_service_url("os")
    if not base_url:
        raise BladeOsNotConfigured("blade-os 部署能力未配置(缺 BLADE_SERVICE_OS_URL)")
    headers = {}
    if settings.blade_os_service_token.strip():
        headers["Authorization"] = f"Bearer {settings.blade_os_service_token.strip()}"
    return httpx.AsyncClient(
        base_url=base_url,
        headers=headers,
        timeout=settings.blade_os_http_timeout,
        trust_env=False,
    )


def _user_client(user_token: str) -> httpx.AsyncClient:
    """用「用户自己的 blade-oauth PAT」调 blade-os——per-user 安装/卸载走这个。

    blade-os 据 Bearer 令牌中心化解析出用户身份并做用户隔离(install 落到该用户自己
    的桌面),所以**不传 username、不用 service token**(统一身份 + 用户隔离)。
    """
    base_url = optional_service_url("os")
    if not base_url:
        raise BladeOsNotConfigured("blade-os 部署能力未配置(缺 BLADE_SERVICE_OS_URL)")
    if not (user_token or "").strip():
        raise BladeOsError("缺少用户身份令牌(blade-oauth PAT),无法按用户安装应用")
    return httpx.AsyncClient(
        base_url=base_url,
        headers={"Authorization": f"Bearer {user_token.strip()}"},
        timeout=settings.blade_os_http_timeout,
        trust_env=False,
    )


async def deploy(org: str, name: str, *, registry_base: str, title: str) -> dict:
    """上线:POST /api/v1/services/managed。blade-os 幂等——已 running 直接回现有行。"""
    body = {
        "kind": _KIND,
        "origin": "solution",  # 来源:解决方案(区别于软件工厂应用 app)
        "name": deployment_name(org, name),
        "title": title,
        "spec": {
            "solution_id": deployment_name(org, name),
            "registry_base": registry_base.rstrip("/"),
        },
    }
    async with _client() as client:
        try:
            resp = await client.post("/api/v1/services/managed", json=body)
        except httpx.HTTPError as exc:
            raise BladeOsError(f"blade-os 不可达: {exc}") from exc
    if resp.status_code not in (200, 201, 202):
        raise BladeOsError(f"blade-os 部署响应 {resp.status_code}: {resp.text[:200]}")
    return resp.json()


async def deploy_external(org: str, name: str, *, external_url: str, title: str) -> dict:
    """「界面+skill」方案的假上线:登记一条 kind=external 托管(立即 running,无容器)。

    external_url 指向 blade-agent 里该 solution 的对话页;blade-os external driver
    不起容器、不探活,登记即上线。下线/安装与服务型完全一致。
    """
    body = {
        "kind": "external",
        "origin": "solution",
        "name": deployment_name(org, name),
        "title": title,
        "spec": {"external_url": external_url, "open_in": "window"},
    }
    async with _client() as client:
        try:
            resp = await client.post("/api/v1/services/managed", json=body)
        except httpx.HTTPError as exc:
            raise BladeOsError(f"blade-os 不可达: {exc}") from exc
    if resp.status_code not in (200, 201, 202):
        raise BladeOsError(f"blade-os 假上线响应 {resp.status_code}: {resp.text[:200]}")
    return resp.json()


async def list_deployments() -> list[dict]:
    """拉回所有 kind=deployment 的托管行(列表页一次性 enrich 用)。"""
    async with _client() as client:
        try:
            resp = await client.get("/api/v1/services/managed", params={"kind": _KIND})
        except httpx.HTTPError as exc:
            raise BladeOsError(f"blade-os 不可达: {exc}") from exc
    if resp.status_code != 200:
        raise BladeOsError(f"blade-os 列表响应 {resp.status_code}: {resp.text[:200]}")
    rows = resp.json()
    return rows if isinstance(rows, list) else []


async def list_services() -> list[dict]:
    """拉回所有托管行(不限 kind:deployment + external 假上线都含)。"""
    async with _client() as client:
        try:
            resp = await client.get("/api/v1/services/managed")
        except httpx.HTTPError as exc:
            raise BladeOsError(f"blade-os 不可达: {exc}") from exc
    if resp.status_code != 200:
        raise BladeOsError(f"blade-os 列表响应 {resp.status_code}: {resp.text[:200]}")
    rows = resp.json()
    return rows if isinstance(rows, list) else []


async def find_deployment(org: str, name: str) -> dict | None:
    """按 name 查回当前托管行(deployment 或 external 假上线);不存在返 None。"""
    target = deployment_name(org, name)
    for row in await list_services():
        # 必须同时匹配 origin=solution:同名但来源不同的托管行(如软件工厂应用)不是本方案的,
        # 误返回会显示错误 service_url、甚至让 teardown 拆掉无关服务。
        if row.get("name") == target and row.get("origin") == "solution":
            return row
    return None


def app_id_for(org: str, name: str, *, user_key: str | int) -> str:
    """解决方案 → 某用户在 blade-os 上的桌面 app id(满足 ^[a-z][a-z0-9-]{1,63}$)。

    blade-os 的 ``app_id`` 是**全局唯一**键,故按用户加 ``-u<key>`` 后缀做隔离:
    不同用户装同一方案得到不同 app_id,互不冲突;同一用户 install/uninstall
    用同一 ``user_key`` 算出同一 id,成对匹配。
    """
    import hashlib
    import re

    slug = re.sub(r"[^a-z0-9]+", "-", f"{org}-{name}".lower()).strip("-") or "solution"
    suffix = re.sub(r"[^a-z0-9]+", "", str(user_key).lower()) or "0"
    # 加 org/name 原文的稳定短哈希消歧:否则 `acme/foo.bar` 与 `acme/foo-bar` 归一化后
    # slug 相同 → 同一 app_id,互相覆盖/误卸载。同一方案 install/uninstall 哈希一致,仍成对。
    h = hashlib.sha1(f"{org}/{name}".encode()).hexdigest()[:6]
    head = f"sol-{slug}-{h}"[: 64 - len(suffix) - 2]  # 预留 "-u<suffix>",总长不超 64
    return f"{head}-u{suffix}"


def host_placeholder_url(url: str) -> str:
    """把外链里的 localhost/127.0.0.1/0.0.0.0 换成 ``{HOST}`` 占位。

    blade-os 桌面 launchApp 的 resolveExternalUrl 会把 ``{HOST}`` 按当前浏览器
    hostname 还原 → 跨机访问也能点开(方案 deploy/meta 常把 service_url 写死 localhost)。
    端口/路径不变;非 localhost 原样返回。
    """
    from urllib.parse import urlsplit, urlunsplit

    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if parts.hostname in ("localhost", "127.0.0.1", "0.0.0.0"):
        netloc = "{HOST}" + (f":{parts.port}" if parts.port else "")
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return url


async def install_app_for_user(
    *, user_token: str, app_id: str, title: str, external_url: str,
    open_in: str = "newTab", logo: tuple[bytes, str] | None = None,
) -> None:
    """以用户自己的 blade-oauth PAT 把指向 service_url 的外链 app 装到该用户的 blade-os。

    身份与隔离都由 blade-os 据 Bearer 令牌决定(用户隔离),这里不传 username。
    ``open_in`` 默认 ``newTab``——solution 应用(界面+skill 对话页 / 自定义前端 / 服务)
    都在新浏览器窗口/标签里整页打开,不嵌进 blade-os 桌面的 iframe 窗口(整页体验更稳)。
    ``logo`` 给定 (bytes, mime) 且不超 512KB 时,作为 app 图标(icon.data);
    否则回退到首字母文字图标。
    """
    import base64

    if logo and logo[0] and len(logo[0]) <= _ICON_DATA_MAX_BYTES:
        data, mime = logo
        icon = {"data": base64.b64encode(data).decode("ascii"), "mime": mime}
    else:
        icon = {"text": (title or "S")[:1]}
    body = {
        "type": "external",
        "id": app_id,
        "title": title,
        "icon": icon,
        "externalUrl": host_placeholder_url(external_url),  # localhost → {HOST}(跨机可达)
        "openIn": open_in,
    }
    async with _user_client(user_token) as client:
        try:
            resp = await client.post("/api/v1/apps/install", json=body)
        except httpx.HTTPError as exc:
            raise BladeOsError(f"blade-os 不可达: {exc}") from exc
    if resp.status_code not in (200, 201):
        raise BladeOsError(f"安装到 blade-os 失败 {resp.status_code}: {resp.text[:200]}")


async def uninstall_app_for_user(*, user_token: str, app_id: str) -> None:
    """以用户自己的 PAT 从其 blade-os 卸载该外链 app。404 视为已不存在。"""
    async with _user_client(user_token) as client:
        try:
            resp = await client.delete(f"/api/v1/apps/{app_id}")
        except httpx.HTTPError as exc:
            raise BladeOsError(f"blade-os 不可达: {exc}") from exc
    if resp.status_code not in (200, 204, 404):
        raise BladeOsError(f"从 blade-os 卸载失败 {resp.status_code}: {resp.text[:200]}")


def _icon_payload(title: str, logo: tuple[bytes, str] | None) -> dict:
    import base64

    if logo and logo[0] and len(logo[0]) <= _ICON_DATA_MAX_BYTES:
        data, mime = logo
        return {"data": base64.b64encode(data).decode("ascii"), "mime": mime}
    return {"text": (title or "S")[:1]}


async def install_app_for_target_user(
    *, username: str, app_id: str, title: str, external_url: str,
    open_in: str = "newTab", logo: tuple[bytes, str] | None = None,
) -> None:
    """**service token 代指定用户**（username）把外链 app 装到 TA 的 blade-os 桌面。

    上线 fan-out 用：管理员上线时给所有已安装该方案的用户补图标——拿不到各自的
    blade-oauth token，故走 service token + username（bos ``_resolve_target_user`` 代理）。
    """
    body = {
        "type": "external",
        "id": app_id,
        "title": title,
        "icon": _icon_payload(title, logo),
        "externalUrl": host_placeholder_url(external_url),
        "openIn": open_in,
        "username": username,  # service token 代该用户安装
    }
    async with _client() as client:
        try:
            resp = await client.post("/api/v1/apps/install", json=body)
        except httpx.HTTPError as exc:
            raise BladeOsError(f"blade-os 不可达: {exc}") from exc
    if resp.status_code not in (200, 201):
        raise BladeOsError(f"代装到 blade-os 失败 {resp.status_code}: {resp.text[:200]}")


async def uninstall_app_for_target_user(*, username: str, app_id: str) -> None:
    """**service token 代指定用户**从其 blade-os 桌面卸载该外链 app（下线 fan-out）。404 视为已不存在。"""
    async with _client() as client:
        try:
            resp = await client.delete(
                f"/api/v1/apps/{app_id}", params={"username": username}
            )
        except httpx.HTTPError as exc:
            raise BladeOsError(f"blade-os 不可达: {exc}") from exc
    if resp.status_code not in (200, 204, 404):
        raise BladeOsError(f"代卸从 blade-os 失败 {resp.status_code}: {resp.text[:200]}")


async def teardown(blade_os_id: str) -> None:
    """下线/拆除:DELETE /api/v1/services/managed/{id}。"""
    async with _client() as client:
        try:
            resp = await client.delete(f"/api/v1/services/managed/{blade_os_id}")
        except httpx.HTTPError as exc:
            raise BladeOsError(f"blade-os 不可达: {exc}") from exc
    if resp.status_code not in (200, 202, 204, 404):
        raise BladeOsError(f"blade-os 下线响应 {resp.status_code}: {resp.text[:200]}")
