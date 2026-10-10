"""个人 skill 迁入公司（设计稿 §8）：组织用户第一次把自己名下的 skill 分享出去时，bh 把它
transfer 进公司 org，用户无感；旧 id 经 skill_aliases 永久转发。

调用方在动手之前把该校验的都校验完（还在这家公司、分享目标合法）——仓库一旦搬了就不搬回去。
transfer 之后先落"收尾没做完"的标记（owner 登记 origin=migrate:pending），再做收尾；收尾每一步
幂等，没做完的下次在公司路径上分享时接着做（resettle_if_pending），做完才把标记改成 migrate。
"""

from __future__ import annotations

import contextlib
import logging

import sqlalchemy as sa
from fastapi import HTTPException
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from . import skill_aliases, skill_audit, skill_authz, skill_owners, skill_scopes, skill_stats
from .auth.db import get_user_db
from .gitea import service as gitea_service
from .gitea.access import SkillsAccess
from .gitea.errors import GiteaError, GiteaNotFound
from .gitea.models import GiteaRepo
from .skill_acl_models import SkillOwner
from .skill_share_models import SkillShare

logger = logging.getLogger(__name__)


def is_my_personal_skill(access: SkillsAccess, repo: GiteaRepo) -> bool:
    """在我个人名下、而我是组织用户：分享前要先迁入公司。"""
    return bool(
        access.gitea_username
        and repo.owner_login.casefold() == access.gitea_username.casefold()
        and access.tenant.org_id
    )


# owner 登记的 origin：``migrate:pending:<旧 org>`` = 正在迁（transfer 之前就落下，之后不管断在哪都能接着做），
# ``migrate`` = 收尾做完。迁之前创建者装着它（star）就带 ``;star`` 后缀，收尾时替他装回去——
# transfer + 改私有之后 Gitea 上的 star 没了
PENDING = "migrate:pending"
DONE = "migrate"
RESTAR = ";star"


def _pending_origin(old_org: str, restar: bool = False) -> str:
    return f"{PENDING}:{old_org}{RESTAR if restar else ''}"


def _pending_old_org(row: SkillOwner | None) -> str | None:
    if row is None or not row.origin.startswith(PENDING):
        return None
    rest = row.origin.split(":", 2)[2] if row.origin.count(":") >= 2 else ""
    return rest.removesuffix(RESTAR)


def _pending_restar(row: SkillOwner | None) -> bool:
    return _pending_old_org(row) is not None and row.origin.endswith(RESTAR)


