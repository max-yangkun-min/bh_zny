"""skill 分享范围：记账（skill_scopes）+ 同步到 Gitea 团队。

分享 = 把公司 org 里的仓库加进 bo 投影的团队：Team → ``t-<id>``，公司 → ``all``。
可写再多加进对应的写团队（``t-<id>-rw`` / ``all-rw``，bo 投影，成员与只读团队相同）——
Gitea 的团队权限是团队级的，同一个范围要一读一写两个团队，仓库加进哪个决定这个范围对它
是只读还是可写。可写的仓库两个团队都在：降级只撤写团队，读不断。
仓库不动、id 不变、owner 不变。全程用 bh 的 admin token——owner 只是仓库的协作者，
动不了 org 的团队。

**调用方（路由）要先判好的事**，这里不重复判：调用者有权分享这个 skill；
``scope_id`` 是 bo 里真实存在、未解散、且属于仓库所在公司的 Team。这里只保证
不会把仓库加进别的 org 的团队（团队只在仓库所在的 org 里找）。

顺序——任何一步失败，都只会停在"账上有、Gitea 里没授权"这一侧，绝不反过来：
  动手之前先核对仓库没被同名顶替（Gitea 的团队接口按名字寻址）；动手之后再核对一次，
  若途中被顶替，让 Gitea 对齐替身自己的账。
  授权：先记账并提交，再动 Gitea；Gitea 失败时先撤掉 Gitea 那边（响应丢了不代表没
        生效），撤成功才把刚记的那行删掉，撤不掉就留着。
  撤回：先动 Gitea，再销账。
  升级（可读→可写）：先把账改成可写，再加写团队；失败时撤写团队成功才把账改回可读。
  降级（可写→可读）：先撤写团队，再改账。
  —— 账上的档位只会比 Gitea 高，不会比 Gitea 低。
账上多出来的行用户看得见、能再撤一次；Gitea 里多出来的授权没人知道，所以不允许。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re

from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from .gitea import service as gitea_service
from .gitea.client import GiteaClient
from .gitea.errors import GiteaError, GiteaNotFound
from .gitea.models import GiteaRepo
from .skill_acl_models import SkillScope

logger = logging.getLogger(__name__)

SCOPE_TYPES = ("team", "org")
PERMISSIONS = ("read", "write")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


# 同一个名字（org/repo）上的动作串行做——按名字不按 id，因为 Gitea 的接口按名字
# 寻址，同名替换前后的两个仓库动的是同一个地方。不串行的话，重叠的"撤回 + 重复授权"会交错成：
# 撤回先把 Gitea 撤了 → 授权看到行还在、把 Gitea 又授上 → 撤回把行删了，
# 结果 Gitea 授着权、账上没有。
# ponytail: 进程内锁，bh 是单进程 uvicorn；起多 worker / 多实例时换成数据库行锁
# （PG: SELECT ... FOR UPDATE 一张按 repo_id 的锁表）。
_locks: dict[tuple[str, str], tuple[asyncio.Lock, int]] = {}


@contextlib.asynccontextmanager
async def name_lock(org: str, repo_name: str):
    """按名字（org/repo，不分大小写）串行。分享 / 撤回、公司 skill 的新建 / 删除都走它：
    这些动作在 Gitea 那边都按名字寻址，又都用 admin token，必须互相排队，
    否则"核对的是甲、动手时名字下已经是乙"。"""
    key = (org.lower(), repo_name.lower())
    lock, n = _locks.get(key) or (asyncio.Lock(), 0)
    _locks[key] = (lock, n + 1)
    try:
        async with lock:
            yield
    finally:
        lock, n = _locks[key]
        if n <= 1:
            del _locks[key]
        else:
            _locks[key] = (lock, n - 1)


def _serialized(repo: GiteaRepo):
    return name_lock(repo.owner_login, repo.name)


class ScopeError(Exception):
    """分享做不成，原因可以直接给用户看。"""


class _Replaced(ScopeError):
    """调用方手里的仓库已经不是这个名字现在对应的那个了。"""


_CHANGED = "这个 skill 刚刚发生了变化，请刷新后重试"
NO_WRITE_TEAM = "这个范围还不支持「可写」：统一登录服务还没投影可写团队（需升级统一登录服务），先用「可读」"


def write_team(read_team: str) -> str:
    """只读团队对应的写团队名，与 bo 的 GiteaWriteTeam 一致。"""
    return read_team + "-rw"


def _normalize(repo: GiteaRepo, scope_type: str, scope_id: str) -> tuple[str, str, str]:
    """校验并规范化，返回 (仓库对外名, 规范 scope_id, Gitea 团队名)。

    scope_id 统一小写、Team 必须是完整 uuid：团队名只取 uuid 前 12 位，不规范化的话
    同一个团队能对上无数种写法，各记一行，撤掉一行就把别的行架空了。
    """
    if scope_type not in SCOPE_TYPES:
        raise ScopeError(f"不支持的范围类型：{scope_type}")
    org = repo.owner_login
    name = gitea_service.from_gitea_repo(repo.name)
    if not gitea_service.is_company_org(org) or name is None:
        raise ScopeError("只有公司名下的 skill 才能分享")
    sid = scope_id.strip().lower()
    if scope_type == "org":
        if gitea_service.company_org_slug(sid) != org.lower():
            raise ScopeError("不能分享到别的公司")
        return name, sid, gitea_service.COMPANY_ALL_TEAM
    if not _UUID.fullmatch(sid):
        raise ScopeError("无效的 Team")
    return name, sid, gitea_service.team_slug(sid)


def _target(repo_id: int, scope_type: str, scope_id: str):
    return select(SkillScope).where(
        SkillScope.repo_id == repo_id,
        SkillScope.scope_type == scope_type,
        SkillScope.scope_id == scope_id,
    )


async def _delete(session: AsyncSession, stmt) -> None:
    rows = (await session.exec(stmt)).all()
    for r in rows:
        await session.delete(r)
    if rows:
        await session.commit()


async def _is_current(client: GiteaClient, admin_token: str, repo: GiteaRepo) -> bool:
    """调用方手里的仓库还是不是这个名字现在对应的那个（没被删、没被同名替换）。"""
    now = await client.get_repo(repo.owner_login, repo.name, token=admin_token)
    return now is not None and now.id == repo.id


async def _align_with_books(
    session: AsyncSession, client: GiteaClient, admin_token: str,
    team_id: int, write_id: int | None, repo: GiteaRepo, scope_type: str, sid: str,
) -> None:
    """名字在操作途中被别的仓库顶替了：我们按名字动的那一下落在了替身上。

    让 Gitea 回到替身自己的账：替身账上有这个范围就保证授着（可写的连写团队一起），
    没有就保证两个团队都没授。
    """
    org = repo.owner_login
    # 对齐这一下也是按名字动的，动完要确认名字下还是刚才对照的那个仓库；又换了就重来。
    # 有界：每多一轮都要求有人在几毫秒内把仓库再删建一次。
    for _ in range(3):
        now = await client.get_repo(org, repo.name, token=admin_token)
        if now is None:
            return  # 名字下已经没有仓库，不可能授着权
        row = (await session.exec(_target(now.id, scope_type, sid))).first()
        if row is not None:
            await client.add_team_repo(team_id, org, repo.name, token=admin_token)
        else:
            await client.remove_team_repo(team_id, org, repo.name, token=admin_token)
        if write_id is not None:
            if row is not None and row.permission == "write":
                await client.add_team_repo(write_id, org, repo.name, token=admin_token)
            else:
                await client.remove_team_repo(write_id, org, repo.name, token=admin_token)
        after = await client.get_repo(org, repo.name, token=admin_token)
        if after is None or after.id == now.id:
            return
    raise GiteaError(0, f"{org}/{repo.name} 在分享操作期间被反复重建，无法确认授权状态")


async def _set_permission(session: AsyncSession, row: SkillScope, permission: str) -> None:
    row.permission = permission
    session.add(row)
    await session.commit()


async def _remove_quietly(client: GiteaClient, team_id: int, org: str, name: str, token: str) -> None:
    """撤掉；仓库 / 团队已经没了算撤成功。"""
    try:
        await client.remove_team_repo(team_id, org, name, token=token)
    except GiteaNotFound:
        pass


async def grant(
    session: AsyncSession, client: GiteaClient, admin_token: str, repo: GiteaRepo, *,
    scope_type: str, scope_id: str, permission: str, granted_by: str,
    still_allowed=None,
) -> str | None:
    """分享到一个 Team 或公司，或改已有范围的档位（可读 / 可写）。重复分享、并发分享都幂等。
    Gitea 调用失败原样抛出。返回改之前的档位（新分享为 None），审计用。"""
    name, sid, team = _normalize(repo, scope_type, scope_id)
    if permission not in PERMISSIONS:
        raise ScopeError(f"不支持的权限：{permission}")
    org = repo.owner_login
    async with _serialized(repo):
        if not await _is_current(client, admin_token, repo):
            raise _Replaced(_CHANGED)
        # 权限是在锁外判的：排队期间 skill 可能已经转让给别人了
        if still_allowed is not None and not await still_allowed():
            raise _Replaced(_CHANGED)
        team_id = await client.find_team_id(org, team, token=admin_token)
        if team_id is None:
            raise ScopeError("这个 Team 还没同步过来，请稍后再试")
        write_id = await client.find_team_id(org, write_team(team), token=admin_token)

        target = _target(repo.id, scope_type, sid)
        row = (await session.exec(target)).first()
        before = row.permission if row is not None else None
        if permission == "write" and write_id is None:
            raise ScopeError(NO_WRITE_TEAM)
        if row is None:
            row = SkillScope(
                repo_id=repo.id, skill_org=org.lower(), skill_name=name.lower(),
                scope_type=scope_type, scope_id=sid, permission=permission, granted_by=granted_by,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:  # 并发的另一个请求先记上了，当作已有
                await session.rollback()
                row = (await session.exec(target)).first()
                if row is None:  # 记上那行的请求又被撤回了：这次没授出去，别报成功
                    raise _Replaced(_CHANGED)
                before = row.permission
            else:
                await _realign_on_failure(
                    _grant_new(session, client, admin_token, repo, target, team_id, write_id, permission),
                    session, client, admin_token, team_id, write_id, repo, scope_type, sid, target,
                )
                before = None
                row = None  # 已处理完
        if row is not None:
            await _realign_on_failure(
                _regrant(session, client, admin_token, repo, row, team_id, write_id, permission),
                session, client, admin_token, team_id, write_id, repo, scope_type, sid, target,
            )
        # 开头核对过，但仓库的删除 / 新建不走这把锁：核对之后仍可能被顶替，再对一次
        if not await _is_current(client, admin_token, repo):
            await _align_with_books(session, client, admin_token, team_id, write_id, repo, scope_type, sid)
            await _delete(session, target)  # 原仓库已不在，它的行没有意义了
            raise _Replaced(_CHANGED)
        return before


async def _realign_on_failure(
    step, session: AsyncSession, client: GiteaClient, admin_token: str,
    team_id: int, write_id: int | None, repo: GiteaRepo, scope_type: str, sid: str, target,
) -> None:
    """失败路径上的补救（撤 Gitea、回账）也是按名字动的：途中名字被顶替的话，动到的是替身。
    失败后再核对一次，被顶替了就让替身按它自己的账对齐，原仓库的行销掉。补救本身再失败
    不盖掉原来的错误。"""
    try:
        await step
    except Exception:
        with contextlib.suppress(Exception):
            if not await _is_current(client, admin_token, repo):
                await _align_with_books(session, client, admin_token, team_id, write_id, repo, scope_type, sid)
                await _delete(session, target)
        raise


async def _grant_new(
    session: AsyncSession, client: GiteaClient, admin_token: str, repo: GiteaRepo,
    target, team_id: int, write_id: int | None, permission: str,
) -> None:
    """刚记上一行：按它授 Gitea。失败时撤回 Gitea 那边，撤成功才销账。"""
    org = repo.owner_login
    try:
        await client.add_team_repo(team_id, org, repo.name, token=admin_token)
        if permission == "write":
            assert write_id is not None
            await client.add_team_repo(write_id, org, repo.name, token=admin_token)
    except Exception:
        # 失败不等于没生效：请求到了、响应丢了（超时 / 断线）时 Gitea 里已经授上了。
        # 所以先把 Gitea 那边撤掉（本就没授上时是空操作），撤成功才销账；
        # 撤也失败就留着这行——账上多一行用户看得见、能再撤，反过来不行。
        try:
            if permission == "write":
                assert write_id is not None
                await _remove_quietly(client, write_id, org, repo.name, admin_token)
            await _remove_quietly(client, team_id, org, repo.name, admin_token)
        except Exception:  # noqa: BLE001
            logger.warning(
                "分享失败且无法确认 Gitea 状态，保留范围记录 %s/%s", org, repo.name, exc_info=True,
            )
            raise
        await _delete(session, target)
        raise


async def _regrant(
    session: AsyncSession, client: GiteaClient, admin_token: str, repo: GiteaRepo,
    row: SkillScope, team_id: int, write_id: int | None, permission: str,
) -> None:
    """已有这一行：补授（幂等）并按需升 / 降档。账上的档位只会比 Gitea 高。"""
    org = repo.owner_login
    if permission == "write" and row.permission != "write":
        assert write_id is not None
        await _set_permission(session, row, "write")  # 先记账
        try:
            await client.add_team_repo(team_id, org, repo.name, token=admin_token)
            await client.add_team_repo(write_id, org, repo.name, token=admin_token)
        except Exception:
            try:
                await _remove_quietly(client, write_id, org, repo.name, admin_token)
            except Exception:  # noqa: BLE001
                logger.warning("升为可写失败且无法确认 Gitea 状态，账上保留可写 %s/%s", org, repo.name, exc_info=True)
                raise
            await _set_permission(session, row, "read")
            raise
        return
    if permission == "read" and row.permission == "write":
        if write_id is not None:  # 写团队都没了（bo 退回老版本）：不可能授着写
            await _remove_quietly(client, write_id, org, repo.name, admin_token)  # 先撤 Gitea
        await client.add_team_repo(team_id, org, repo.name, token=admin_token)
        await _set_permission(session, row, "read")
        return
    # 档位不变：重复授权。失败时不撤——那行对应的授权本来就该在
    await client.add_team_repo(team_id, org, repo.name, token=admin_token)
    if row.permission == "write" and write_id is not None:
        await client.add_team_repo(write_id, org, repo.name, token=admin_token)


async def revoke(
    session: AsyncSession, client: GiteaClient, admin_token: str, repo: GiteaRepo, *,
    scope_type: str, scope_id: str, still_allowed=None,
) -> None:
    """撤回。幂等；团队或仓库在 Gitea 里已经没了也照常销账（没东西可撤了）。"""
    _, sid, team = _normalize(repo, scope_type, scope_id)
    org = repo.owner_login
    async with _serialized(repo):
        target = _target(repo.id, scope_type, sid)
        if not await _is_current(client, admin_token, repo):
            # 原仓库没了，它的授权也就没了；名字下现在是谁都不归这次撤回管，不碰 Gitea
            await _delete(session, target)
            return
        if still_allowed is not None and not await still_allowed():
            raise _Replaced(_CHANGED)
        team_id = await client.find_team_id(org, team, token=admin_token)
        write_id = await client.find_team_id(org, write_team(team), token=admin_token)
        # 写团队先撤：中途失败时留下的是"只读还在"，不会是"可写还在、账却要销"
        if write_id is not None:
            await _remove_quietly(client, write_id, org, repo.name, admin_token)
        if team_id is not None:
            await _remove_quietly(client, team_id, org, repo.name, admin_token)
        if team_id is not None and not await _is_current(client, admin_token, repo):
            await _align_with_books(session, client, admin_token, team_id, write_id, repo, scope_type, sid)
        await _delete(session, target)


async def list_for(session: AsyncSession, repo_id: int) -> list[SkillScope]:
    return list(
        (await session.exec(select(SkillScope).where(SkillScope.repo_id == repo_id).order_by(SkillScope.id))).all()
    )


async def forget_repo(session: AsyncSession, repo_id: int) -> None:
    """skill 删了，它的范围行一并清掉（仓库没了，Gitea 里的团队授权随之消失）。

    按仓库 id 清，不按名字：删除和清理之间有人同名重建并分享了，那是新仓库的行，不能动。
    """
    await _delete(session, select(SkillScope).where(SkillScope.repo_id == repo_id))
