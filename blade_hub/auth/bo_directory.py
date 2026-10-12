"""bo 目录接口客户端：一个人属于哪、在哪些 Team（docs/BH重构设计-skill权限 §8）。

Team 成员关系不在令牌里（数量无界、变更要即时），bh 按需向 bo 的
``GET /api/v1/internal/users/{sub}/memberships`` 查，按用户缓存 ``bo_directory_cache_ttl`` 秒。
列表稍滞后无妨：Gitea 那层的团队授权是实时的，bh 这里只决定"列表里显不显示"。

凭证复用 ``license_service_token``（bh 在 bo 里那把 bk- 服务密钥），OAuth 侧需给它加
``memberships:read`` scope。地址取内部投影的 oauth；两者任一为空 → 目录功能不启用，
所有查询返回 None，调用方按"无 Team"处理。

bo 不可达时返回上一次缓存（哪怕过期）；从没成功过就返回 None。404 表示 bo 不认识这个
sub（本地/mock 用户），也缓存，避免每请求都打一次。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx
from blade_auth_client import Assignment

from ..config import settings
from ..endpoints import optional_service_url

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TeamRef:
    id: str
    kind: str
    name: str
    role: str  # owner | member


@dataclass(frozen=True, slots=True)
class Memberships:
    sub: str
    pool_id: str
    org_id: str
    user_type: str
    status: str
    teams: tuple[TeamRef, ...]
    assignments: tuple[Assignment, ...]

    @property
    def team_ids(self) -> frozenset[str]:
        return frozenset(t.id for t in self.teams)


@dataclass(slots=True)
class _Entry:
    value: Memberships | None  # None = bo 明确说没有这个人（404），或从没成功过
    fetched_at: float
    ok: bool = True  # False = 上次刷新失败，value 是沿用的旧值；fetched_at 已按退避前移


# LRU：命中就挪到尾部，超过上限从头部淘汰。过期条目留着当"bo 不可达时的兜底"，
# 但总量有界，长跑进程服务再多用户也不会无限长。
_CACHE_MAX = 5000
_cache: OrderedDict[str, _Entry] = OrderedDict()
# 失效代数：任何 invalidate 都 +1，飞行中的请求带着旧代数回来就不写缓存，避免把失效前的
# 结果复活一整个 TTL。用一个全局计数而不是按用户记：按用户记会随 Team 变更事件无限
# 增长；全局计数的代价只是"别人失效时我恰好在飞行"这次结果不进缓存，下次再取。
_gen = 0
# 鉴权错误（密钥错 / 缺 scope）是配置问题，按时间节流记日志，与缓存有没有条目无关。
_AUTH_LOG_INTERVAL = 600.0
_auth_error_logged_at: float | None = None
# 刷新失败后的退避：这段时间内的普通查询直接返回旧值，不再打 bo。没有它，bo 一挂每个
# 请求都会等一次超时再记一次日志，正常流量变成重试风暴。
_FAIL_BACKOFF = 15.0
# 同一用户同时到达的多个冷/过期查询共用一次 bo 请求，别各打各的。
_inflight: dict[str, asyncio.Task[tuple[Memberships | None, bool]]] = {}  # None = 从没记过；别用 0.0，刚开机的机器 monotonic() 可能不到阈值


def directory_enabled() -> bool:
    return bool(optional_service_url("oauth") and settings.license_service_token.strip())


def _client() -> httpx.AsyncClient:
    # trust_env=False：内部服务调用，别被 shell 里的 HTTP(S)_PROXY 劫持（同 gitea_provisioning）。
    return httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=3.0), trust_env=False)


def _store(sub: str, entry: _Entry) -> None:
    _cache[sub] = entry
    _cache.move_to_end(sub)
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)


def _log_auth_error(status: int) -> None:
    global _auth_error_logged_at
    now = time.monotonic()
    if _auth_error_logged_at is None or now - _auth_error_logged_at >= _AUTH_LOG_INTERVAL:
        _auth_error_logged_at = now
        logger.error(
            "bo memberships 拒绝 %s：请给 bh 的服务密钥加 memberships:read 并确认渠道准入", status
        )


def _parse(sub: str, data: dict[str, Any]) -> Memberships:
    # 响应里的 sub 必须就是问的那个人：上游路由/缓存串了，别把别人的 Team 和管理身份记到他名下。
    got = data.get("sub")
    if got is not None and str(got) != sub:
        raise ValueError(f"sub mismatch: asked {sub}, got {got}")
    # teams / assignments 有值就必须是数组：别的形状说明协议对不上，当解析失败沿用旧值，
    # 不能悄悄变成"这个人没有 Team"把好缓存冲掉。
    for key in ("teams", "assignments"):
        if data.get(key) is not None and not isinstance(data[key], list):
            raise ValueError(f"{key} must be a list, got {type(data[key]).__name__}")
    teams: list[TeamRef] = []
    for t in data.get("teams") or []:
        # 每一项都要是带 id 的对象；坏一项整份响应就当解析失败，别悄悄少显示一个 Team。
        if not isinstance(t, dict) or not t.get("id"):
            raise ValueError(f"malformed team entry: {t!r}")
        teams.append(TeamRef(
            id=str(t["id"]),
            kind=str(t.get("kind", "team")),
            name=str(t.get("name", "")),
            role=str(t.get("role", "member")),
        ))
    assignments: list[Assignment] = []
    for a in data.get("assignments") or []:
        # 同 teams：每项必须是带 role / scope_type / scope_id 三个非空字符串的对象，
        # 不用 SDK 那个宽容的 list_from_claim（它会静默丢坏项，把管理身份藏掉）。
        if not isinstance(a, dict) or not all(isinstance(a.get(k), str) and a[k] for k in ("role", "scope_type", "scope_id")):
            raise ValueError(f"malformed assignment entry: {a!r}")
        assignments.append(Assignment(role=a["role"], scope_type=a["scope_type"], scope_id=a["scope_id"]))
    return Memberships(
        sub=sub,
        pool_id=str(data.get("pool_id") or ""),
        org_id=str(data.get("org_id") or ""),
        user_type=str(data.get("user_type") or ""),
        status=str(data.get("status") or ""),
        teams=tuple(teams),
        assignments=tuple(assignments),
    )


async def get_memberships(sub: str, *, force: bool = False) -> Memberships | None:
    """查某人的归属与 Team。缓存命中直接返回；未启用目录功能返回 None。"""
    return (await _lookup(sub, force))[0]


async def _lookup(sub: str, force: bool) -> tuple[Memberships | None, bool]:
    """(值, 这个值是不是 bo 的有效答复)。第二项为 False = bo 此刻答不上来，值是沿用的旧值或 None。

    是否有效由取数的那一次直接给出，不事后去缓存里猜：结果不一定进缓存
    （飞行期间被 invalidate），缓存里的也不一定是这一次的。
    """
    if not sub or not directory_enabled():
        return None, False
    now = time.monotonic()
    entry = _cache.get(sub)
    if entry is not None and not force and now - entry.fetched_at < settings.bo_directory_cache_ttl:
        _cache.move_to_end(sub)
        return entry.value, entry.ok
    task = _inflight.get(sub)
    if task is None or task.done():
        # done() 的守卫：上一次的 task 刚完成、清理还没跑到时，别把它的旧结果再发给新来的。
        # 代数和 entry 快照在同一时刻取，一起传进 task：task 真正开始跑之前若发生了 invalidate，
        # 它带的仍是旧代数，失败回退就不会把旧快照写回去。
        task = asyncio.ensure_future(_run_refresh(sub, entry, _gen))
        _inflight[sub] = task
    return await asyncio.shield(task)


class DirectoryUnavailable(Exception):
    """此刻拿不到 bo 的权威答复（未启用、不可达、报错）。"""


async def get_memberships_checked(sub: str, *, force: bool = False, stale_ok: bool = True) -> Memberships | None:
    """同 ``get_memberships``，但分得清"bo 说没有这个人"和"bo 此刻答不上来"。

    ``get_memberships`` 两种情况都可能返回 None。调用方要据此给用户提示或做授权判断时，
    混在一起会把"服务密钥没权限 / bo 挂了"说成"你的账号不可用"。

    - bo 有效答复：原样返回（None = bo 明确说没有这个人）。
    - bo 答不上来（未启用、不可达、被拒、报错）：
      force=True 一律抛 DirectoryUnavailable，绝不沿用旧值；
      force=False 有旧值就沿用（只读展示用），没有才抛；stale_ok=False 时不沿用，
      只认 TTL 内的有效答复（拿来提权的只读路径用：不多打 bo，也不靠旧答复放行）。
    """
    value, ok = await _lookup(sub, force)
    if ok or (not force and stale_ok and value is not None):
        return value
    raise DirectoryUnavailable


async def get_memberships_fresh(sub: str) -> Memberships | None:
    """给**授权判断**用：强制向 bo 取一次，取不到就抛，绝不沿用旧值。

    ``get_memberships`` 在 bo 故障时会一直返回上次的结果，拿来决定列表里显示什么没问题，
    拿来决定"这个人能不能做某件事"不行——被移出 Team / 停用的人会在 bo 故障期间一直有权。
    返回 None = bo 明确说没有这个人。
    """
    return await get_memberships_checked(sub, force=True)


async def _run_refresh(sub: str, entry: _Entry | None, gen: int) -> tuple[Memberships | None, bool]:
    try:
        return await _refresh(sub, entry, gen)
    finally:
        if _inflight.get(sub) is asyncio.current_task():
            _inflight.pop(sub, None)


async def _refresh(sub: str, entry: _Entry | None, gen: int) -> tuple[Memberships | None, bool]:
    """真正打 bo 的那一次；同一用户并发只跑一份（见 _inflight）。gen 是快照时的失效代数。"""

    def _fallback() -> tuple[Memberships | None, bool]:
        # 失败路径：先看有没有别的并发查询在我等待期间刷新成功了——有就用新的，别拿
        # 快照把它盖回去；没有就沿用旧值，并把下一次允许刷新的时间推后 _FAIL_BACKOFF。
        cur = _cache.get(sub)
        if cur is not None and cur.ok and (entry is None or cur.fetched_at > entry.fetched_at):
            return cur.value, True
        value = entry.value if entry is not None else None
        if _gen == gen:  # 等待期间被 invalidate 过就别把失效前的值写回去，只返回不缓存
            _store(sub, _Entry(value, time.monotonic() - settings.bo_directory_cache_ttl + _FAIL_BACKOFF, ok=False))
        return value, False

    url = f"{optional_service_url('oauth')}/api/v1/internal/users/{quote(sub, safe='')}/memberships"
    try:
        async with _client() as cli:
            resp = await cli.get(
                url, headers={"Authorization": f"Bearer {settings.license_service_token.strip()}"}
            )
    except httpx.HTTPError as exc:
        logger.warning("bo memberships 不可达 sub=%s: %s（沿用缓存，%.0fs 后再试）", sub, exc, _FAIL_BACKOFF)
        return _fallback()

    if resp.status_code == 404:
        value: Memberships | None = None
    elif resp.status_code == 200:
        try:
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError(f"top-level {type(data).__name__}, expected object")
            value = _parse(sub, data)
        except (ValueError, TypeError, AttributeError) as exc:
            logger.warning("bo memberships 响应无法解析 sub=%s: %s", sub, exc)
            return _fallback()
    else:
        # 除 404 外任何非 200（401/403 配置错、429 限流、5xx 故障、其它 4xx）都不能当
        # 成功解析——错误体解出来是个全空的 Memberships，会把好缓存冲掉。一律沿用旧值。
        if resp.status_code in (401, 403):
            _log_auth_error(resp.status_code)
        else:
            logger.warning("bo memberships %s sub=%s（沿用缓存）", resp.status_code, sub)
        return _fallback()

    if _gen != gen:
        # 请求飞行期间被 invalidate 过：结果已过期，不写缓存，下次调用重新取。
        return value, True
    _store(sub, _Entry(value, time.monotonic()))
    return value, True


def invalidate(sub: str | None = None) -> None:
    """Team 变更后让缓存立刻失效；不传 sub 清全部（测试/配置变更用）。
    同时推进失效代数，让飞行中的旧请求回来时不写缓存。"""
    global _gen
    if sub is None:
        _cache.clear()
        _inflight.clear()
    else:
        _cache.pop(sub, None)
        _inflight.pop(sub, None)  # 失效前开始的请求不再给后来者共用，后来者重新取
    _gen += 1


async def _get_json(method: str, path: str, **kw) -> Any | None:
    """打一次 bo 内部目录接口，失败（不可达 / 非 200 / 坏 JSON）一律 None。只给展示用。"""
    if not directory_enabled():
        return None
    url = f"{optional_service_url('oauth')}/api/v1/internal{path}"
    try:
        async with _client() as cli:
            resp = await cli.request(
                method, url, headers={"Authorization": f"Bearer {settings.license_service_token.strip()}"}, **kw
            )
        if resp.status_code != 200:
            logger.warning("bo 目录 %s %s → %s", method, path, resp.status_code)
            return None
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("bo 目录 %s %s 失败: %s", method, path, exc)
        return None
    return data


async def is_platform_admin(sub: str, pool_id: str) -> bool:
    """每次从 bo 当前数据库确认平台角色，不缓存、不信旧令牌。

    /users/resolve 现有协议已返回 role/status/pool_id；错误或坏响应抛出不可用，
    明确不存在、降权、停用或换渠道返回 False。
    """
    if not sub or not pool_id:
        return False
    data = await _get_json("POST", "/users/resolve", json={"subs": [sub]})
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise DirectoryUnavailable
    items = data["items"]
    if not items:
        return False
    if len(items) != 1 or not isinstance(items[0], dict) or items[0].get("id") != sub:
        raise DirectoryUnavailable
    item = items[0]
    if not all(isinstance(item.get(key), str) and item[key] for key in ("role", "status", "pool_id")):
        raise DirectoryUnavailable
    return (item["role"] == "superadmin" and item["status"] == "active"
            and item["pool_id"].casefold() == pool_id.casefold())


def _items(data: Any) -> list[dict]:
    """``{"items": [...]}`` 里的对象项；形状不对（版本错配等）按空处理，展示退回本地名字，不 500。"""
    items = data.get("items") if isinstance(data, dict) else None
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


async def display_names(subs: list[str]) -> dict[str, str]:
    """一批 sub → 显示名（bo /users/resolve，每次最多 200 个）。取不到的不在返回里，调用方退回用户名。

    ponytail: 不缓存，只给管理页展示用；访问量上来再按 sub 缓存。"""
    out: dict[str, str] = {}
    uniq = list(dict.fromkeys(s for s in subs if s))
    for i in range(0, len(uniq), 200):
        data = await _get_json("POST", "/users/resolve", json={"subs": uniq[i:i + 200]})
        for item in _items(data):
            if item.get("id") and item.get("display_name"):
                out[str(item["id"])] = str(item["display_name"])
    return out


_TEAM_LOOKUP_CONCURRENCY = 4
_TEAM_LOOKUP_BUDGET = 5.0  # 秒


async def team_names(team_ids: list[str]) -> dict[str, str]:
    """一批 Team id → 名字（逐个 bo /teams/:id，只查这一页审计里出现的）。取不到的不在返回里，调用方退回 id。"""
    uniq = list(dict.fromkeys(t.lower() for t in team_ids if t))
    if not uniq:
        return {}

    gate = asyncio.Semaphore(_TEAM_LOOKUP_CONCURRENCY)

    async def one(tid: str) -> tuple[str, str]:
        async with gate:
            data = await _get_json("GET", f"/teams/{quote(tid, safe='')}")
        team = data.get("team") if isinstance(data, dict) else None
        name = team.get("name") if isinstance(team, dict) else None
        return tid, name if isinstance(name, str) else ""

    # ponytail: 一页审计里不同的 Team 通常就几个，限 4 个并发逐个查；量大了再让 bo 出批量接口
    # 总共最多等 _TEAM_LOOKUP_BUDGET 秒：bo 卡住时审计页照样出来，没查到的退回 id
    tasks = [asyncio.create_task(one(t)) for t in uniq]
    done, pending = await asyncio.wait(tasks, timeout=_TEAM_LOOKUP_BUDGET)
    for t in pending:
        t.cancel()
    return {tid: name for tid, name in (t.result() for t in done if not t.exception()) if name}


async def dissolved_team_ids(org_id: str, *, max_pages: int = 20) -> set[str] | None:
    """这家公司在 bo 里已经解散的 Team（id 小写）。问不到返回 None。

    用 ``GET /internal/teams?org_id=``：bo 连已解散的也返回（带 deleted_at），以此为准——只认这个
    明确的"已解散"信号，不把 404 / 列表里查无当成解散（渠道准入配错时 bo 也回 404）。
    游标是最后一条的 updated_at（条件 >=，可能重复，按 id 去重）。
    """
    if not org_id or not directory_enabled():
        return None
    url = f"{optional_service_url('oauth')}/api/v1/internal/teams"
    headers = {"Authorization": f"Bearer {settings.license_service_token.strip()}"}
    out: set[str] = set()
    seen: set[str] = set()
    since: str | None = None
    try:
        async with _client() as cli:
            for _ in range(max_pages):
                # 取 bo 允许的最大页：游标是 updated_at >=，同一时刻的 Team 超过一页就会原地打转
                params = {"org_id": org_id, "limit": "2000", **({"updated_since": since} if since else {})}
                resp = await cli.get(url, headers=headers, params=params)
                if resp.status_code != 200:
                    if resp.status_code in (401, 403):
                        _log_auth_error(resp.status_code)
                    return None
                data = resp.json()
                items = data.get("items") if isinstance(data, dict) else None
                if not isinstance(items, list):
                    return None
                fresh = 0
                for t in items:
                    if not isinstance(t, dict) or not t.get("id"):
                        return None
                    tid = str(t["id"]).lower()
                    if tid not in seen:
                        seen.add(tid)
                        fresh += 1
                    if t.get("deleted_at"):
                        out.add(tid)
                if not data.get("has_more") or not items:
                    return out
                if fresh == 0:
                    # 一整页都是见过的（同一时刻的 Team 比一页还多）：游标推不动了。已看到的解散是真的，
                    # 照样返回——只会少删、不会多删；后面那些这一轮看不到，记一笔
                    logger.warning("bo teams 游标停滞 org=%s since=%s，本轮只处理已看到的", org_id, since)
                    return out
                since = str(items[-1].get("updated_at") or "") or None
                if since is None:
                    return out
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("bo teams 不可达 org=%s: %s", org_id, exc)
        return None
    return out
