"""SQL filtering and pagination over authorized catalog candidates."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

import sqlalchemy as sa
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from .gitea import service
from .gitea.access import SkillsAccess
from .gitea.client import GiteaClient
from .gitea.models import GiteaRepo, GiteaUser
from .skill_catalog_filters import Installation, InstallStatus, make_facets
from .skill_archive import ARCHIVE_ORG
from .skill_acl_models import SkillArchive, SkillOwner, SkillScope
from .skill_catalog_models import (
    SkillCatalogEntry as Entry,
    SkillCatalogMembership as Membership,
    SkillCatalogOrg as Org,
    SkillCatalogRepoUser as RepoUser,
    SkillCatalogTeam as Team,
    SkillCatalogTeamRepo as TeamRepo,
)
from .skill_share_models import SkillShare
from .skill_stats_models import SkillCallDaily


@dataclass(frozen=True)
class CatalogQuery:
    conditions: Sequence
    order: Sequence

    async def facets(self, session: AsyncSession):
        categories = (await session.exec(select(Entry.category).where(*self.conditions).distinct())).all()
        return make_facets(categories)

    def filtered(
        self,
        *,
        category: str | None,
        install_status: InstallStatus | None,
        installation: Installation | None,
        candidates: list[str] | None = None,
    ) -> CatalogQuery:
        conditions = list(self.conditions)
        if category is not None:
            conditions.append(Entry.category == category if category else Entry.category.is_(None))
        if install_status and installation:
            locked = Entry.locked.is_(True)
            if installation.pool_org:
                locked = sa.and_(locked, sa.or_(
                    Entry.owner_key != installation.pool_org,
                    Entry.repo_id.in_(installation.selected_ids),
                ))
            installed = sa.or_(
                locked,
                Entry.preinstalled.is_(True) if installation.starred_ids is None
                else Entry.repo_id.in_(installation.starred_ids),
            )
            conditions.append(installed if install_status == "installed" else ~installed)
        if candidates:
            conditions.append(Entry.skill_id.in_({value for value in candidates if value}))
        return CatalogQuery(conditions, self.order)

    async def orgs(self, session: AsyncSession) -> Sequence:
        return (await session.exec(select(Entry.owner_login, Entry.owner_display_name)
                                   .where(*self.conditions).distinct().order_by(Entry.owner_login))).all()

    async def count(self, session: AsyncSession) -> int:
        return (await session.exec(select(sa.func.count()).select_from(Entry).where(*self.conditions))).one()

    def ordering(self, sort: str | None):
        order = list(self.order)
        if sort == "calls":
            calls = select(sa.func.coalesce(sa.func.sum(SkillCallDaily.count), 0)).where(
                SkillCallDaily.skill_id == Entry.skill_id,
            ).correlate(Entry).scalar_subquery()
            order.insert(0, calls.desc())
        return order

    async def entries(
        self, session: AsyncSession, *,
        limit: int | None = None, offset: int = 0, sort: str | None = None,
    ) -> Sequence[Entry]:
        stmt = select(Entry).where(*self.conditions).order_by(*self.ordering(sort))
        if limit is not None:
            stmt = stmt.offset(offset).limit(limit)
        return (await session.exec(stmt)).all()


def preset_order(presets: Sequence[str], *, org: str | None, ranked: bool) -> list:
    priority = {preset.lower(): index for index, preset in enumerate(presets)}
    owner_rank = sa.case(priority, value=Entry.owner_key, else_=len(priority)) if priority else sa.literal(0)
    order = []
    rank = service.preset_skill_rank() if ranked else {}
    if rank:
        exact = [(sa.and_(Entry.owner_login == owner, Entry.repo_name == name), place)
                 for (owner, name), place in rank.items()]
        by_name = {}
        for (_, name), place in rank.items():
            by_name.setdefault(name, place)
        inherited = [(sa.and_(Entry.owner_key.in_(priority), Entry.repo_name == name), place)
                     for name, place in by_name.items()]
        order.append(sa.case(*exact, *inherited, else_=len(rank)))
    if org is None:
        order.append(owner_rank)
        if priority:
            order.append(sa.case((Entry.owner_key.in_(priority), Entry.repo_id)))
        order.append(Entry.repo_key)
    return [*order, Entry.repo_id]


def as_repo(entry: Entry, *, live: GiteaRepo | None = None) -> GiteaRepo:
    """Pass indexed metadata through the existing DTO mapping, without admin permissions."""
    description = f"{entry.display_name}\n{entry.blurb}" if entry.blurb else entry.display_name
    return GiteaRepo.model_validate({
        "id": entry.repo_id,
        "name": entry.repo_name,
        "full_name": f"{entry.owner_login}/{entry.repo_name}",
        "owner": GiteaUser(id=0, login=entry.owner_login, full_name=entry.owner_display_name),
        "description": description,
        "website": entry.category or "",
        "topics": entry.topics,
        "private": entry.private,
        "internal": entry.internal,
        "archived": entry.archived,
        "stars_count": live.stars_count if live else entry.stars_count,
        "created_at": entry.created_at,
        "updated_at": entry.updated_at,
        "permissions": live.permissions if live else None,
    })


async def hydrate_live_repos(session: AsyncSession, repos: list[GiteaRepo]) -> list[GiteaRepo]:
    """An independently authorized live result determines membership and order."""
    indexed = {}
    for start in range(0, len(repos), 500):
        ids = [repo.id for repo in repos[start : start + 500]]
        indexed.update((entry.repo_id, entry) for entry in (await session.exec(
            select(Entry).where(Entry.repo_id.in_(ids))
        )).all())
    return [as_repo(entry, live=repo)
            if (entry := indexed.get(repo.id)) is not None and entry.skill_id ==
            f"{repo.owner_login}/{service.public_skill_name(repo.name)}"
            else repo for repo in repos]


async def catalog_starred_skills(session: AsyncSession, client: GiteaClient, *, token: str) -> list[GiteaRepo]:
    """Use live caller permissions, with one starred search for missing permission metadata."""
    live = []
    page = 1
    while True:
        chunk, more = await client.list_catalog_starred(token=token, page=page)
        live.extend(repo for repo in chunk if service.is_skill_repo(repo.name))
        if not more:
            break
        page += 1
    unknown = {repo.id for repo in live if service.repo_readable(repo) is None}
    verified = {}
    if unknown:
        user = await client.get_authenticated_user(token=token)
        page = 1
        while matches := await client.search_starred_skills(token=token, user_id=user.id, page=page):
            verified.update((repo.id, repo) for repo in matches
                            if repo.id in unknown and service.repo_readable(repo) is True)
            if unknown <= verified.keys():
                break
            page += 1
    readable = [verified.get(repo.id, repo) for repo in live
                if service.repo_readable(repo) is True or repo.id in verified]
    return await hydrate_live_repos(session, readable)


@dataclass(frozen=True)
class CatalogAccess:
    presets: list[str]
    visible: sa.ColumnElement[bool]
    mine: sa.ColumnElement[bool]
    featured: sa.ColumnElement[bool]
    company_source: sa.ColumnElement[bool]
    team_source: sa.ColumnElement[bool]
    direct_source: sa.ColumnElement[bool]
    starred_ids: set[int] | None

    def query(
        self, *, org: str | None = None, tab: str | None = None, share_source: str | None = None,
        exclude_org: Sequence[str] = (), ranked: bool = True,
    ) -> CatalogQuery:
        conditions = [
            self.visible,
            Entry.owner_key != ARCHIVE_ORG,
            ~sa.exists(select(SkillArchive.repo_id).where(SkillArchive.repo_id == Entry.repo_id)),
        ]
        if org is not None:
            conditions.append(Entry.owner_key == org.lower())
        if tab == "mine":
            conditions.append(self.mine)
        elif tab == "featured":
            conditions.extend((~self.mine, self.featured))
        elif tab == "shared":
            conditions.extend((~self.mine, ~self.featured))
        if share_source:
            conditions.append({
                "company": self.company_source, "team": self.team_source, "direct": self.direct_source,
            }[share_source])
        if exclude_org:
            conditions.append(Entry.owner_login.not_in(exclude_org))
        return CatalogQuery(conditions, preset_order(self.presets, org=org, ranked=ranked))

    async def page(self, session: AsyncSession, query: CatalogQuery, *,
                   offset: int, limit: int, sort: str | None):
        order = query.ordering(sort)
        ids = select(Entry.repo_id, sa.func.count().over().label("total")).where(
            *query.conditions,
        ).order_by(*order).offset(offset).limit(limit).subquery()
        stmt = select(
            Entry, ids.c.total, self.mine, self.company_source, self.team_source, self.direct_source,
        ).join(ids, ids.c.repo_id == Entry.repo_id).order_by(*order)
        rows = (await session.exec(stmt)).all()
        total = rows[0][1] if rows else await query.count(session) if offset else 0
        repos = []
        owners = {}
        sources = {}
        for entry, _total, mine, company, team, direct in rows:
            repos.append(as_repo(entry))
            owners[entry.repo_id] = bool(mine)
            sources[entry.repo_id] = _source_names(company, team, direct)
        return repos, total, owners, sources

    async def annotations(self, session: AsyncSession, ids: Sequence[int]):
        owners = {}
        sources = {}
        for start in range(0, len(ids), 500):
            rows = (await session.exec(select(
                Entry.repo_id, self.mine, self.company_source, self.team_source, self.direct_source,
            ).where(Entry.repo_id.in_(ids[start : start + 500])))).all()
            for rid, mine, company, team, direct in rows:
                owners[rid] = bool(mine)
                sources[rid] = _source_names(company, team, direct)
        return owners, sources


def _source_names(company: bool, team: bool, direct: bool) -> list[str]:
    return [name for name, granted in (("company", company), ("team", team), ("direct", direct)) if granted]


def _team_rows(username: str):
    return select(Team.team_key).join(Membership, sa.and_(
        Membership.kind == "team", Membership.scope_key == Team.team_key, Membership.username == username,
    )).where(
        Team.org_key == Entry.owner_key,
        sa.or_(Team.includes_all.is_(True), sa.exists(select(TeamRepo.repo_id).where(
            TeamRepo.team_key == Team.team_key, TeamRepo.repo_id == Entry.repo_id,
        ).correlate(Entry, Team))),
    ).correlate(Entry)


async def catalog_access(
    session: AsyncSession, access: SkillsAccess, default_presets: Sequence[str], *,
    direct_ids: Collection[int] | None = None,
) -> CatalogAccess:
    """Evaluate the caller's visibility using current BH ledgers and the Gitea ACL projection.

    `direct_ids` is supplied only by views that independently recheck BH
    point-to-point shares. The categories endpoint retains its legacy base
    visibility without appending direct shares.
    """
    presets = list(default_presets)
    no = sa.false()
    if not access.is_authenticated or not access.gitea_username:
        featured = sa.and_(
            Entry.owner_key.in_(name.lower() for name in presets),
            sa.exists(select(Org.owner_key).where(Org.owner_key == Entry.owner_key)),
        )
        return CatalogAccess(presets, featured, no, featured, no, no, no, None)

    username = access.gitea_username.lower()
    user_id = access.user.id
    joined_orgs = select(Membership.scope_key).where(
        Membership.username == username, Membership.kind == "org",
    )
    if access.tenant.pool_id:
        pool = service.pool_org_slug(access.tenant.pool_id)
        projected = (await session.exec(select(Org.owner_key).where(
            Org.owner_key == pool.lower(), Org.visibility == "private", Org.owner_key.in_(joined_orgs),
        ))).first()
        if projected:
            presets = [pool]

    preset_owner = Entry.owner_key.in_(name.lower() for name in presets)
    featured = sa.and_(
        Entry.owner_login != access.gitea_username,
        Entry.owner_key.in_({name.lower() for name in (*presets, *service.all_preset_orgs())}),
    )
    personal = Entry.owner_login == access.gitea_username
    team_rows = _team_rows(username)
    team_grant = sa.exists(team_rows)
    collab_rows = select(RepoUser.repo_id).where(
        RepoUser.repo_id == Entry.repo_id, RepoUser.kind == "collaborator", RepoUser.username == username,
    ).correlate(Entry)
    collab = sa.exists(collab_rows)
    direct = Entry.repo_id.in_(direct_ids) if direct_ids else no
    if direct_ids is not None:
        share_row = sa.exists(select(SkillShare.id).where(
            SkillShare.recipient_user_id == user_id,
            SkillShare.skill_org == Entry.owner_login,
            SkillShare.skill_name == Entry.skill_name,
        ).correlate(Entry))
        collab = sa.and_(collab, sa.or_(~share_row, direct))

    org_member_public = sa.and_(
        Entry.private.is_(False), Entry.owner_key.in_(joined_orgs),
        sa.exists(select(Org.owner_key).where(Org.owner_key == Entry.owner_key, Org.visibility == "private")),
    )
    preset_public = sa.and_(
        preset_owner, Entry.private.is_(False),
        sa.exists(select(Org.owner_key).where(Org.owner_key == Entry.owner_key)),
        sa.or_(Entry.internal.is_(False), Entry.owner_key.in_(joined_orgs)),
    )
    visible = sa.or_(personal, preset_public, team_grant, collab, org_member_public, direct)

    company_repo = Entry.owner_key.startswith(service.COMPANY_ORG_PREFIX, autoescape=True)
    owner_rows = select(SkillOwner.repo_id).where(SkillOwner.repo_id == Entry.repo_id).correlate(Entry)
    registered_mine = sa.exists(owner_rows.where(SkillOwner.owner_user_id == user_id))
    legacy_admin = sa.or_(sa.exists(collab_rows.where(RepoUser.admin.is_(True))),
                          sa.exists(team_rows.where(Team.admin.is_(True))))
    mine = sa.or_(personal, sa.and_(
        company_repo, sa.or_(registered_mine, sa.and_(~sa.exists(owner_rows), legacy_admin)),
    ))

    company_source = no
    if access.tenant.org_id:
        org_id = access.tenant.org_id.lower()
        company_source = sa.and_(Entry.owner_key == service.company_org_slug(org_id), sa.exists(
            select(SkillScope.id).where(
                SkillScope.repo_id == Entry.repo_id, SkillScope.scope_type == "org", SkillScope.scope_id == org_id,
                sa.exists(team_rows.where(Team.name.in_(("all", "all-rw")))),
            ).correlate(Entry)
        ))
    team_name = sa.literal("t-") + sa.func.substr(sa.func.replace(SkillScope.scope_id, "-", ""), 1, 12)
    team_source = sa.exists(select(SkillScope.id).where(
        SkillScope.repo_id == Entry.repo_id, SkillScope.scope_type == "team",
        sa.exists(team_rows.where(Team.name.in_((team_name, team_name + "-rw"))).correlate(Entry, SkillScope)),
    ).correlate(Entry))
    starred_ids = set((await session.exec(select(RepoUser.repo_id).where(
        RepoUser.kind == "star", RepoUser.username == username,
    ))).all())
    return CatalogAccess(presets, visible, mine, featured, company_source, team_source, direct, starred_ids)
