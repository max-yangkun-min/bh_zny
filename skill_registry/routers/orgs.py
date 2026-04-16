"""Dynamic org management: create / delete orgs at runtime.

New orgs are created under the parent directory of the first
`SKILL_REGISTRY_SKILL_PATHS` entry, matching the canonical
`<root>/<org>/skills/` layout used at startup.
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth.db import get_user_db
from ..auth.deps import require_authenticated_user_id
from ..config import settings
from ..registry import registry

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/orgs", tags=["orgs"])

_ORG_NAME_RE = re.compile(r"^[\w][\w._-]*$")


class CreateOrgRequest(BaseModel):
    name: str


class OrgResponse(BaseModel):
    name: str


def _validate_org_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="org name is required")
    if not _ORG_NAME_RE.match(name):
        raise HTTPException(
            status_code=400,
            detail="org name must start with [A-Za-z0-9_] and contain only [A-Za-z0-9_.-]",
        )
    if name in {".", ".."}:
        raise HTTPException(status_code=400, detail="invalid org name")
    return name


def _resolve_new_org_root(org_name: str) -> Path:
    """New org lives at `<first_skill_path_root>/<org_name>` by convention."""
    skill_paths = settings.resolved_skill_paths()
    if not skill_paths:
        raise HTTPException(
            status_code=500,
            detail="No SKILL_REGISTRY_SKILL_PATHS configured; cannot create org",
        )
    # first path is like /data/bladeai/skills -> parent is /data/bladeai, grandparent is /data
    first = skill_paths[0]
    root = first.parent.parent
    return root / org_name


@router.post("", response_model=OrgResponse, status_code=201)
async def create_org(
    body: CreateOrgRequest,
    user_id: str = Depends(require_authenticated_user_id),
):
    name = _validate_org_name(body.name)
    if name in registry.org_map:
        raise HTTPException(status_code=409, detail=f"org already exists: {name}")
    # Prevent squatting on any user's private-space namespace. User ids are
    # opaque hex strings, syntactically indistinguishable from legitimate org
    # names, so we have to check the user table.
    if get_user_db().get_by_id(name) is not None:
        raise HTTPException(
            status_code=409,
            detail=f"org name {name!r} collides with a user's private space",
        )
    org_root = _resolve_new_org_root(name)
    if org_root.exists() and any(org_root.iterdir()):
        # Directory exists from a previous run; block to avoid colliding with
        # unrelated data on disk.
        raise HTTPException(
            status_code=409,
            detail=f"directory already exists and is non-empty: {org_root}",
        )
    try:
        registry.add_org(name, org_root)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # Persist so the org survives a server restart.
    try:
        get_user_db().record_dynamic_org(name, str(org_root))
    except Exception:
        logger.exception("Failed to persist dynamic org %r (in-memory only)", name)
    logger.info("User %s created org %r at %s", user_id, name, org_root)
    return OrgResponse(name=name)


@router.delete("/{name}", status_code=204)
async def delete_org(
    name: str,
    user_id: str = Depends(require_authenticated_user_id),
):
    name = _validate_org_name(name)
    skills_dir = registry.org_map.get(name)
    if skills_dir is None:
        raise HTTPException(status_code=404, detail=f"org not found: {name}")

    # Only orgs created via this API (i.e. tracked in `dynamic_orgs`) may be
    # deleted here. Statically configured orgs from `SKILL_REGISTRY_SKILL_PATHS`
    # (and private user spaces) are off-limits — no matter who owns the skills
    # inside, wiping their filesystem root is a system-admin concern.
    user_db = get_user_db()
    if registry.is_user_org(name):
        raise HTTPException(
            status_code=403,
            detail="私人空间不能通过此接口删除",
        )
    persisted = {row[0] for row in user_db.list_dynamic_orgs()}
    if name not in persisted:
        raise HTTPException(
            status_code=403,
            detail=f"org {name!r} 是系统静态配置的组织，不能通过此接口删除",
        )

    # Must own every skill under the org (or it must be empty). Preset skills
    # (no ownership row) count as "not owned by caller".
    skills_in_org = [s for s in registry.all_skills() if s.id.startswith(f"{name}/")]
    blocking: list[str] = []
    for info in skills_in_org:
        _, _, skill_name = info.id.partition("/")
        owner = user_db.get_skill_owner(name, skill_name)
        if owner != user_id:
            blocking.append(info.id)
    if blocking:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "You do not own all skills in this org; delete them first.",
                "blocking_skills": blocking,
            },
        )

    # Clean up: filesystem, DB rows, in-memory registry.
    for info in skills_in_org:
        _, _, skill_name = info.id.partition("/")
        user_db.delete_skill_entry(name, skill_name)

    org_root = skills_dir.parent  # `<root>/<org>`
    try:
        registry.remove_org(name)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"org not found: {name}")

    # Remove the whole org directory (including the `skills/` child).
    if org_root.exists():
        shutil.rmtree(org_root, ignore_errors=True)

    # Forget the persisted entry so it doesn't resurrect on restart.
    try:
        user_db.forget_dynamic_org(name)
    except Exception:
        logger.exception("Failed to forget dynamic org %r from DB", name)

    logger.info("User %s deleted org %r", user_id, name)
