"""Write-through and periodic reconciliation for the Skill catalog."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging

import sqlalchemy as sa
from fastapi import Depends
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from . import database, skill_catalog_acl as acl
from .config import settings
from .gitea import service
from .gitea.catalog_reads import reuse_org_pages
from .gitea.client import GiteaClient
from .gitea.models import GiteaRepo
from .skill_acl_models import SkillOwner
from .skill_catalog_models import SkillCatalogEntry as Entry, SkillCatalogState as State
from .skill_catalog_models import (
    SkillCatalogMembership as Membership,
    SkillCatalogOrg as Org,
    SkillCatalogRepoUser as RepoUser,
    SkillCatalogTeam as Team,
    SkillCatalogTeamRepo as TeamRepo,
)

logger = logging.getLogger(__name__)
_STATE_ID = 1


def enabled() -> bool:
    return settings.skill_catalog_enabled and bool(settings.gitea_admin_token)


async def ready(session: AsyncSession | None) -> bool:
    if session is None or not enabled():
        return False
    try:
        reconciled_at = (await session.exec(
            select(State.reconciled_at).where(State.id == _STATE_ID)
        )).first()
    except sa.exc.SQLAlchemyError:
        await session.rollback()
        logger.exception("Skill 目录索引不可用，使用 Gitea 列表")
        return False
    oldest = datetime.now(timezone.utc) - timedelta(seconds=2 * settings.skill_catalog_interval)
    return reconciled_at is not None and datetime.fromisoformat(reconciled_at) > oldest


async def catalog_read_context(session: AsyncSession = Depends(database.get_session)):
    """Keep automatic installation work out of indexed read requests."""
    if await ready(session):
        from .auth.gitea_provisioning import defer_preset_sync

        with defer_preset_sync():
            yield
    else:
        with reuse_org_pages():
            yield


async def _advance_revision(session: AsyncSession, expected: int | None = None) -> int | None:
    """Serialize publishers via the same singleton row on SQLite and PostgreSQL."""
    insert = sqlite_insert if session.bind.dialect.name == "sqlite" else pg_insert
    await session.exec(insert(State).values(id=_STATE_ID, revision=0).on_conflict_do_nothing())
    update = sa.update(State).where(State.id == _STATE_ID)
    if expected is not None:
        update = update.where(State.revision == expected)
    return (await session.exec(
        update.values(revision=State.revision + 1).returning(State.revision)
    )).scalar_one_or_none()


async def _entry(client: GiteaClient, repo: GiteaRepo, token: str) -> Entry | None:
    name = service.from_gitea_repo(repo.name)
    if name is None or not repo.owner_login:
        return None
    display, blurb = service.split_repo_description(repo.description, fallback=name)
    topics = repo.topics
    if topics is None:
        topics = await client.get_repo_topics(repo.owner_login, repo.name, token=token)
    topic_set = {topic.lower() for topic in topics}
    return Entry(
        repo_id=repo.id,
        owner_login=repo.owner_login,
        owner_key=repo.owner_login.lower(),
        owner_display_name=repo.owner_display_name,
        repo_name=repo.name,
        repo_key=repo.name.lower(),
        skill_name=name,
        skill_id=f"{repo.owner_login}/{name}",
        display_name=display,
        blurb=blurb,
        category=service.repo_category(repo),
        topics=topics,
        preinstalled=service.TOPIC_PRESET in topic_set,
        locked=service.TOPIC_LOCKED in topic_set,
        private=repo.private,
        internal=repo.internal,
        archived=repo.archived,
        stars_count=repo.stars_count,
        created_at=repo.created_at.isoformat() if repo.created_at else None,
        updated_at=repo.updated_at.isoformat() if repo.updated_at else None,
        synced_at=datetime.now(timezone.utc).isoformat(),
    )


async def invalidate() -> None:
    async with database.async_session_factory() as session:
        await _advance_revision(session)
        await session.exec(sa.update(State).where(State.id == _STATE_ID).values(reconciled_at=None))
        await session.commit()


async def repo_changed(client: GiteaClient, *paths: tuple[str, str | None]) -> None:
    """Refresh all affected coordinates after a successful write, including moves."""
    token = settings.gitea_admin_token
    if not enabled():
        return
    skill_paths = {(owner.lower(), name.lower() if name else None) for owner, name in paths
                   if name is None or service.is_skill_repo(name)}
    if not skill_paths:
        return
    try:
        async with database.async_session_factory() as session:
            await _advance_revision(session)
            removed = set()
            entries = {}
            for owner, name in sorted(skill_paths):
                repo = None
                path_filter = Entry.owner_key == owner
                if name is None:
                    org = await client.get_org(owner, token=token)
                    await _refresh_org(session, client, owner, org, token)
                    if org is not None:
                        continue
                else:
                    path_filter = sa.and_(path_filter, Entry.repo_key == name)
                    repo = await client.get_repo(owner, name, token=token)
                    if repo is not None:
                        entry = await _entry(client, repo, token)
                        if entry is not None:
                            entries[entry.repo_id] = entry
                removed.update((await session.exec(select(Entry.repo_id).where(path_filter))).all())
                await session.exec(sa.delete(Entry).where(path_filter))
                if repo is not None and repo.id in entries:
                    new_stars = await acl.stars(client, repo, token)
                    await session.exec(sa.delete(RepoUser).where(RepoUser.repo_id == repo.id, RepoUser.kind == "star"))
                    session.add_all(new_stars)
                    if repo.id not in removed or len(skill_paths) > 1:
                        people = await acl.collaborators(
                            client, repo, token, infer_owner=service.is_company_org(repo.owner_login),
                        )
                        await session.exec(sa.delete(RepoUser).where(
                            RepoUser.repo_id == repo.id, RepoUser.kind == "collaborator",
                        ))
                        session.add_all(people)
            if entries:
                await session.exec(sa.delete(Entry).where(Entry.repo_id.in_(entries)))
                session.add_all(entries.values())
            for repo_id in removed - entries.keys():
                await session.exec(sa.delete(RepoUser).where(RepoUser.repo_id == repo_id))
                await session.exec(sa.delete(TeamRepo).where(TeamRepo.repo_id == repo_id))
            await session.commit()
    except Exception:
        # The Gitea operation already committed. Avoid retrying it or serving a
        # known-incomplete projection while the reconciler repairs the index.
        logger.exception("Skill 目录写穿失败 paths=%s", sorted(skill_paths))
        await _invalidate_after_error()


async def _refresh_org(session, client, owner, org, token):
    keys = select(Team.team_key).where(Team.org_key == owner)
    await session.exec(sa.delete(Membership).where(sa.or_(
        sa.and_(Membership.kind == "org", Membership.scope_key == owner),
        sa.and_(Membership.kind == "team", Membership.scope_key.in_(keys)),
    )))
    await session.exec(sa.delete(TeamRepo).where(TeamRepo.team_key.in_(keys)))
    await session.exec(sa.delete(Team).where(Team.org_key == owner))
    await session.exec(sa.delete(Org).where(Org.owner_key == owner))
    if org is not None:
        snapshot = acl.AccessSnapshot()
        ids = set((await session.exec(select(Entry.repo_id).where(Entry.owner_key == owner))).all())
        await acl.collect_org(snapshot, client, org, ids, token)
        session.add_all([*snapshot.orgs, *snapshot.teams, *snapshot.memberships, *snapshot.team_repos])


async def team_members_changed(client: GiteaClient, team_id: str) -> None:
    if not enabled():
        return
    try:
        async with database.async_session_factory() as session:
            org = (await session.exec(select(Team.org_key).where(Team.team_key == team_id))).first()
        if org is None:
            org = await client.catalog_team_org(team_id, token=settings.gitea_admin_token)
        if org:
            await repo_changed(client, (org, None))
    except Exception:
        logger.exception("Skill 目录团队成员写穿失败 team=%s", team_id)
        await _invalidate_after_error()


async def _invalidate_after_error() -> None:
    try:
        await invalidate()
    except Exception:
        logger.exception("无法标记 Skill 目录索引为失效")


async def acl_changed(
    client: GiteaClient, owner: str, name: str, *, team_id: str | None = None, collaborator: str | None = None,
) -> None:
    if not enabled() or not service.is_skill_repo(name):
        return
    token = settings.gitea_admin_token
    try:
        async with database.async_session_factory() as session:
            await _advance_revision(session)
            repo = await client.get_repo(owner, name, token=token)
            if repo is None:
                return  # delete/transfer has its own write-through
            if team_id:
                await session.exec(sa.delete(TeamRepo).where(TeamRepo.repo_id == repo.id, TeamRepo.team_key == team_id))
                team_repo_id = await client.catalog_team_repo_id(team_id, owner, name, token=token)
                if team_repo_id == repo.id:
                    session.add(TeamRepo(repo_id=repo.id, team_key=team_id))
            elif collaborator:
                username = collaborator.lower()
                await session.exec(sa.delete(RepoUser).where(
                    RepoUser.repo_id == repo.id, RepoUser.kind == "collaborator", RepoUser.username == username,
                ))
                if await client.is_collaborator(owner, name, collaborator, token=token):
                    admin = await client.collaborator_permission(owner, name, collaborator, token=token) == "admin"
                    session.add(RepoUser(repo_id=repo.id, kind="collaborator", username=username, admin=admin))
            await session.commit()
    except Exception:
        logger.exception("Skill 目录权限写穿失败 %s/%s", owner, name)
        await _invalidate_after_error()


async def reconcile(client: GiteaClient, *, token: str) -> bool:
    """Publish only a complete scan and never overwrite a concurrent write-through."""
    async with database.async_session_factory() as session:
        revision = (await session.exec(select(State.revision).where(State.id == _STATE_ID))).first() or 0
        known = set((await session.exec(select(Entry.repo_id))).all())
        registered = set((await session.exec(select(SkillOwner.repo_id))).all())

    source_repos = {}
    entries: dict[int, Entry] = {}
    last_id = 0
    page = 1
    while repos := await client.list_catalog_repos(token=token, page=page):
        for repo in repos:
            if repo.id <= last_id:
                # Offset pagination shifted during the scan.
                return False
            last_id = repo.id
            entry = await _entry(client, repo, token)
            if entry is not None:
                entries[entry.repo_id] = entry
                source_repos[repo.id] = repo
        page += 1

    # A deletion between offset pages can skip a live repo. Confirm missing
    # known IDs with the admin token before deleting their catalog entries.
    for repo_id in known - entries.keys():
        repo = await client.get_repo_by_id(repo_id, token=token)
        if repo is not None:
            entry = await _entry(client, repo, token)
            if entry is not None:
                entries[entry.repo_id] = entry
                source_repos[repo.id] = repo

    access = await acl.collect(client, source_repos, registered, token)
    async with database.async_session_factory() as session:
        if await _advance_revision(session, expected=revision) is None:
            return False
        await session.exec(sa.delete(Entry))
        session.add_all(entries.values())
        inferred = await access.publish(session, entries)
        await session.exec(sa.update(State).where(State.id == _STATE_ID).values(
            reconciled_at=datetime.now(timezone.utc).isoformat(),
        ))
        await session.commit()
    logger.info("Skill 目录对账完成 entries=%d inferred_owners=%d", len(entries), inferred)
    return True


async def run_reconciler(client: GiteaClient) -> None:
    while True:
        delay = settings.skill_catalog_interval
        try:
            if not await reconcile(client, token=settings.gitea_admin_token):
                delay = min(2, delay)
        except Exception:
            logger.exception("Skill 目录对账失败")
            delay = min(15, delay)
        await asyncio.sleep(delay)