async def into_company(
    session: AsyncSession, access: SkillsAccess, admin_token: str, repo: GiteaRepo
) -> GiteaRepo:
    """把我名下的 skill 迁进我公司的 org，返回迁完后的仓库。名字在公司里已被占用 → 409；已经迁过 → 原样返回。"""
    assert access.user is not None
    company = gitea_service.company_org_slug(access.tenant.org_id or "")
    name = gitea_service.from_gitea_repo(repo.name) or repo.name
    if await access.client.get_org(company, token=admin_token) is None:
        raise HTTPException(status_code=503, detail="公司空间还没准备好，请稍后再试")
    # 旧路径的锁也拿着（先旧后新）：个人 skill 的点对点分享 / 撤销按旧路径寻址，得和搬家串行
    async with skill_scopes.name_lock(repo.owner_login, repo.name), skill_scopes.name_lock(company, repo.name):
        existing = await access.client.get_repo(company, repo.name, token=admin_token)
        if existing is not None:
            if existing.id == repo.id:
                # 并发的另一个分享请求刚迁完——它的收尾可能没做完（标记还在），这里接着做完再返回，
                # 否则回去用创建者的 PAT 读这个已私有的仓库会 404
                row = (await session.exec(select(SkillOwner).where(SkillOwner.repo_id == repo.id))).first()
                old = _pending_old_org(row)
                if old is not None:
                    await _settle(session, access, admin_token, old, existing, company, row.skill_name,
                                  restar=_pending_restar(row), owner_uid=row.owner_user_id)
                return existing
            raise HTTPException(status_code=409, detail=f"公司里已有同名 skill：{name}，请先改名")
        # 目的地以前住过别的仓库（删了）：指向它的老别名要先清掉，不然那些老链接会落到这次搬来的仓库上
        await skill_aliases.forget_old(session, company, name)
        # 公司路径下残留的点对点分享行（上一个同名仓库被删时没清干净的）：目的地已确认不存在，
        # 它们不可能有效，全部清掉，否则收尾会把旧受众加成新仓库的读协作者
        for stale in (await session.exec(select(SkillShare).where(
            sa.func.lower(SkillShare.skill_org) == company.lower(),
            sa.func.lower(SkillShare.skill_name) == name.lower(),
        ))).all():
            await session.delete(stale)
        await session.commit()
        # 迁走前他自己装着没有（transfer + 改私有后 star 会丢）：问不到按装着算——自己建的 skill
        # 新建时就自动装上了，多装回一次无害，漏装回来他在助手里就看不到了
        try:
            was_starred = await access.client.is_starred(repo.owner_login, repo.name, token=access.token)
        except GiteaError:
            was_starred = True
        # transfer 之前先落"正在迁"的标记（按仓库 id 记，带着旧 org）：transfer 之后不管断在哪，
        # 下次在公司路径上分享都能从这里接着做。标记落不下就什么都还没发生
        try:
            await skill_owners.record(
                session, repo.id, company, name, access.user.id, _pending_origin(repo.owner_login, was_starred)
            )
        except Exception:  # noqa: BLE001
            with contextlib.suppress(Exception):
                await session.rollback()
            logger.exception("迁入公司前落标记失败 %s/%s", repo.owner_login, name)
            raise HTTPException(status_code=500, detail="后端调用失败")
        moved = None
        try:
            await access.client.transfer_repo(repo.owner_login, repo.name, new_owner=company, token=admin_token)
            moved = await access.client.get_repo(company, repo.name, token=admin_token)
        except GiteaError as exc:
            # 失败不等于没搬（超时 / 断线时 Gitea 可能已经搬了）：按 id 探一下目的地。
            # 探也探不到（同一次故障）：不能当作没搬——标记留着，让用户稍后再试，那时 recover_pending 会接手
            try:
                moved = await access.client.get_repo(company, repo.name, token=admin_token)
            except GiteaError:
                logger.warning("迁入公司：transfer 失败且目的地探不到，标记留着稍后重试 %s/%s", company, repo.name, exc_info=True)
                raise HTTPException(status_code=503, detail="分享暂时没做成，请稍后再试")
            if moved is None or moved.id != repo.id:
                with contextlib.suppress(Exception):  # 没搬成：标记撤掉（留着也不碍事，个人仓库不查这张表）
                    await skill_owners.forget(session, repo.id)
                await skill_audit.record(
                    "skill.migrate", session=session, actor=access.user.id, org=company, skill_name=name,
                    repo_id=repo.id, result=skill_audit.FAILED, error=str(exc)[:200], **{"from": repo.owner_login},
                )
                if exc.status_code in (401, 403):
                    raise HTTPException(status_code=503, detail="分享功能暂不可用")
                logger.exception("迁入公司失败 %s/%s → %s", repo.owner_login, repo.name, company)
                raise HTTPException(status_code=500, detail="后端调用失败")
        if moved is None or moved.id != repo.id:
            raise HTTPException(status_code=500, detail="后端调用失败")
        await _settle(session, access, admin_token, repo.owner_login, moved, company, name,
                      restar=was_starred, owner_uid=access.user.id)
    return moved


async def recover_pending(
    session: AsyncSession, access: SkillsAccess, admin_token: str, org: str, skill_name: str
) -> GiteaRepo | None:
    """分享 / 看分享范围之前先看这个名字有没有一次没收尾完的迁移（按旧路径或公司路径都认）。

    要在用创建者 PAT 读仓库之前做：仓库已经私有、他的 admin 位又没补上时，PAT 读到的是 404，
    别名也可能还没写，只有 admin token 按登记找得到它。找到就把收尾做完，返回迁完后的仓库。
    """
    assert access.user is not None
    if not access.tenant.org_id:
        return None
    company = gitea_service.company_org_slug(access.tenant.org_id)
    row = (await session.exec(select(SkillOwner).where(
        SkillOwner.skill_org == company.lower(), SkillOwner.skill_name == skill_name.lower(),
        SkillOwner.owner_user_id == access.user.id,
    ))).first()
    old = _pending_old_org(row)
    if old is None or org.casefold() not in (old.casefold(), company.casefold()):
        return None
    # 收尾会用 admin token 给他补 admin 位：先确认他此刻还在这家公司（令牌可能是离职前签的）
    m = await skill_authz.member(access, fresh=True)
    if m is not None and gitea_service.company_org_slug(m.org_id or "").casefold() != company.casefold():
        raise HTTPException(status_code=403, detail="你不在这个 skill 所属的公司")
    repo_name = gitea_service.to_gitea_repo(skill_name)
    async with skill_scopes.name_lock(old, repo_name), skill_scopes.name_lock(company, repo_name):
        moved = await access.client.get_repo(company, repo_name, token=admin_token)
        if moved is None or moved.id != row.repo_id:
            # transfer 没发生（标记落了、进程死在 transfer 之前）：撤掉标记，按普通个人 skill 走
            await skill_owners.forget(session, row.repo_id)
            return None
        if org.casefold() == old.casefold():
            # 从旧路径进来的：旧路径下要是又有了一个仓库（fork / 手建），那这个请求是冲着它去的，
            # 不能被转到迁走的那个上；收尾留给从公司路径进来的请求做
            try:
                at_old = await access.client.get_repo(old, repo_name, token=admin_token)
            except GiteaNotFound:  # Gitea 给旧路径留的跳转在客户端里就是"没有"
                at_old = None
            if at_old is not None and at_old.id != row.repo_id:
                return None
        await _settle(session, access, admin_token, old, moved, company, row.skill_name,
                      restar=_pending_restar(row), owner_uid=row.owner_user_id)
    return moved


