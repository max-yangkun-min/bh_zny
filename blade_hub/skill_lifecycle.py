"""skill 的生命周期（设计稿 §9.2 / §9.3）：owner 离开公司、Team 解散。

离开公司（被踢、调走、变个人用户）时他登记为 owner 的公司 skill：
- 没分享过（没有分享范围、没有老的点对点分享、没有别的协作者）→ transfer 回他个人名下，旧 id 记别名；
- 分享过 → 原件留在公司，owner 登记改成 ``departed:<他>``（谁都不是 owner，组织管理员代行转让 / 删除），
  记一行「待处理」；再复制一份送到他个人名下（私有）；
- 他只是可写的 → 不动。
同时把他从这家公司所有仓库的直接协作者里去掉。

触发有两条路：请求同步时发现令牌里的公司变了（立刻做），以及后台定期对账（他再也不登录也照样处理）。
每一步都按 Gitea / 账上的现状判断，幂等、可重跑；问不到 bo 一律不动（不能凭猜测把人当成离职）。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from collections.abc import Iterable

import sqlalchemy as sa
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from . import database, skill_aliases, skill_audit, skill_owners, skill_scopes, skill_stats
from .auth import bo_directory
from .auth.db import get_user_db
from .config import settings
from .gitea import service as gitea_service
from .gitea.errors import GiteaError, GiteaNotFound
from .gitea.models import GiteaRepo
from .skill_acl_models import SkillAlias, SkillArchive, SkillAudit, SkillDeparture, SkillOwner, SkillScope
from .skill_share_models import SkillShare, _utcnow_iso

logger = logging.getLogger(__name__)

DEPARTED = "departed:"  # owner 登记的占位：前任 owner 已离开公司，等组织管理员处理
SYSTEM_ACTOR = "system"  # 审计里的执行者：不是哪个人的请求触发的
NO_GITEA_ACCOUNT = "no_gitea_account"  # 副本送不了：前任没有 Gitea 账号
_UNKNOWN = object()

_user_locks: dict[str, asyncio.Lock] = {}
_tasks: set[asyncio.Task] = set()


def departed(user_id: str) -> str:
    return DEPARTED + user_id


def former_owner(owner_user_id: str | None) -> str | None:
    if owner_user_id and owner_user_id.startswith(DEPARTED):
        return owner_user_id[len(DEPARTED):]
    return None


def _client_and_token():
    from .gitea.runtime import get_gitea_client

    client = get_gitea_client()
    token = settings.gitea_admin_token
    if client is None or not token:
        return None, None
    return client, token


async def current_company(user_id: str):
    """bo 此刻说他在哪家公司：公司的 Gitea org 名（小写），个人用户为 ""。问不到返回 _UNKNOWN。

    bo 不认识这个人（404）也算问不到：可能是本地 / mock 用户，不能当成离职。
    """
    if not bo_directory.directory_enabled():
        return _UNKNOWN
    sub = get_user_db().get_provider_sub(user_id)
    if not sub:
        return _UNKNOWN
    try:
        m = await bo_directory.get_memberships_checked(sub, force=True)
    except bo_directory.DirectoryUnavailable:
        return _UNKNOWN
    if m is None:
        return _UNKNOWN
    # 停用的账号算已经不在任何公司：bo 的 Gitea 投影对停用的人同样是「退出所有 org」，
    # 只是 bh 加的直接协作者位它管不到，得这里收
    if m.status != "active" or not m.org_id:
        return ""
    return gitea_service.company_org_slug(m.org_id).lower()


def on_tenant_changed(user_id: str, prev_org_id: str | None, new_org_id: str | None) -> None:
    """令牌里的公司变了（请求同步时发现）：后台核实并处理他离开的那家公司。不阻塞请求。"""
    if not prev_org_id or prev_org_id == new_org_id:
        return
    left = gitea_service.company_org_slug(prev_org_id).lower()
    task = asyncio.ensure_future(check_user(user_id, extra_orgs={left}))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def check_user(user_id: str, *, extra_orgs: Iterable[str] = ()) -> None:
    """他登记的公司 skill（以及 extra_orgs）里，他已经不在的那些公司按离开处理。"""
    try:
        now = await current_company(user_id)
        if now is _UNKNOWN:
            return  # 问不到就不动；对账任务下一轮再来
        async with database.async_session_factory() as session:
            owned = (await session.exec(
                select(SkillOwner.skill_org).where(SkillOwner.owner_user_id == user_id)
            )).all()
        left = {o.lower() for o in (*owned, *extra_orgs) if gitea_service.is_company_org(o)} - {now}
        if left:
            await handle_departure(user_id, left)
    except Exception:  # noqa: BLE001
        logger.exception("处理离开公司失败 user=%s", user_id)


async def handle_departure(user_id: str, left_orgs: Iterable[str]) -> None:
    """调用方已确认他不在 left_orgs 这些公司了。同一个人串行；每个 skill 一步步按现状做，可重跑。"""
    client, token = _client_and_token()
    if client is None:
        return
    lock = _user_locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        username = get_user_db().get_gitea_username(user_id)
        orgs = sorted({o.lower() for o in left_orgs})
        async with database.async_session_factory() as session:
            # 只取标识：中途回滚会让已加载的行全部过期，后面再读属性会触发同步加载而报错
            owned = (await session.exec(select(SkillOwner.repo_id, SkillOwner.skill_org, SkillOwner.skill_name).where(
                SkillOwner.owner_user_id == user_id, SkillOwner.skill_org.in_(orgs),
            ))).all()
            for repo_id, org, name in owned:
                try:
                    await _leave_one(session, client, token, user_id, username, repo_id)
                except Exception:  # noqa: BLE001
                    with contextlib.suppress(Exception):
                        await session.rollback()
                    logger.exception("离开公司：处理 %s/%s 失败，下次再试", org, name)
            # 副本没送到的（上次做到一半）接着送
            pending = (await session.exec(select(SkillDeparture.repo_id).where(
                SkillDeparture.former_owner_user_id == user_id, SkillDeparture.copied.is_(False),
            ))).all()
            for repo_id in pending:
                try:
                    dep = await session.get(SkillDeparture, repo_id)
                    # 原件删进了归档区：没得 fork，恢复后再送
                    if dep is not None and await session.get(SkillArchive, repo_id) is None:
                        await _deliver_copy(session, client, token, user_id, username, dep)
                except Exception:  # noqa: BLE001
                    with contextlib.suppress(Exception):
                        await session.rollback()
                    logger.exception("离开公司：给 %s 送副本失败 repo=%s", user_id, repo_id)
        if username:
            # 迁入公司时原样带过来的老点对点分享（他是接收者）是合法授权，扫的时候跳过
            async with database.async_session_factory() as session:
                keep = {(o.lower(), gitea_service.to_gitea_repo(n).lower()) for o, n in (await session.exec(
                    select(SkillShare.skill_org, SkillShare.skill_name).where(SkillShare.recipient_user_id == user_id)
                )).all()}
            for org in orgs:
                await _drop_collaborator(client, token, org, username, keep=keep)


async def _leave_one(session: AsyncSession, client, token: str, user_id: str, username: str | None, repo_id: int) -> None:
    row = (await session.exec(select(SkillOwner).where(SkillOwner.repo_id == repo_id))).first()
    if row is None or row.owner_user_id != user_id:
        return
    if await session.get(SkillArchive, repo_id) is not None:
        # 删了在归档区：原名下找不到仓库，但登记要留着等恢复；恢复之后下一轮对账再按离开处理
        return
    repo_name = gitea_service.to_gitea_repo(row.skill_name)
    async with skill_scopes.name_lock(row.skill_org, repo_name):
        await session.refresh(row)
        if row.owner_user_id != user_id:
            return  # 排队期间已被转让 / 处理过
        try:
            repo = await client.get_repo(row.skill_org, repo_name, token=token)
        except GiteaNotFound:
            repo = None
        if repo is None:
            # 上一轮已经搬回他名下、只是收尾没做完：别名指着同一个仓库就接着收尾
            alias = await session.get(SkillAlias, (row.skill_org, row.skill_name))
            if username and alias is not None and alias.target_repo_id == row.repo_id \
                    and alias.new_org.casefold() == username.casefold():
                await _finish_return(session, row, username, user_id)
                return
            # 仓库在 bh 之外被删 / 搬走了：这条登记已经对不上任何仓库，清掉
            await skill_owners.forget(session, row.repo_id)
            return
        if repo.id != row.repo_id:
            return  # 同名下是别的仓库：不碰
        shared = await _is_shared(session, client, token, repo, row, username)
        if shared is None:
            return  # 问不到，下次再说
        if not shared and username and await _return_to_owner(session, client, token, user_id, username, row, repo):
            return
        await _mark_pending(session, client, token, user_id, username, row, repo)


# 分享过就算「分享过」，哪怕离开前又全撤了：分享时提示过「分享后由公司管理」，同事可能已经在用。
# 迁入公司本身就是第一次分享触发的
_EVER_SHARED = ("skill.scope.grant", "skill.p2p_share", "skill.migrate")


async def _is_shared(session, client, token, repo: GiteaRepo, row: SkillOwner, username: str | None) -> bool | None:
    if (await session.exec(select(SkillScope.id).where(SkillScope.repo_id == repo.id))).first() is not None:
        return True
    if (await session.exec(select(SkillAudit.id).where(
        SkillAudit.repo_id == repo.id, SkillAudit.action.in_(_EVER_SHARED), SkillAudit.result == skill_audit.OK,
    ))).first() is not None:
        return True
    if (await session.exec(select(SkillShare.id).where(
        sa.func.lower(SkillShare.skill_org) == row.skill_org, sa.func.lower(SkillShare.skill_name) == row.skill_name,
    ))).first() is not None:
        return True
    try:
        others = [u for u in await client.list_collaborators(repo.owner_login, repo.name, token=token)
                  if not username or u.login.casefold() != username.casefold()]
    except GiteaError:
        logger.warning("离开公司：查协作者失败 %s", repo.full_name, exc_info=True)
        return None
    return bool(others)


async def _return_to_owner(session, client, token, user_id: str, username: str, row: SkillOwner, repo: GiteaRepo) -> bool:
    """没分享过：整个搬回他个人名下。他名下已有同名的 → False（改走「留公司 + 送副本」）。"""
    try:
        taken = await client.get_repo(username, repo.name, token=token)
    except GiteaNotFound:
        taken = None
    if taken is not None:
        return False
    # 别名先写：搬完断在半路，下次再来时旧路径已经查不到仓库，别名就补不上了。
    # 中间件只在新路径下确实是这个仓库时才转发，先写无害
    await skill_aliases.record(session, row.skill_org, row.skill_name, username, row.skill_name, repo.id)
    try:
        await client.transfer_repo(repo.owner_login, repo.name, new_owner=username, token=token)
    except GiteaError:
        # 失败不等于没搬：按 id 探一下
        try:
            moved = await client.get_repo(username, repo.name, token=token)
        except GiteaError:
            moved = None
        if moved is None or moved.id != repo.id:
            raise
    await _finish_return(session, row, username, user_id)
    return True


async def _finish_return(session, row: SkillOwner, username: str, user_id: str) -> None:
    """搬回之后的收尾：调用量并到新 id，再撤 owner 登记（个人名下的不登记）。

    登记最后撤：调用量没并成（或进程断在这）时登记还在，下一轮按别名认出「已经搬走了」再来一次。
    """
    await skill_stats.move_skill_id(
        session, f"{row.skill_org}/{row.skill_name}", f"{username}/{row.skill_name}", "",
    )
    repo_id = row.repo_id
    await skill_owners.forget(session, repo_id)
    await skill_audit.record(
        "skill.leave.return", session=session, actor=SYSTEM_ACTOR, org=row.skill_org, skill_name=row.skill_name,
        repo_id=repo_id, owner=user_id, to=username,
    )


async def _mark_pending(session, client, token, user_id: str, username: str | None, row: SkillOwner, repo: GiteaRepo) -> None:
    """分享过：原件留公司、标待处理，先收回他的访问，再给他送副本。

    收访问必须在改登记之前：登记一改成 departed，对账就不再把他当这个 skill 的 owner 找出来，
    中途断掉的话他会一直留着 admin 位。收不掉就整个 skill 下次再来。
    """
    if username:
        try:
            await client.remove_collaborator(repo.owner_login, repo.name, username, token=token)
        except GiteaNotFound:
            pass  # 本来就不是协作者
    dep = await session.get(SkillDeparture, repo.id)
    if dep is None:
        dep = SkillDeparture(
            repo_id=repo.id, company_org=row.skill_org, skill_name=row.skill_name, former_owner_user_id=user_id,
        )
    else:
        # 以前待处理过、后来被转让出去（给别人，或者他回来后又转回给他），现在又有人离开：
        # 这是新的一次离开——改记这个人、按现在的内容重新送副本。（标记和登记同一次提交，
        # 登记还是他本人就说明不是上一次做到一半）
        dep.former_owner_user_id, dep.copy_name, dep.copy_temp, dep.copied = user_id, None, None, False
        dep.copy_error = None
        dep.company_org, dep.skill_name, dep.created_at = row.skill_org, row.skill_name, _utcnow_iso()
    session.add(dep)
    row.owner_user_id = departed(user_id)
    session.add(row)
    await session.commit()
    await skill_audit.record(
        "skill.leave.pending", session=session, actor=SYSTEM_ACTOR, repo=repo, owner=user_id,
    )
    # 副本由 admin token 代做，不需要他的权限
    await _deliver_copy(session, client, token, user_id, username, dep)


async def _deliver_copy(session, client, token, user_id: str, username: str | None, dep: SkillDeparture) -> None:
    """把原件复制一份送到他个人名下（私有）：admin token 先 fork 进公司（临时名），transfer 给他，再改成正式名。

    不需要他还能读原件。每一步按现状续做：临时副本已在公司 → 直接 transfer；已在他名下（临时名）→ 改名；
    正式名下已是这份副本 → 记完成。他没有 Gitea 账号就不送（记审计）。
    """
    if dep.copied:
        return
    if not username:
        # 他没有 Gitea 账号：送不了，但不算送到——账号映射恢复后下一轮接着送。审计只记第一次
        if dep.copy_error != NO_GITEA_ACCOUNT:
            dep.copy_error = NO_GITEA_ACCOUNT
            session.add(dep)
            await session.commit()
            await skill_audit.record(
                "skill.leave.copy", session=session, actor=SYSTEM_ACTOR, org=dep.company_org, skill_name=dep.skill_name,
                repo_id=dep.repo_id, owner=user_id, result=skill_audit.FAILED, error=NO_GITEA_ACCOUNT,
            )
        return
    if dep.copy_error == NO_GITEA_ACCOUNT:
        # 账号映射回来了：这条原因已经不成立，先清掉，后面别的步骤暂时失败时页面不再误报
        dep.copy_error = None
        session.add(dep)
        await session.commit()
    base = gitea_service.to_gitea_repo(dep.skill_name)
    if dep.copy_temp is None:
        # 临时名记在账上：断在哪一步，下次都按它找得到
        dep.copy_temp = _fit(base, f"-leave-{dep.repo_id}")
        session.add(dep)
        await session.commit()
    temp = dep.copy_temp
    if dep.copy_name is None:
        dep.copy_name = await _free_name(client, token, username, base, avoid=temp, repo_id=dep.repo_id)
        if dep.copy_name is None:
            return
        session.add(dep)
        await session.commit()
    final = dep.copy_name
    at_final = await _get(client, token, username, final)
    if at_final is _UNKNOWN:
        return
    if at_final is not None:
        if _is_copy_of(at_final, dep.repo_id):
            await _copy_done(session, dep, user_id, f"{username}/{final}")
        else:
            await _reset_name(session, dep)  # 正式名被他自己占了：下次换个名字
        return
    at_user_temp = await _get(client, token, username, temp)
    if at_user_temp is _UNKNOWN:
        return
    if at_user_temp is None:
        # Gitea 默认不许 fork 进同一个 owner（ALLOW_FORK_INTO_SAME_OWNER），中转放在单独的 org
        stage = await _staging_org(client, token)
        if stage is None:
            return
        at_stage = await _get(client, token, stage, temp)
        if at_stage is _UNKNOWN:
            return
        if at_stage is None:
            await client.fork_repo(dep.company_org, base, token=token, organization=stage, fork_name=temp)
        elif not _is_copy_of(at_stage, dep.repo_id):
            await _new_temp(session, dep, base)  # 临时名被别的仓库占了：换一个，下次用新的
            return
        await client.transfer_repo(stage, temp, new_owner=username, token=token)
    elif not _is_copy_of(at_user_temp, dep.repo_id):
        await _new_temp(session, dep, base)
        return
    try:
        await client.update_repo(username, temp, token=token, private=True, new_name=final)
    except GiteaError as exc:
        if exc.status_code in (409, 422):
            await _reset_name(session, dep)  # 刚好被占了：下次换名再改
            return
        raise
    await _copy_done(session, dep, user_id, f"{username}/{final}")


async def _new_temp(session, dep: SkillDeparture, base: str) -> None:
    logger.warning("离开公司：临时名 %s 被别的仓库占了，换一个", dep.copy_temp)
    dep.copy_temp = _fit(base, f"-leave-{dep.repo_id}-{secrets.token_hex(3)}")
    session.add(dep)
    await session.commit()


async def _reset_name(session, dep: SkillDeparture) -> None:
    dep.copy_name = None
    session.add(dep)
    await session.commit()


async def _copy_done(session, dep: SkillDeparture, user_id: str, where: str) -> None:
    dep.copied, dep.copy_error = True, None
    session.add(dep)
    await session.commit()
    await skill_audit.record(
        "skill.leave.copy", session=session, actor=SYSTEM_ACTOR, org=dep.company_org, skill_name=dep.skill_name,
        repo_id=dep.repo_id, owner=user_id, copy=where,
    )


STAGING_ORG = "bh-departure-staging"


async def _staging_org(client, token) -> str | None:
    """送副本的中转 org：没有就用 admin token 建（私有）。已存在的必须 Owners 全是站点管理员——
    别人抢注的同名 org 不能用，否则公司的私有 skill 会 fork 到他手里。核对不了就不送（fail closed）。
    每次用之前都重新核对，不缓存结论（org 可能被删后抢注、Owners 里可能被加了人）。"""
    try:
        if await client.get_org(STAGING_ORG, token=token) is None:
            await client.create_org(STAGING_ORG, token=token, visibility="private",
                                    description="bh 送离职副本用的中转区，仓库只停留片刻")
        ok = await admin_only_org(client, token, STAGING_ORG)
    except GiteaError:
        logger.warning("离开公司：准备中转 org 失败", exc_info=True)
        return None
    if not ok:
        logger.error("离开公司：中转 org %s 里有非站点管理员的团队成员，不用它送副本", STAGING_ORG)
        return None
    return STAGING_ORG


async def admin_only_org(client, token: str, org: str) -> bool:
    """bh 自用的私有 org 里只能有站点管理员：每个团队（不只 Owners——别的团队可能开了「所有仓库」）
    的成员都得是站点管理员，且 Owners 不能是空的。"""
    teams = await client.list_org_teams(org, token=token)
    if not any(str(t.get("name", "")).casefold() == "owners" for t in teams):
        return False
    for t in teams:
        members = await client.list_team_members(int(t["id"]), token=token)
        if str(t.get("name", "")).casefold() == "owners" and not members:
            return False
        if not all(m.is_admin for m in members):
            return False
    return True


GITEA_NAME_MAX = 100  # Gitea 仓库名长度上限


def _fit(base: str, suffix: str) -> str:
    """base 加后缀，总长不超过 Gitea 上限：超了就截 base，后缀（区分用的）保留。"""
    return base[: GITEA_NAME_MAX - len(suffix)] + suffix


def _is_copy_of(repo: GiteaRepo, original_id: int) -> bool:
    return bool(repo.fork and repo.parent is not None and repo.parent.id == original_id)


async def _get(client, token, owner: str, name: str):
    try:
        return await client.get_repo(owner, name, token=token)
    except GiteaNotFound:
        return None
    except GiteaError:
        logger.warning("离开公司：查 %s/%s 失败", owner, name, exc_info=True)
        return _UNKNOWN


async def _free_name(client, token, username: str, base: str, *, avoid: str, repo_id: int) -> str | None:
    """他名下空着的名字：原名，不行就加 -copy / -copy-2…，都占了再用带仓库 id、随机后缀的。问不到返回 None。"""
    cands = [_fit(base, ""), _fit(base, "-copy"), *(_fit(base, f"-copy-{i}") for i in range(2, 10)),
             _fit(base, f"-copy-r{repo_id}"), *(_fit(base, f"-copy-{secrets.token_hex(3)}") for _ in range(3))]
    for cand in cands:
        if cand == avoid:
            continue
        got = await _get(client, token, username, cand)
        if got is _UNKNOWN:
            return None
        if got is None:
            return cand
    return None


async def _drop_collaborator(client, token, org: str, username: str, *, keep: set[tuple[str, str]] = frozenset()) -> None:
    """这家公司的仓库里，他的直接协作者位全部去掉（不依赖 Gitea 连带清理）。keep：(org, 仓库名) 小写，不动。"""
    page = 1
    while True:
        try:
            repos = await client.list_repos_in_org(org, token=token, page=page, limit=50)
        except GiteaError:
            logger.warning("离开公司：列 %s 的仓库失败", org, exc_info=True)
            return
        for repo in repos:
            if (org.lower(), repo.name.lower()) in keep:
                continue
            try:
                if await client.is_collaborator(org, repo.name, username, token=token):
                    await client.remove_collaborator(org, repo.name, username, token=token)
            except GiteaError:
                logger.warning("离开公司：去掉 %s 在 %s 的协作者位失败", username, repo.full_name, exc_info=True)
        if len(repos) < 50:
            return
        page += 1


# ---- Team 解散 -----------------------------------------------------------------


async def sweep_dissolved_teams(session: AsyncSession) -> int:
    """bo 里已解散的 Team：分享范围里指向它的行删掉（Gitea 团队 bo 已经删了，读权限早已失效）。"""
    companies = (await session.exec(
        select(SkillScope.skill_org).where(SkillScope.scope_type == "team").distinct()
    )).all()
    removed = 0
    for company in companies:
        org_id = company[len(gitea_service.COMPANY_ORG_PREFIX):] if gitea_service.is_company_org(company) else ""
        gone = await bo_directory.dissolved_team_ids(org_id)
        if not gone:
            continue
        rows = (await session.exec(select(SkillScope).where(
            SkillScope.skill_org == company, SkillScope.scope_type == "team",
        ))).all()
        for r in rows:
            if r.scope_id.lower() not in gone:
                continue
            await session.delete(r)
            await session.commit()
            removed += 1
            await skill_audit.record(
                "skill.scope.team_dissolved", session=session, actor=SYSTEM_ACTOR, org=r.skill_org,
                skill_name=r.skill_name, repo_id=r.repo_id, team=r.scope_id, permission=r.permission,
            )
    return removed


# ---- 定期对账 -----------------------------------------------------------------


async def reconcile_once() -> None:
    """一轮对账：登记了公司 skill 的人逐个问 bo 现在在哪；已解散的 Team 清掉分享行。"""
    if not bo_directory.directory_enabled():
        return
    async with database.async_session_factory() as session:
        owners = (await session.exec(
            select(SkillOwner.owner_user_id).where(
                SkillOwner.skill_org.like(f"{gitea_service.COMPANY_ORG_PREFIX}%"),
                SkillOwner.owner_user_id.not_like(f"{DEPARTED}%"),
            ).distinct()
        )).all()
        try:
            await sweep_dissolved_teams(session)
        except Exception:  # noqa: BLE001
            logger.exception("Team 解散对账失败")
    for uid in owners:
        await check_user(uid)
    # bh 在公司内部给过直接协作者位的人（转让后降成可写的前任等）：
    # bo 管不到这些直接授权，人走了得这里收
    async with database.async_session_factory() as session:
        grants = await _direct_grants(session)
    for uid, skills in grants.items():
        # owner 也要过一遍：他可能在新公司有 skill（check_user 只看他名下 skill 所在的公司），
        # 在老公司还留着直接授权
        await _revoke_direct_grants(uid, skills)
    # 副本没送到、本人又没有公司 skill 了的：也接着送
    async with database.async_session_factory() as session:
        stuck = (await session.exec(
            select(SkillDeparture.former_owner_user_id).where(SkillDeparture.copied.is_(False)).distinct()
        )).all()
    for uid in stuck:
        if uid not in owners:
            await handle_departure(uid, ())


def _origin_grantees(origin: str) -> list[str]:
    """owner 登记 origin 里记着的、bh 给过直接授权的人：转让的前任、待降的、降成可写的。"""
    out: list[str] = []
    for part in origin.split(";"):
        key, _, val = part.partition(":")
        if key in ("transfer", "pending", "write"):
            out += [u for u in val.split(",") if u]
    return [u for u in out if not u.startswith("gitea:") and not u.startswith(DEPARTED)]


async def _direct_grants(session: AsyncSession) -> dict[str, set[tuple[str, str]]]:
    """uid → 他在哪些公司 skill 上有 bh 在公司内部给的直接授权（org, 对外名）。

    只认转让留下的（前任 / 待降 / 降成可写的）：那些人当时一定是本公司的人。老的点对点分享不算——
    个人 skill 迁入公司时原样带过来的接收者本来就可能是别家公司的人，「不在这家公司」不等于「离开了」。
    """
    out: dict[str, set[tuple[str, str]]] = {}
    prefix = f"{gitea_service.COMPANY_ORG_PREFIX}%"
    for org, name, origin in (await session.exec(select(
        SkillOwner.skill_org, SkillOwner.skill_name, SkillOwner.origin,
    ).where(SkillOwner.skill_org.like(prefix), SkillOwner.origin.like("transfer%")))).all():
        for uid in _origin_grantees(origin):
            out.setdefault(uid, set()).add((org, name))
    return out


async def _revoke_direct_grants(user_id: str, skills: set[tuple[str, str]]) -> None:
    """他已不在的公司里，按记录逐个收他的直接协作者位。"""
    now = await current_company(user_id)
    if now is _UNKNOWN:
        return
    stale = {(o, n) for o, n in skills if o != now}
    username = get_user_db().get_gitea_username(user_id)
    client, token = _client_and_token()
    if not stale or not username or client is None:
        return
    for org, name in sorted(stale):
        try:
            await client.remove_collaborator(org, gitea_service.to_gitea_repo(name), username, token=token)
        except GiteaNotFound:
            pass
        except GiteaError:
            # 登记里的记录不动，下一轮照样会再收
            logger.warning("离开公司：收 %s 在 %s/%s 的直接授权失败", username, org, name, exc_info=True)
            continue
        # 收掉了：登记里划掉他，下一轮不再为他问 bo、再收一次
        await _forget_grantee(org, name, user_id)


def _strip_grantee(origin: str, user_id: str) -> str:
    """转让登记 origin（``transfer:<前任>[;pending:..][;write:..]``）里划掉这个人。
    和 skill_sharing._transfer_origin 同一口径：前任、待降、可写都没人了就是 ``transfer``（收尾完），
    不能留成 ``transfer:``——那表示转让中断，修复时会去重新找老 admin 协作者。"""
    former, pending, writers = "", [], []
    for part in origin.split(";"):
        key, _, val = part.partition(":")
        if key == "transfer":
            former = "" if val == user_id else val
        elif key == "pending":
            pending = [u for u in val.split(",") if u and u != user_id]
        elif key == "write":
            writers = [u for u in val.split(",") if u and u != user_id]
    if not former and not pending and not writers:
        return "transfer"
    out = f"transfer:{former}"
    if pending:
        out += f";pending:{','.join(pending)}"
    if writers:
        out += f";write:{','.join(writers)}"
    return out


async def _forget_grantee(org: str, name: str, user_id: str) -> None:
    try:
        async with skill_scopes.name_lock(org, gitea_service.to_gitea_repo(name)):
            async with database.async_session_factory() as session:
                rows = (await session.exec(select(SkillOwner).where(
                    SkillOwner.skill_org == org, SkillOwner.skill_name == name, SkillOwner.origin.like("transfer%"),
                ))).all()
                for row in rows:
                    new = _strip_grantee(row.origin, user_id)
                    if new != row.origin:
                        row.origin = new
                        session.add(row)
                await session.commit()
    except Exception:  # noqa: BLE001
        logger.warning("离开公司：登记里划掉 %s 失败 %s/%s，下一轮再试", user_id, org, name, exc_info=True)


async def run_reconciler(interval: float) -> None:
    """后台循环。ponytail: 多 worker 时每个进程都跑；动作按现状判断可重入，代价是重复问 bo。"""
    while True:
        await asyncio.sleep(interval)
        try:
            await reconcile_once()
        except Exception:  # noqa: BLE001
            logger.exception("生命周期对账失败")
