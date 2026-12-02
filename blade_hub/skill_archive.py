"""删除进归档区（设计稿 §16「删除做归档 30 天」）。

删除 = 把仓库藏起来，不是删：
  1. 记一行归档（含直接协作者快照、当时的 owner 登记）并提交；
  2. 去掉全部直接协作者；
  3. 原地改名 ``archived-<id>``（不再是 ``skill--`` 开头，bh 的所有列表都认不出它）；
  4. 转进 bh 自己的私有 org ``bh-archive``（团队授权随转移失效；只有站点管理员读得到，ba 拉不到）。
owner 登记、分享范围、精选来历、公司预装、待处理、调用量、star 都原样留着——star 跟着仓库 id 走，
仓库回来了安装也就回来了。

恢复 = 反着做：转回原 owner、改回原名、按快照加回直接协作者（公司 skill 只加回此刻仍在这家公司的人
和老点对点分享的接收者）、按分享范围重新加进团队，最后删归档行。
到期由后台任务真删：只删确实还停在归档 org 里、名字是 ``archived-<id>`` 的那个仓库，再清各种登记。

每一步都按仓库 id 找它现在在哪（改名 / 转移不改 id），断在哪下次接着做；后台任务顺带续完中断的归档 / 恢复。
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from fastapi import HTTPException
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from . import database, skill_audit, skill_lifecycle, skill_owners, skill_scopes, skill_stats
from .auth.db import get_user_db
from .auth import bo_authz
from .config import settings
from .gitea import service as gitea_service
from .gitea.errors import GiteaError, GiteaNotFound
from .gitea.models import GiteaRepo
from .skill_acl_models import CompanyPreset, PoolFeaturedItem, SkillArchive, SkillDeparture, SkillOwner, SkillScope
from .skill_share_models import SkillShare

logger = logging.getLogger(__name__)

ARCHIVE_ORG = "bh-archive"
ARCHIVING, ARCHIVED, RESTORING = "archiving", "archived", "restoring"


def enabled() -> bool:
    return settings.skill_archive_days > 0 and bool(settings.gitea_admin_token)


def archived_name(repo_id: int) -> str:
    return f"archived-{repo_id}"


DEFAULT_DAYS = 30.0


def retention_days() -> float:
    """保留期。关掉归档（0）只是不再新归档，已经在归档区里的照旧按默认期限到期清掉，不能永远留着。"""
    return settings.skill_archive_days if settings.skill_archive_days > 0 else DEFAULT_DAYS


def purge_at(row: SkillArchive) -> datetime:
    return _parse(row.archived_at) + timedelta(days=retention_days())


def _parse(iso: str) -> datetime:
    dt = datetime.fromisoformat(iso)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _client():
    from .gitea.runtime import get_gitea_client

    return get_gitea_client()


async def _ensure_archive_org(client, token: str) -> str:
    """归档 org：没有就用 admin token 建（私有）。已存在的必须所有团队成员都是站点管理员——
    别人抢注的同名 org、或被加了能看所有仓库的普通人的，不能用，否则被删的私有 skill 会落到他手里。

    每次往里放之前都重新核对，不缓存结论：org 可能被删后被人抢注、Owners 里可能被加了人。"""
    if await client.get_org(ARCHIVE_ORG, token=token) is None:
        await client.create_org(ARCHIVE_ORG, token=token, visibility="private",
                                description="bh 的归档区：删除的 skill 在这里保留一段时间，可恢复")
    if not await skill_lifecycle.admin_only_org(client, token, ARCHIVE_ORG):
        logger.error("归档 org %s 里有非站点管理员的团队成员，不往里放", ARCHIVE_ORG)
        raise GiteaError(503, "归档区不可用")
    return ARCHIVE_ORG


# ---- 归档 -----------------------------------------------------------------------


async def _snapshot_collaborators(session: AsyncSession, client, token: str, repo: GiteaRepo) -> list[dict]:
    """直接协作者及档位。Gitea 只给得出有效权限（含团队），推不准时宁可低：
    有效 admin 一定是直接 admin（公司 / 渠道 org 没有 admin 档的团队）；公司 skill 里 bh 自己降成可写的
    前任按 write；个人仓库按有效权限；其余按 read。"""
    writers: set[str] = set()
    if gitea_service.is_company_org(repo.owner_login):
        origin = await session.scalar(select(SkillOwner.origin).where(SkillOwner.repo_id == repo.id)) or ""
        udb = get_user_db()
        for uid in skill_lifecycle._origin_grantees(origin):
            login = udb.get_gitea_username(uid)
            if login:
                writers.add(login.casefold())
    # 个人仓库没有团队，有效权限就是直接权限。ponytail: 老自建 org 也按这条走，它们若有团队，
    # 经团队拿到的档位会被当成直接授权加回去；要严格就得改成对照团队成员
    personal = not gitea_service.is_company_org(repo.owner_login) and not gitea_service.is_pool_org(repo.owner_login)
    out: list[dict] = []
    for u in await client.list_collaborators(repo.owner_login, repo.name, token=token):
        eff = await client.collaborator_permission(repo.owner_login, repo.name, u.login, token=token)
        if eff == "admin":
            perm = "admin"
        elif personal and eff in ("write", "read"):
            perm = eff
        elif u.login.casefold() in writers:
            perm = "write"
        else:
            perm = "read"
        out.append({"login": u.login, "permission": perm})
    return out


async def archive(session: AsyncSession, client, token: str, repo: GiteaRepo, *, actor: str) -> None:
    """把这个仓库归档。调用方已判好权限、记审计，并持有 ``name_lock(repo.owner_login, repo.name)``
    （公司 org 的新建也拿这把锁，归档途中名字不会被同名新仓库顶替）。"""
    await _ensure_archive_org(client, token)  # 归档区不能用就整个不删，什么都不动
    row = await session.get(SkillArchive, repo.id)
    if row is None:
        name = gitea_service.from_gitea_repo(repo.name)
        if name is None:
            raise HTTPException(status_code=400, detail="不是 skill 仓库")
        owner = (await session.exec(select(SkillOwner).where(SkillOwner.repo_id == repo.id))).first()
        row = SkillArchive(
            repo_id=repo.id, org=repo.owner_login, skill_name=name, repo_name=repo.name,
            owner_gitea_id=getattr(repo.owner, "id", None),
            collaborators=json.dumps(await _snapshot_collaborators(session, client, token, repo)),
            owner_user_id=owner.owner_user_id if owner else None,
            owner_origin=owner.origin if owner else None,
            display_name=gitea_service.split_repo_description(repo.description, fallback=name)[0],
            archived_by=actor,
        )
        session.add(row)
        await session.commit()  # 快照先落账：后面断在哪，恢复时都知道该加回谁
    await _archive_steps(session, client, token, row)


assert skill_stats.PARKED_PREFIX == f"{ARCHIVE_ORG}/"


def parked_id(row: SkillArchive) -> tuple[str, str]:
    """按名字记的账（老点对点分享、调用量 / 最近使用）归档期间挪到这个键下：原名可能被同名新 skill 占用，
    不挪的话这些账会挂到新 skill 上，恢复时也拿不回来。"""
    return ARCHIVE_ORG, archived_name(row.repo_id)


def _same_name(model, org: str, name: str):
    return sa.and_(sa.func.lower(model.skill_org) == org.lower(), sa.func.lower(model.skill_name) == name.lower())


async def _park(session: AsyncSession, row: SkillArchive) -> None:
    """原名下的按名字记的账挪到归档键。只在仓库还占着原名时调（名字没让出来，原名下的账只可能是它的）；可重跑。"""
    po, pn = parked_id(row)
    await session.exec(sa.update(SkillShare).where(_same_name(SkillShare, row.org, row.skill_name)).values(
        skill_org=po, skill_name=pn,
    ))
    await session.commit()
    await skill_stats.move_skill_id(session, f"{row.org}/{row.skill_name}", f"{po}/{pn}")


async def _unpark(session: AsyncSession, row: SkillArchive) -> None:
    """恢复：归档键下的账挪回原名。原名下已有同一接收人的分享（名字空着时留下的孤行）就丢掉归档键那份。"""
    po, pn = parked_id(row)
    parked = (await session.exec(select(SkillShare).where(_same_name(SkillShare, po, pn)))).all()
    for sh in parked:
        dup = (await session.exec(select(SkillShare.id).where(
            _same_name(SkillShare, row.org, row.skill_name), SkillShare.recipient_user_id == sh.recipient_user_id,
        ))).first()
        if dup is not None:
            await session.delete(sh)
        else:
            sh.skill_org, sh.skill_name = row.org.lower(), row.skill_name.lower()
            session.add(sh)
    await session.commit()
    await skill_stats.move_skill_id(session, f"{po}/{pn}", f"{row.org}/{row.skill_name}")


async def _archive_steps(session: AsyncSession, client, token: str, row: SkillArchive) -> None:
    repo = await client.get_repo_by_id(row.repo_id, token=token)
    if (repo is not None and repo.owner_login.casefold() == row.org.casefold()
            and repo.name.casefold() == row.repo_name.casefold()):
        await _park(session, row)
    if repo is not None and repo.owner_login.casefold() != ARCHIVE_ORG:
        # 先确认归档区能用，再动仓库：不然收了协作者、改了名才发现放不进去，skill 半藏不藏
        await _ensure_archive_org(client, token)
        for c in json.loads(row.collaborators):
            try:
                await client.remove_collaborator(repo.owner_login, repo.name, c["login"], token=token)
            except GiteaNotFound:
                pass
        target = archived_name(row.repo_id)
        if repo.name != target:
            await client.update_repo(repo.owner_login, repo.name, token=token, new_name=target)
        await _ensure_archive_org(client, token)  # 转之前再核对一次：前面几步期间 org 可能变了
        await client.transfer_repo(repo.owner_login, target, new_owner=ARCHIVE_ORG, token=token)
    # 进了归档区后再扫一遍直接协作者：快照之后、收协作者期间新加的人，Gitea 转移时会保留
    # （不是目标 org 成员的协作者转过去还在），必须在标成已归档之前收掉
    moved = await client.get_repo_by_id(row.repo_id, token=token)
    if moved is not None and moved.owner_login.casefold() == ARCHIVE_ORG:
        for u in await client.list_collaborators(ARCHIVE_ORG, moved.name, token=token):
            try:
                await client.remove_collaborator(ARCHIVE_ORG, moved.name, u.login, token=token)
            except GiteaNotFound:
                pass
    # 仓库已经不在了（bh 之外被删）也记成已归档：到期时照常清登记
    row.state = ARCHIVED
    session.add(row)
    await session.commit()


# ---- 谁能看 / 恢复 ---------------------------------------------------------------


async def can_manage(session: AsyncSession, access, row: SkillArchive, *, fresh: bool) -> bool:
    """调用者能不能看到 / 恢复这条归档：公司 skill 的 owner（仍在这家公司）或本公司组织管理员；
    个人 skill 的本人；本渠道精选的渠道管理员；其余（老自建 org）删的人自己或平台管理员。"""
    from . import pool_featured, skill_authz

    assert access.user is not None
    org = row.org
    if gitea_service.is_company_org(org):
        if not access.tenant.org_id or gitea_service.company_org_slug(access.tenant.org_id).casefold() != org.casefold():
            return False
        try:
            m = await skill_authz.member(access, fresh=fresh, stale_ok=not fresh)
        except HTTPException as exc:
            if exc.status_code == 503:
                raise
            return False
        if m is not None and not (m.org_id and gitea_service.company_org_slug(m.org_id).casefold() == org.casefold()):
            return False
        # 看删除时的快照，不看现在的 owner 登记：登记按名字唯一，同名新建会把它改成新仓库的
        if row.owner_user_id == access.user.id:
            return True
        return await skill_authz.is_org_admin_of(access, m, org, fresh=fresh)
    if gitea_service.is_pool_org(org):
        return await pool_featured.can_manage_archived(access, org, fresh=fresh)
    if org.casefold() in {preset.casefold() for preset in gitea_service.preset_org_names(gitea_service.SKILL_REPO_PREFIX)}:
        return await bo_authz.is_platform_admin(access, fresh=fresh)
    if access.gitea_username and access.gitea_username.casefold() == org.casefold():
        return True
    return row.archived_by == access.user.id or await bo_authz.is_platform_admin(access, fresh=fresh)


async def visible_to(session: AsyncSession, access) -> list[SkillArchive]:
    from . import pool_featured

    # ponytail: 全表逐行判权限；归档行多了改成按 org 先筛（公司 / 渠道 / 本人名下）再判
    # 恢复中断的（restoring）也列出来：再点一次恢复就接着做
    rows = (await session.exec(select(SkillArchive).order_by(SkillArchive.archived_at.desc()))).all()
    out = []
    # 只在这次列表请求内复用；真正恢复仍走 can_manage(fresh=True)，重新确认当前身份。
    platform_role: bool | None = None
    for r in rows:
        try:
            if gitea_service.is_pool_org(r.org) and not pool_featured.is_own_pool(access, r.org):
                if platform_role is None:
                    try:
                        platform_role = await pool_featured.current_platform_curator(access, fresh=False)
                    except HTTPException:
                        platform_role = False
                if platform_role and await pool_featured.projected_pool_org(access, r.org):
                    out.append(r)
                continue
            if await can_manage(session, access, r, fresh=False):
                out.append(r)
        except HTTPException:
            continue
    return out


# ---- 恢复 -----------------------------------------------------------------------


class Conflict(Exception):
    pass


async def _keep_logins(session: AsyncSession, row: SkillArchive) -> list[dict] | None:
    """恢复时加回哪些直接协作者。公司 skill：此刻仍在这家公司的人，以及老点对点分享的接收者
    （本来就可能是别家公司的人）；对不上 bh 用户的（运维手加的）按快照、最多 read。
    问不到 bo → None（这次不恢复，免得把离开的人加回去或者把该加的人漏掉）。"""
    snap = json.loads(row.collaborators)
    if not gitea_service.is_company_org(row.org):
        return snap
    udb = get_user_db()
    po, pn = parked_id(row)
    recipients = set((await session.exec(
        select(SkillShare.recipient_user_id).where(sa.or_(
            _same_name(SkillShare, po, pn),
            _same_name(SkillShare, row.org, row.skill_name),  # 这个修复之前归档的，账还在原名下
        ))
    )).all())
    keep: list[dict] = []
    for c in snap:
        uid = udb.find_gitea_username_owner(c["login"])
        if uid is None:
            keep.append({"login": c["login"], "permission": "read"})
            continue
        if uid in recipients:
            keep.append(c)
            continue
        now = await skill_lifecycle.current_company(uid)
        if now is skill_lifecycle._UNKNOWN:
            return None
        if now == row.org.lower():
            keep.append(c)
    return keep


async def restore(session: AsyncSession, client, token: str, row: SkillArchive, *, actor: str,
                  on_behalf: bool = False, still_allowed=None) -> str:
    """恢复到原名，返回 skill id。原名被占了 / 原主人已不是当初那个 → Conflict；问不到 bo → HTTPException(503)。

    still_allowed(row)：拿到锁之后再判一次调用者还能不能恢复（判权限到拿锁之间权限可能被撤）。"""
    async with skill_scopes.name_lock(row.org, row.repo_name):
        # 排队期间可能已被另一个请求恢复完、删了这一行：按库里的现状重读
        row = await session.get(SkillArchive, row.repo_id, populate_existing=True)
        if row is None:
            raise Conflict("已经恢复过了，请刷新")
        if still_allowed is not None and not await still_allowed(row):
            raise HTTPException(status_code=404, detail="没有这条归档")
        dest = await client.get_user(row.org, token=token)
        if dest is None or (row.owner_gitea_id is not None and dest.id != row.owner_gitea_id):
            raise Conflict(f"原来的位置 {row.org} 已经不在了（或换了主人），无法恢复")
        keep = await _keep_logins(session, row)
        if keep is None:
            raise HTTPException(status_code=503, detail="统一登录服务暂时不可用，请稍后再恢复")
        taken = await client.get_repo(row.org, row.repo_name, token=token)
        if taken is not None and taken.id != row.repo_id:
            raise Conflict(f"{row.org}/{row.skill_name} 这个名字已经被别的 skill 占用了")
        if row.state != RESTORING:
            row.state = RESTORING
            session.add(row)
            await session.commit()
        await _restore_steps(session, client, token, row, keep)
    await skill_audit.record(
        "skill.restore", session=session, actor=actor, org=row.org, skill_name=row.skill_name,
        repo_id=row.repo_id, on_behalf=on_behalf,
    )
    return f"{row.org}/{row.skill_name}"


async def _restore_steps(session: AsyncSession, client, token: str, row: SkillArchive, keep: list[dict]) -> None:
    repo = await client.get_repo_by_id(row.repo_id, token=token)
    if repo is None:
        raise Conflict("仓库已经不在了，无法恢复")
    if repo.owner_login.casefold() == ARCHIVE_ORG:
        # 在归档区里先改回原名再转走：目标那边只需原名空着（已核对），不要求 archived-<id> 也空着
        if repo.name != row.repo_name:
            await client.update_repo(ARCHIVE_ORG, repo.name, token=token, new_name=row.repo_name)
        await client.transfer_repo(ARCHIVE_ORG, row.repo_name, new_owner=row.org, token=token)
        repo = await client.get_repo_by_id(row.repo_id, token=token)
        if repo is None:
            raise GiteaError(502, "恢复途中找不到仓库")
    if repo.owner_login.casefold() != row.org.casefold():
        raise Conflict("仓库已不在归档区，无法恢复")
    if repo.name != row.repo_name:
        await client.update_repo(row.org, repo.name, token=token, new_name=row.repo_name)
    for c in keep:
        try:
            await client.add_collaborator(row.org, row.repo_name, c["login"], permission=c["permission"], token=token)
        except GiteaNotFound:
            logger.warning("恢复：协作者 %s 已不存在，跳过", c["login"])
    await _regrant_scopes(session, client, token, row)
    await _unpark(session, row)
    if row.owner_user_id and await skill_owners.owner_of(session, row.repo_id) is None:
        # 归档期间同名新建把按名字唯一的 owner 登记改成了别的仓库（那个已经不占原名了，否则过不了名字检查）
        await skill_owners.record(
            session, row.repo_id, row.org, row.skill_name, row.owner_user_id, row.owner_origin or "org",
        )
    await session.delete(row)
    await session.commit()
    # 挪回之后、删行之前写进来的统计仍按归档键记（skill_stats 看归档行改道）：行删了再收一次，可重跑
    try:
        await _unpark(session, row)
    except Exception:  # noqa: BLE001
        await session.rollback()
        logger.warning("恢复：补挪统计失败 %s", row.repo_id, exc_info=True)


async def _regrant_scopes(session: AsyncSession, client, token: str, row: SkillArchive) -> None:
    """按分享范围把仓库重新加进团队（转移时团队授权失效了，账还在）。团队已不在的（Team 解散）跳过，
    由 Team 解散对账去清那行。"""
    if not gitea_service.is_company_org(row.org):
        return
    scopes = (await session.exec(select(SkillScope).where(SkillScope.repo_id == row.repo_id))).all()
    for s in scopes:
        team = gitea_service.COMPANY_ALL_TEAM if s.scope_type == "org" else gitea_service.team_slug(s.scope_id)
        names = [team, skill_scopes.write_team(team)] if s.permission == "write" else [team]
        for n in names:
            tid = await client.find_team_id(row.org, n, token=token)
            if tid is None:
                logger.warning("恢复：%s 里没有团队 %s，跳过", row.org, n)
                continue
            await client.add_team_repo(tid, row.org, row.repo_name, token=token)


# ---- 真删 / 清登记 ----------------------------------------------------------------


async def forget_featured(session: AsyncSession, repo_id: int) -> None:
    """仓库没了：它的精选来历、指向它的公司预装、待处理标记都没用了。"""
    for model in (PoolFeaturedItem, CompanyPreset, SkillDeparture):
        await session.exec(sa.delete(model).where(model.repo_id == repo_id))
    await session.commit()


async def forget_records(session: AsyncSession, repo_id: int, org: str, skill_name: str, *, shares: bool = True) -> None:
    """仓库真没了：owner 登记、分享范围、精选来历、公司预装、待处理按 id 清；老点对点分享按名字清。
    每样各清各的，清失败不算删除失败（留下的旧行按 id 对不上任何现存仓库，不会错判）。"""
    async def _shares(s, rid):
        rows = (await s.exec(select(SkillShare).where(
            sa.func.lower(SkillShare.skill_org) == org.lower(),
            sa.func.lower(SkillShare.skill_name) == skill_name.lower(),
        ))).all()
        for r in rows:
            await s.delete(r)
        await s.commit()

    steps = [("owner 登记", skill_owners.forget), ("分享范围", skill_scopes.forget_repo),
             ("精选来历 / 公司预装 / 待处理", forget_featured)]
    if shares:
        steps.insert(0, ("点对点分享", _shares))
    for what, fn in steps:
        try:
            await fn(session, repo_id)
        except Exception:  # noqa: BLE001
            await session.rollback()
            logger.exception("清 skill %s失败 %s/%s", what, org, skill_name)


async def purge(session: AsyncSession, client, token: str, row: SkillArchive) -> None:
    """到期真删。只删停在归档 org、名字是 archived-<id> 的那个仓库；它不在那（被人从 Gitea 里挪走了）就不删、
    只记日志，登记照留（不能把别处的仓库删掉）。"""
    repo = await client.get_repo_by_id(row.repo_id, token=token)
    if repo is not None:
        # 恢复做到一半时归档区里的名字可能已改回原名
        if repo.owner_login.casefold() != ARCHIVE_ORG or repo.name not in (archived_name(row.repo_id), row.repo_name):
            logger.warning("归档到期：%s 已不在归档区（%s），不删", row.repo_id, repo.full_name)
            return
        await client.delete_repo(ARCHIVE_ORG, repo.name, token=token)
    # 原名下现在要是有别的仓库，按名字记的老点对点分享是它的，不清
    now = await client.get_repo(row.org, row.repo_name, token=token)
    await forget_records(session, row.repo_id, row.org, row.skill_name, shares=now is None)
    po, pn = parked_id(row)
    await session.exec(sa.delete(SkillShare).where(_same_name(SkillShare, po, pn)))
    await session.commit()
    await skill_stats.forget_skill_id(session, f"{po}/{pn}")
    await session.delete(row)
    await session.commit()
    await skill_audit.record(
        "skill.purge", session=session, actor=skill_lifecycle.SYSTEM_ACTOR, org=row.org,
        skill_name=row.skill_name, repo_id=row.repo_id,
    )


async def sweep_once() -> None:
    """一轮：做到一半的归档续完；到期的真删。恢复做到一半的不在这里续——要问 bo，交给用户再点一次。"""
    client = _client()
    token = settings.gitea_admin_token
    if client is None or not token:
        return
    now = datetime.now(timezone.utc)
    async with database.async_session_factory() as session:
        ids = (await session.exec(select(SkillArchive.repo_id))).all()
        for rid in ids:
            row = await session.get(SkillArchive, rid)
            if row is None:
                continue
            try:
                if row.state == ARCHIVING:
                    async with skill_scopes.name_lock(row.org, row.repo_name):
                        # 排队期间可能已被恢复（行删了）：按库里的现状重读，别把恢复好的又藏回去
                        row = await session.get(SkillArchive, rid, populate_existing=True)
                        if row is not None and row.state == ARCHIVING:
                            await _archive_steps(session, client, token, row)
                elif row.state == ARCHIVED and purge_at(row) > now:
                    # 这个修复之前归档的，按名字记的账还在原名下：原名还空着（没被同名新建占用）就挪开，
                    # 原名下的账只可能是它的。挪过的再挪是空操作
                    # ponytail: 每轮每条问一次 Gitea；归档行多了给行加个「已挪」标记
                    async with skill_scopes.name_lock(row.org, row.repo_name):
                        row = await session.get(SkillArchive, rid, populate_existing=True)
                        if (row is not None and row.state == ARCHIVED
                                and await _only_archive_for_path(session, row)
                                and await client.get_repo(row.org, row.repo_name, token=token) is None):
                            await _park(session, row)
                elif row.state in (ARCHIVED, RESTORING) and purge_at(row) <= now:
                    # 恢复失败停在 restoring 的也到期照删——purge 只删还停在归档区里的那个仓库；
                    # 已经搬回原处的（恢复做到一半）不删，留给再点一次恢复
                    async with skill_scopes.name_lock(row.org, row.repo_name):
                        row = await session.get(SkillArchive, rid, populate_existing=True)
                        if row is not None:
                            await purge(session, client, token, row)
            except Exception:  # noqa: BLE001
                await session.rollback()
                logger.exception("归档区处理 %s 失败，下一轮再试", rid)


async def _only_archive_for_path(session: AsyncSession, row: SkillArchive) -> bool:
    """原路径只有这一条归档：同名删了重建又删（升级前）会有好几条，原名下的老账分不清是谁的，谁都不挪。"""
    n = (await session.exec(select(sa.func.count()).select_from(SkillArchive).where(
        sa.func.lower(SkillArchive.org) == row.org.lower(),
        sa.func.lower(SkillArchive.repo_name) == row.repo_name.lower(),
    ))).one()
    return n == 1


async def run_archive_sweeper(interval: float) -> None:
    # 启动先扫一轮：升级上来时老归档的按名字记的账要尽早挪开，不等一个间隔
    while True:
        try:
            await sweep_once()
        except Exception:  # noqa: BLE001
            logger.exception("归档区扫描失败")
        await asyncio.sleep(interval)


async def archived_repo_ids(session: AsyncSession, repo_ids) -> set[int]:
    ids = list(repo_ids)
    if not ids:
        return set()
    return set((await session.exec(select(SkillArchive.repo_id).where(SkillArchive.repo_id.in_(ids)))).all())
