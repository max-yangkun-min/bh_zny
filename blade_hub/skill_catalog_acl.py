"""Background projection of Gitea permissions that are absent from the BH ledger."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .auth.db import get_user_db
from .gitea import service
from .gitea.client import GiteaClient
from .gitea.models import GiteaOrg, GiteaRepo
from .skill_acl_models import SkillOwner
from .skill_catalog_models import (
    SkillCatalogEntry as Entry,
    SkillCatalogMembership as Membership,
    SkillCatalogOrg as Org,
    SkillCatalogRepoUser as RepoUser,
    SkillCatalogTeam as Team,
    SkillCatalogTeamRepo as TeamRepo,
)


async def stars(client: GiteaClient, repo: GiteaRepo, token: str) -> list[RepoUser]:
    if not repo.stars_count:
        return []
    users = set()
    page = 1
    while batch := await client.list_stargazers(repo.owner_login, repo.name, token=token, page=page):
        users.update(user.login.lower() for user in batch)
        page += 1
    return [RepoUser(repo_id=repo.id, kind="star", username=login) for login in sorted(users)]


async def collaborators(client: GiteaClient, repo: GiteaRepo, token: str, *, infer_owner: bool) -> list[RepoUser]:
    users = await client.list_collaborators(repo.owner_login, repo.name, token=token)
    out = []
    for user in users:
        admin = infer_owner and await client.collaborator_permission(
            repo.owner_login, repo.name, user.login, token=token,
        ) == "admin" and not user.is_admin
        out.append(RepoUser(repo_id=repo.id, kind="collaborator", username=user.login.lower(), admin=admin))
    return out


@dataclass
class AccessSnapshot:
    orgs: list[Org] = field(default_factory=list)
    teams: list[Team] = field(default_factory=list)
    memberships: list[Membership] = field(default_factory=list)
    team_repos: list[TeamRepo] = field(default_factory=list)
    repo_users: list[RepoUser] = field(default_factory=list)
    owners: dict[int, str] = field(default_factory=dict)

    async def publish(self, session, entries: dict[int, Entry]) -> int:
        for model, rows in (
            (Org, self.orgs), (Team, self.teams), (Membership, self.memberships),
            (TeamRepo, self.team_repos), (RepoUser, self.repo_users),
        ):
            await session.exec(sa.delete(model))
            session.add_all(rows)

        # The administrator collaborator is the historical company-owner
        # signal. Never guess when there are multiple or no matching users.
        inserted = 0
        insert = sqlite_insert if session.bind.dialect.name == "sqlite" else pg_insert
        for repo_id, username in self.owners.items():
            entry = entries[repo_id]
            user_id = get_user_db().find_gitea_username_owner(username)
            if user_id:
                result = await session.exec(insert(SkillOwner).values(
                    repo_id=repo_id, skill_org=entry.owner_key, skill_name=entry.skill_name.lower(),
                    owner_user_id=user_id, origin="org", created_at=entry.synced_at,
                ).on_conflict_do_nothing(index_elements=["skill_org", "skill_name"]))
                inserted += result.rowcount
        return inserted


async def collect_org(snapshot: AccessSnapshot, client: GiteaClient, org: GiteaOrg,
                      repo_ids: set[int], token: str) -> None:
    key = org.username.lower()
    snapshot.orgs.append(Org(owner_key=key, visibility=org.visibility))
    members = await client.catalog_org_members(key, token=token)
    snapshot.memberships.extend(
        Membership(username=user.login.lower(), kind="org", scope_key=key) for user in members
    )
    for data in await client.catalog_org_teams(key, token=token):
        team = Team(
            team_key=str(data["id"]), org_key=key, name=data["name"].lower(),
            includes_all=data["includes_all_repositories"],
            admin=data["permission"] in ("admin", "owner"),
        )
        snapshot.teams.append(team)
        members = await client.catalog_team_members(team.team_key, token=token)
        snapshot.memberships.extend(
            Membership(username=user.login.lower(), kind="team", scope_key=team.team_key) for user in members
        )
        if not team.includes_all:
            ids = await client.catalog_team_repo_ids(team.team_key, token=token)
            snapshot.team_repos.extend(
                TeamRepo(repo_id=repo_id, team_key=team.team_key) for repo_id in ids if repo_id in repo_ids
            )


async def collect(
    client: GiteaClient, repos: dict[int, GiteaRepo], registered: set[int], token: str,
) -> AccessSnapshot:
    snapshot = AccessSnapshot()
    page = 1
    repo_ids = set(repos)
    while orgs := await client.list_all_orgs_page(token=token, page=page):
        for org in orgs:
            await collect_org(snapshot, client, org, repo_ids, token)
        page += 1

    async def read_repo(repo: GiteaRepo):
        infer = service.is_company_org(repo.owner_login) and repo.id not in registered
        people = await collaborators(client, repo, token, infer_owner=infer)
        return [*people, *await stars(client, repo, token)], infer

    all_repos = list(repos.values())
    for start in range(0, len(all_repos), 8):
        batch = all_repos[start : start + 8]
        results = await asyncio.gather(*(read_repo(repo) for repo in batch), return_exceptions=True)
        for repo, result in zip(batch, results, strict=True):
            if isinstance(result, BaseException):
                raise result
            people, infer = result
            snapshot.repo_users.extend(people)
            admins = [user.username for user in people if user.kind == "collaborator" and user.admin]
            if infer and len(admins) == 1:
                snapshot.owners[repo.id] = admins[0]
    return snapshot