async def resettle_if_pending(session: AsyncSession, access: SkillsAccess, admin_token: str, repo: GiteaRepo) -> None:
    """公司 skill 上的分享：上次迁入的收尾没做完就先补完。做不完（改不成私有）就不分享。"""
    row = (await session.exec(select(SkillOwner).where(SkillOwner.repo_id == repo.id))).first()
    old = _pending_old_org(row)
    if old is None:
        return
    # 旧路径的锁也拿（先旧后新，和 into_company / recover_pending 一致）：排在旧路径锁上的点对点
    # 分享 / 撤销不能在收尾扫旧路径分享行的时候改它
    async with skill_scopes.name_lock(old or repo.owner_login, repo.name), skill_scopes.name_lock(repo.owner_login, repo.name):
        # 可能是代行的组织管理员触发的：owner 照登记的记，装回留给 owner 自己（_settle 里判）
        await _settle(session, access, admin_token, old, repo, repo.owner_login, row.skill_name,
                      restar=_pending_restar(row), owner_uid=row.owner_user_id)


async def _twice(what: str, coro_factory) -> bool:
    """收尾里的 Gitea 调用各试两次；都不成返回 False。"""
    for attempt in (1, 2):
        try:
            await coro_factory()
            return True
        except GiteaError:
            logger.warning("迁入收尾：%s 失败（第 %d 次）", what, attempt, exc_info=True)
    return False


