"""Per-user views and install actions.

Routes under ``/api/me/*`` all require authentication (`require_authenticated_user_id`).
Designed so blade-agent (or any OIDC client) can query the caller's installed
skills/resources with a bearer Casdoor token passed through unchanged.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from ..auth.db import get_user_db
from ..auth.deps import require_authenticated_user_id
from ..database import get_session
from ..models import SkillListResponse, SkillSummary
from ..registry import registry
from ..resource_models import Resource, ResourceInstallation
from ..resource_service import resource_to_response

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/me", tags=["me"])


# ---------------------------------------------------------------------------
# Skills
# ---------------------------------------------------------------------------


@router.get("/skills", response_model=SkillListResponse)
async def list_my_skills(user_id: str = Depends(require_authenticated_user_id)):
    user_db = get_user_db()
    # Safety net: ensure this user has a private skill space registered, in
    # case the login callback path missed it (e.g. existing users mid-session).
    try:
        registry.ensure_user_space(user_id)
    except Exception:
        logger.exception("Failed to ensure user space for %s", user_id)

    # One-time preset bootstrap: auto-install ownerless skills that opted in
    # via `preinstalled: true` in their metadata.json. Other preset skills
    # remain uninstalled — users must click 安装 explicitly. Subsequent
    # uninstalls persist because we only bootstrap once.
    if not user_db.has_bootstrapped_presets(user_id):
        presets: list[tuple[str, str]] = []
        for skill in registry.all_skills():
            if not skill.preinstalled:
                continue
            org, _, name = skill.id.partition("/")
            if user_db.get_skill_owner(org, name) is None:
                presets.append((org, name))
        user_db.bulk_install_preset_skills(user_id, presets)
        user_db.mark_presets_bootstrapped(user_id)
        logger.info(
            "Bootstrapped %d preinstalled skills for user %s", len(presets), user_id,
        )

    installed_keys = set(user_db.list_installed_skills(user_id))
    owned_keys = set(user_db.list_owned_skills(user_id))

    # Reconcile locked skills on every hit — bootstrap is one-shot, so without
    # this any locked skill added to skill_flags.json AFTER a user's first
    # /me/skills call would never appear in their install list, and the UI
    # would block them from ever creating it (the locked button is disabled).
    # Idempotent: install_skill skips rows that already exist.
    locked_missing: list[tuple[str, str]] = []
    for skill in registry.all_skills():
        if not skill.uninstall_disabled:
            continue
        org, _, name = skill.id.partition("/")
        if registry.is_user_org(org):  # never auto-add for private spaces
            continue
        if (org, name) in installed_keys:
            continue
        if user_db.get_skill_owner(org, name) is not None:
            continue  # owned by someone — not a system-locked preset
        locked_missing.append((org, name))
    if locked_missing:
        user_db.bulk_install_preset_skills(user_id, locked_missing)
        installed_keys.update(locked_missing)
        logger.info(
            "Reconciled %d locked skills for user %s: %s",
            len(locked_missing), user_id, locked_missing,
        )

    summaries: list[SkillSummary] = []
    for skill in registry.all_skills():
        org, _, name = skill.id.partition("/")
        key = (org, name)
        if key not in installed_keys:
            continue
        # Defense in depth: never surface another user's private skill even if
        # a stale install row exists (from before the install-guard was added).
        if registry.is_user_org(org) and org != user_id:
            continue
        owner_user_id = user_db.get_skill_owner(org, name)
        summaries.append(
            SkillSummary(
                id=skill.id,
                name=skill.name,
                description=skill.description,
                created_at=skill.created_at,
                is_owner=(key in owned_keys),
                is_installed=True,
                owner_user_id=owner_user_id,
                is_preset=(owner_user_id is None),
                preinstalled=skill.preinstalled,
                uninstall_disabled=skill.uninstall_disabled,
                has_tools=skill.has_tools,
            )
        )
    return SkillListResponse(
        skills=summaries,
        total=len(summaries),
        offset=0,
        limit=len(summaries),
    )


@router.post("/skills/{org}/{skill_name}/install", status_code=204)
async def install_skill(
    org: str,
    skill_name: str,
    user_id: str = Depends(require_authenticated_user_id),
):
    skill_id = f"{org}/{skill_name}"
    if registry.get(skill_id) is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")
    # Private-space visibility: don't accept installs for another user's
    # private skill. Without this guard, /api/me/skills would later surface
    # that entry back to the caller and leak the target's skill metadata.
    if registry.is_user_org(org) and org != user_id:
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")
    get_user_db().install_skill(user_id, org, skill_name)
    logger.info("Skill installed: user=%s skill=%s", user_id, skill_id)


@router.delete("/skills/{org}/{skill_name}/install", status_code=204)
async def uninstall_skill(
    org: str,
    skill_name: str,
    user_id: str = Depends(require_authenticated_user_id),
):
    # Server-side enforcement of `uninstall_disabled`: the React button is
    # disabled but a determined caller can still send the DELETE directly.
    # Bootstrap is one-shot, so a successful uninstall would otherwise erase
    # the locked skill from the user's view permanently.
    skill_id = f"{org}/{skill_name}"
    _, locked = registry.get_skill_flags(skill_id)
    if locked:
        logger.warning(
            "Uninstall rejected for locked skill: user=%s skill=%s", user_id, skill_id,
        )
        raise HTTPException(
            status_code=403,
            detail="该 Skill 为系统精选锁定项，禁止卸载",
        )
    get_user_db().uninstall_skill(user_id, org, skill_name)
    logger.info("Skill uninstalled: user=%s skill=%s/%s", user_id, org, skill_name)


# ---------------------------------------------------------------------------
# Resources (scenarios etc.)
# ---------------------------------------------------------------------------


@router.get("/resources")
async def list_my_resources(
    type: str | None = None,
    subtype: str | None = None,
    user_id: str = Depends(require_authenticated_user_id),
    session=Depends(get_session),
):
    installed_ids = (
        await session.exec(
            select(ResourceInstallation.resource_id).where(
                ResourceInstallation.user_id == user_id
            )
        )
    ).all()
    if not installed_ids:
        return {"items": [], "total": 0}

    stmt = select(Resource).where(Resource.id.in_(installed_ids))
    if type:
        stmt = stmt.where(Resource.type == type)
    if subtype:
        stmt = stmt.where(Resource.subtype == subtype)
    stmt = stmt.order_by(Resource.id)
    resources = (await session.exec(stmt)).all()

    items = []
    for r in resources:
        resp = resource_to_response(r)
        resp["is_owner"] = r.owner_user_id == user_id
        resp["is_installed"] = True
        items.append(resp)
    return {"items": items, "total": len(items)}


@router.post("/resources/{resource_id}/install", status_code=204)
async def install_resource(
    resource_id: int,
    user_id: str = Depends(require_authenticated_user_id),
    session=Depends(get_session),
):
    resource = await session.get(Resource, resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail=f"Resource not found: {resource_id}")

    session.add(ResourceInstallation(user_id=user_id, resource_id=resource_id))
    try:
        await session.commit()
    except IntegrityError:
        # Concurrent install or already-present row; idempotent no-op.
        await session.rollback()
    logger.info("Resource installed: user=%s resource=%s", user_id, resource_id)


@router.delete("/resources/{resource_id}/install", status_code=204)
async def uninstall_resource(
    resource_id: int,
    user_id: str = Depends(require_authenticated_user_id),
    session=Depends(get_session),
):
    existing = await session.get(ResourceInstallation, (user_id, resource_id))
    if existing is not None:
        await session.delete(existing)
        await session.commit()
    logger.info("Resource uninstalled: user=%s resource=%s", user_id, resource_id)
