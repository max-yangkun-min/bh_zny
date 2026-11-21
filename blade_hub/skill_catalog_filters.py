"""Common shop filters for the catalog and its Gitea fallback."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from sqlmodel import select

from . import company_presets
from .gitea import service
from .gitea.access import SkillsAccess
from .gitea.models import GiteaRepo
from .models import SkillCatalogFacets
from .skill_acl_models import CompanyPreset

InstallStatus = Literal["installed", "uninstalled"]


@dataclass(frozen=True)
class Installation:
    starred_ids: set[int] | frozenset[int] | None
    pool_org: str | None = None
    selected_ids: frozenset[int] = frozenset()

    def matches(self, repo: GiteaRepo, topics: list[str], status: InstallStatus) -> bool:
        topic_set = {topic.lower() for topic in topics}
        locked = service.TOPIC_LOCKED in topic_set
        if self.pool_org == repo.owner_login.lower() and repo.id not in self.selected_ids:
            locked = False
        installed = locked or (
            repo.id in self.starred_ids if self.starred_ids is not None else service.TOPIC_PRESET in topic_set
        )
        return installed == (status == "installed")


async def installation_for(access: SkillsAccess, session, starred_ids) -> Installation:
    if not access.tenant.org_id or not access.tenant.pool_id:
        return Installation(starred_ids)
    company = service.company_org_slug(access.tenant.org_id).lower()
    if not await company_presets.policy(session, company):
        return Installation(starred_ids)
    selected = (await session.exec(select(CompanyPreset.repo_id).where(CompanyPreset.company_org == company))).all()
    return Installation(starred_ids, service.pool_org_slug(access.tenant.pool_id).lower(), frozenset(selected))


def make_facets(categories: Iterable[str | None]) -> SkillCatalogFacets:
    values = set(categories)
    return SkillCatalogFacets(
        categories=sorted(value for value in values if value),
        has_uncategorized=None in values,
    )


def matches_category(repo: GiteaRepo, category: str | None) -> bool:
    return category is None or (service.repo_category(repo) or "") == category