async def _settle(
    session, access: SkillsAccess, token: str, old_org: str, moved: GiteaRepo, company: str, name: str,
    *, restar: bool = False, owner_uid: str | None = None,
):
    """仓库已经在公司里：把收尾做完。每一步都幂等，可以反复跑。

    必须做成的：别名（旧 id 唯一的对照）、改私有（否则分享范围形同虚设）——做不成就 503，
    标记留着，下次分享时接着做。其余（创建者 admin 位、老分享行、被分享方的协作者位、调用量
    并到新 id、替创建者装回）尽力，没成的记进审计。

    owner_uid：登记的 owner（创建者）。收尾可能是代行的组织管理员的请求触发的，登记不能换成他。
    restar：迁之前创建者装着它。star 只能用创建者自己的 PAT 点——触发者不是他时不装，标记留成
    「没收尾完（要装回）」，他下次分享 / 看分享范围时 recover_pending 接着做（其余步骤都幂等）。
    """
    assert access.user is not None
    if old_org:
        try:
            await skill_aliases.record(session, old_org, name, company, name, moved.id)
        except Exception:  # noqa: BLE001
            logger.exception("迁入公司后写别名失败 %s/%s", old_org, name)
            with contextlib.suppress(Exception):
                await session.rollback()
            raise HTTPException(status_code=503, detail="分享暂时没做成，请稍后再试")
    # 个人空间的仓库是公开的；进了公司要变私有，分享范围才真的管用
    if not await _twice("改私有", lambda: access.client.update_repo(company, moved.name, token=token, private=True)):
        raise HTTPException(status_code=503, detail="分享暂时没做成，请稍后再试")
    # 创建者的 admin 位也必须做成：仓库已经私有，没有它创建者自己都打不开这个 skill。
    # 给的是创建者，不是触发这次收尾的人（可能是代行的组织管理员）
    owner_uid = owner_uid or access.user.id
    creator = access.gitea_username if owner_uid == access.user.id else get_user_db().get_gitea_username(owner_uid)
    if not creator:
        raise HTTPException(status_code=503, detail="分享暂时没做成，请稍后再试")
    if not await _twice("创建者 admin 位", lambda: access.client.add_collaborator(
        company, moved.name, creator, permission="admin", token=token
    )):
        raise HTTPException(status_code=503, detail="分享暂时没做成，请稍后再试")
    problems: list[str] = []
    # 老的点对点分享行改到新路径；新路径下已有同一接收者的行（上一个同名仓库留下的）就丢掉旧行。
    # 仓库变私有后被分享方靠协作者位才看得到：Gitea transfer 可能把他们的协作者位清掉了，再补一次
    udb = get_user_db()
    # 旧路径下又住了别的仓库（fork / 手建）：那里的分享行是它的，不能搬过来
    old_reused = False
    if old_org:
        try:
            at_old = await access.client.get_repo(old_org, moved.name, token=token)
        except GiteaNotFound:
            at_old = None  # Gitea 给旧路径留的跳转在客户端里就是"没有"
        except GiteaError:
            # 问不到就不能当作空着（搬错了行会把别人的受众加到这个仓库上）：留标记，稍后再试
            raise HTTPException(status_code=503, detail="分享暂时没做成，请稍后再试")
        old_reused = at_old is not None and at_old.id != moved.id
    if old_org and not old_reused:
        rows = (await session.exec(select(SkillShare).where(
            sa.func.lower(SkillShare.skill_org) == old_org.lower(),
            sa.func.lower(SkillShare.skill_name) == name.lower(),
        ))).all()
        for r in rows:
            r.skill_org, r.skill_name = company, name
            session.add(r)
        if rows:
            await session.commit()
        # 调用量 / 最近使用按 "org/名字" 记：旧 id 的行并到新 id，不然详情页的调用量从 0 起算
        try:
            # 新 id 和列表 / 详情里的 SkillSummary.id 同一个写法（Gitea 的 owner 大小写 + 对外名）
            new_id = f"{moved.owner_login}/{gitea_service.public_skill_name(moved.name)}"
            company_display = getattr(moved, "owner_display_name", None) or company
            await skill_stats.move_skill_id(session, f"{old_org}/{name}", new_id, company_display)
        except Exception:  # noqa: BLE001
            with contextlib.suppress(Exception):
                await session.rollback()
            logger.warning("迁入收尾：调用量并到新 id 失败 %s/%s", old_org, name, exc_info=True)
            problems.append("stats_not_moved")
    for r in (await session.exec(select(SkillShare).where(
        sa.func.lower(SkillShare.skill_org) == company.lower(), sa.func.lower(SkillShare.skill_name) == name.lower(),
    ))).all():
        who = udb.get_gitea_username(r.recipient_user_id)
        if not who:
            continue
        # 协作者位没被 transfer 清掉的不动（分享前就是可写 / admin 的，一 PUT 就降级了）。
        # 查不到就不动手：查失败两次也 503，不能凭猜测给一个 read 把人降级
        still: bool | None = None
        for _ in (1, 2):
            try:
                still = await access.client.is_collaborator(company, moved.name, who, token=token)
                break
            except GiteaError:
                logger.warning("迁入收尾：查协作者位失败 %s", who, exc_info=True)
        if still is None:
            raise HTTPException(status_code=503, detail="分享暂时没做成，请稍后再试")
        if still:
            continue
        # 要补的协作者位是这里建的：先把标记落下再动手——响应丢了、下次重试查到"已是协作者"时，
        # 标记已经是 True，以后撤销这条分享才会连协作者位一起撤
        if not r.created_collaborator:
            r.created_collaborator = True
            session.add(r)
            await session.commit()
        try:
            await access.client.add_collaborator(company, moved.name, who, permission="read", token=token)
        except GiteaError as exc:
            if isinstance(exc, GiteaNotFound) or exc.status_code == 422:
                await session.delete(r)
                await session.commit()
                problems.append(f"share_dropped:{r.recipient_user_id}")
                continue
            if not await _twice("被分享方协作者位", lambda who=who: access.client.add_collaborator(
                company, moved.name, who, permission="read", token=token
            )):
                raise HTTPException(status_code=503, detail="分享暂时没做成，请稍后再试")
    origin = DONE
    if restar and owner_uid != access.user.id:
        origin = _pending_origin(old_org, True)  # 装回还欠着，留给创建者自己的请求
        problems.append("restar_deferred")
    # 替他装回去：仓库已私有，他刚补上 admin 位，用他自己的 PAT 点得动。PUT star 幂等
    elif restar and not await _twice("替创建者装回", lambda: access.client.star_repo(company, moved.name, token=access.token)):
        origin = _pending_origin(old_org, True)  # 没装上也留着，下次接着装；这次分享照常完成
        problems.append("restar_failed")
    await skill_owners.record(session, moved.id, company, name, owner_uid, origin)
    await skill_audit.record(
        "skill.migrate", session=session, actor=access.user.id, repo=moved,
        **{"from": old_org}, **({"problems": problems} if problems else {}),
    )
