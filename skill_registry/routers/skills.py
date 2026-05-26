import io
import logging
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..auth.db import get_user_db
from ..auth.deps import optional_user_id, require_authenticated_user_id, require_write_access
from ..metadata import (
    load_metadata,
    save_metadata,
)
from ..models import (
    FileContentResponse,
    FileEntry,
    FileListResponse,
    SearchResponse,
    SetReleaseRequest,
    SkillDetail,
    SkillListResponse,
    SkillSummary,
    UploadResponse,
    VersionInfo,
    VersionListResponse,
)
from ..config import settings
from ..parser import parse_skill_md
from ..registry import registry
from ..search.engine import search_engine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skills", tags=["skills"])

IGNORE_DIRS = {"__pycache__", ".git", "node_modules", ".venv", ".tox"}
UPLOAD_FILTER = {"metadata.json", ".git"}
# #47: Sensitive files to exclude from download
DOWNLOAD_EXCLUDE_NAMES = {".env", ".env.local", "credentials.json", ".secrets", ".htpasswd"}
DOWNLOAD_EXCLUDE_DIRS = {"__pycache__", ".git", "node_modules", ".venv", ".tox"}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp",
    ".zip", ".gz", ".tar", ".bz2", ".7z", ".rar",
    ".exe", ".dll", ".so", ".dylib",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx",
    ".pyc", ".pyo", ".class", ".o", ".obj",
    ".woff", ".woff2", ".ttf", ".eot",
}

EXTENSION_LANGUAGE_MAP = {
    ".py": "python", ".js": "javascript", ".ts": "typescript",
    ".tsx": "tsx", ".jsx": "jsx", ".json": "json", ".yaml": "yaml",
    ".yml": "yaml", ".md": "markdown", ".html": "html", ".css": "css",
    ".sh": "bash", ".bash": "bash", ".zsh": "bash",
    ".toml": "toml", ".ini": "ini", ".cfg": "ini",
    ".xml": "xml", ".sql": "sql", ".rs": "rust", ".go": "go",
    ".java": "java", ".rb": "ruby", ".php": "php", ".c": "c",
    ".cpp": "cpp", ".h": "c", ".hpp": "cpp", ".txt": "text",
}

# #28/#29: Validate path components — reject traversal and dangerous chars
_SAFE_NAME_RE = re.compile(r"^[\w][\w._-]*$", re.UNICODE)


def _validate_path_component(value: str, param_name: str) -> str:
    """Validate that a URL path parameter is safe (no traversal, no special chars)."""
    if not value or ".." in value or "/" in value or "\\" in value:
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}: {value!r}")
    if not _SAFE_NAME_RE.match(value):
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}: {value!r}")
    return value


# Write operations require authenticated access unless OIDC is disabled.
async def _require_write_access(request: Request) -> None:
    await require_write_access(request)


def _get_skill_dir(org: str, skill_name: str) -> Path:
    """Resolve the skill root directory from org and skill_name."""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skills_path = registry.org_map.get(org)
    if not skills_path:
        raise HTTPException(status_code=404, detail=f"Organization not found: {org}")
    return skills_path / skill_name


def _assert_org_visible(org: str, skill_id: str, user_id: str | None) -> None:
    """Raise 404 if `org` is another user's private space.

    Reused by every read/list/download route under /api/skills/{org}/{name}/*
    so that enumeration, version listing, file reads, and zip downloads all
    respect the same private-visibility rule as `get_skill`.
    """
    if registry.is_user_org(org) and org != user_id:
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")


def _org_display_name(org: str, user_id: str | None) -> str:
    return "我的" if user_id is not None and org == user_id else org


def _org_is_mine(org: str, user_id: str | None) -> bool:
    return user_id is not None and org == user_id


def _fork_lineage_exclude_set(skill_id: str, meta) -> set[str]:
    """Build the set of skill ids related to `skill_id` through fork lineage.

    Includes:
    - `skill_id` itself (always excluded from its own similarity check)
    - The forked-from source (if this skill is a fork)
    - Sibling forks (other skills sharing the same `forked_from`)
    - Descendant forks (skills whose `forked_from == skill_id`)

    Non-fork skills simply get `{skill_id}` back.
    """
    excludes: set[str] = {skill_id}
    source = getattr(meta, "forked_from", None)
    if source:
        excludes.add(source)

    # Walk all other skills' metadata to find siblings and descendants.
    for other in registry.all_skills():
        if other.id == skill_id:
            continue
        org_part, _, name_part = other.id.partition("/")
        other_dir = registry.skill_dir_for_id(other.id)
        if other_dir is None:
            continue
        try:
            other_meta = load_metadata(other_dir)
        except Exception:
            continue
        other_source = other_meta.forked_from
        if other_source == skill_id:
            # Descendant fork of this skill
            excludes.add(other.id)
        if source and other_source == source:
            # Sibling fork (shares the same source)
            excludes.add(other.id)
    return excludes


def _visible_skills(user_id: str | None) -> list:
    """Filter `registry.all_skills()` by caller visibility.

    - Logged-in: keep public-org skills + the caller's own user-org skills.
      Other users' private spaces are hidden.
    - Anonymous: only public-org skills.

    Dedup is applied only between the caller's own copy and a public-org
    skill sharing the same (name, description) — so a forked-then-edited
    copy hides its source. Two distinct PUBLIC skills that happen to share
    name + description are both kept; logged-in users must see everything
    that anonymous users can see.
    """
    all_skills = registry.all_skills()
    user_orgs = registry.user_orgs
    visible = []
    for s in all_skills:
        org_part, _, _ = s.id.partition("/")
        if org_part in user_orgs:
            # Only the caller's own private space is visible
            if user_id is not None and org_part == user_id:
                visible.append(s)
        else:
            visible.append(s)

    if user_id is None:
        return visible

    # Collect (name, description) keys that the caller has a personal copy for.
    # A public entry is hidden IFF it collides with one of those keys AND the
    # public copy isn't authored by the caller themselves — the intent is to
    # hide a fork's source from its forker, not to hide a user's own legitimate
    # public publish that happens to share metadata with their private copy.
    mine_keys: set[tuple[str, str]] = set()
    for s in visible:
        if s.id.partition("/")[0] == user_id:
            mine_keys.add((s.name, s.description))

    user_db = get_user_db()
    deduped = []
    for s in visible:
        org_part, _, name_part = s.id.partition("/")
        key = (s.name, s.description)
        if org_part != user_id and key in mine_keys:
            public_owner = user_db.get_skill_owner(org_part, name_part)
            if public_owner != user_id:
                continue
        deduped.append(s)
    return deduped


@router.get("/orgs")
async def list_orgs(user_id: str | None = Depends(optional_user_id)):
    """List visible orgs.

    Logged-in users see public orgs + their own user_id (rendered as
    "我的" via `org_options[].display_name`). Anonymous users see only
    public orgs. System org names are the directory names directly —
    already Chinese — so the display_name returned for them is the same
    string.
    """
    user_orgs = registry.user_orgs
    all_orgs = registry.org_map.keys()
    # Preserve `org_map` insertion order: env-mounted orgs come first in
    # SKILL_PATHS order, then dynamic orgs (created at runtime), then user
    # spaces. The frontend renders chips in this same order so admins can
    # control the visual ordering via the env var.
    result = [
        o for o in all_orgs
        if o not in user_orgs or (user_id is not None and o == user_id)
    ]
    return {
        "orgs": result,
        "org_options": [
            {
                "id": org,
                "display_name": _org_display_name(org, user_id),
                "kind": "personal" if org in user_orgs else "org",
                "is_mine": _org_is_mine(org, user_id),
            }
            for org in result
        ],
    }


# #54: Pagination support
@router.get("", response_model=SkillListResponse)
async def list_skills(
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    org: str | None = Query(None),
    user_id: str | None = Depends(optional_user_id),
):
    # The response depends on the caller (visibility filter + is_owner /
    # is_installed annotations), so forbid any intermediary caching and keep
    # clients from serving one user's list to another after account switch.
    if user_id is not None:
        response.headers["Cache-Control"] = "private, no-store"
    skills = _visible_skills(user_id)
    if org:
        skills = [s for s in skills if s.id.startswith(org + "/")]
    total = len(skills)
    page = skills[offset:offset + limit]

    owned: set[tuple[str, str]] = set()
    installed: set[tuple[str, str]] = set()
    user_db = get_user_db()
    if user_id is not None:
        owned = set(user_db.list_owned_skills(user_id))
        installed = set(user_db.list_installed_skills(user_id))

    summaries: list[SkillSummary] = []
    for s in page:
        org_part, _, name_part = s.id.partition("/")
        key = (org_part, name_part)
        owner_user_id = user_db.get_skill_owner(org_part, name_part)
        summaries.append(
            SkillSummary(
                id=s.id,
                name=s.name,
                description=s.description,
                org_display_name=_org_display_name(org_part, user_id),
                org_is_mine=_org_is_mine(org_part, user_id),
                created_at=s.created_at,
                is_owner=(key in owned) if user_id is not None else None,
                is_installed=(key in installed) if user_id is not None else None,
                owner_user_id=owner_user_id,
                is_preset=(owner_user_id is None),
                preinstalled=s.preinstalled,
                uninstall_disabled=s.uninstall_disabled,
                has_tools=s.has_tools,
            )
        )
    return SkillListResponse(skills=summaries, total=total, offset=offset, limit=limit)


@router.get("/search", response_model=SearchResponse)
async def search_skills(
    q: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=100),
    candidates: list[str] | None = Query(None),
    type: str | None = Query(None),
    installed_only: bool = Query(False),
    user_id: str | None = Depends(optional_user_id),
):
    candidate_set = set(candidates) if candidates else None
    if installed_only and user_id:
        installed = get_user_db().list_installed_skills(user_id)
        installed_ids = {f"{org}/{name}" for org, name in installed}
        candidate_set = candidate_set & installed_ids if candidate_set else installed_ids

    # Over-fetch so we can post-filter by visibility (dedup + user-org hiding)
    # without leaving the caller with fewer than `limit` skill results. Tools
    # and other non-skill docs are not subject to this filter.
    raw_results = search_engine.search(
        q, top_k=max(limit * 3, 30), candidates=candidate_set, doc_type=type
    )
    visible_skill_ids = {s.id for s in _visible_skills(user_id)}
    filtered = [
        r for r in raw_results
        if r.type != "skill" or r.id in visible_skill_ids
    ][:limit]
    logger.debug(
        "Search: q=%r limit=%d type=%r installed_only=%s user=%s results=%d",
        q, limit, type, installed_only, user_id, len(filtered),
    )
    return SearchResponse(results=filtered, total=len(filtered))


@router.get("/{org}/{skill_name}", response_model=SkillDetail)
async def get_skill(
    org: str,
    skill_name: str,
    user_id: str | None = Depends(optional_user_id),
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
    skill = registry.get(skill_id)
    if not skill:
        logger.debug("Skill not found: %s", skill_id)
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    # Private-space visibility: only the owning user can see their own skills.
    _assert_org_visible(org, skill_id, user_id)

    skill_dir = _get_skill_dir(org, skill_name)
    meta = load_metadata(skill_dir)

    user_db = get_user_db()
    owner_user_id = user_db.get_skill_owner(org, skill_name)
    is_owner: bool | None = None
    is_installed: bool | None = None
    if user_id is not None:
        is_owner = (owner_user_id == user_id)
        is_installed = user_db.is_skill_installed(user_id, org, skill_name)

    return SkillDetail(
        id=skill.id,
        name=skill.name,
        description=skill.description,
        content=skill.content,
        org_display_name=_org_display_name(org, user_id),
        org_is_mine=_org_is_mine(org, user_id),
        version=skill.version,
        release=meta.release,
        latest=meta.latest,
        owner_user_id=owner_user_id,
        is_preset=(owner_user_id is None),
        is_owner=is_owner,
        is_installed=is_installed,
        preinstalled=skill.preinstalled,
        uninstall_disabled=skill.uninstall_disabled,
    )


@router.get("/{org}/{skill_name}/versions", response_model=VersionListResponse)
async def list_versions(
    org: str,
    skill_name: str,
    user_id: str | None = Depends(optional_user_id),
):
    _assert_org_visible(org, f"{org}/{skill_name}", user_id)
    skill_dir = _get_skill_dir(org, skill_name)
    if not skill_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    meta = load_metadata(skill_dir)
    return VersionListResponse(
        versions=meta.versions,
        latest=meta.latest,
        release=meta.release,
    )


@router.get("/{org}/{skill_name}/versions/{version}", response_model=SkillDetail)
async def get_skill_version(
    org: str,
    skill_name: str,
    version: str,
    user_id: str | None = Depends(optional_user_id),
):
    _validate_path_component(version, "version")
    _assert_org_visible(org, f"{org}/{skill_name}", user_id)
    skill_dir = _get_skill_dir(org, skill_name)
    version_dir = skill_dir / "versions" / version
    if not version_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Version not found: {version}")

    info = parse_skill_md(skill_dir, org, version=version)
    if not info:
        raise HTTPException(status_code=404, detail=f"SKILL.md not found in version {version}")

    meta = load_metadata(skill_dir)
    flags = registry.get_skill_flags(f"{org}/{skill_name}")
    return SkillDetail(
        id=info.id,
        name=info.name,
        description=info.description,
        content=info.content,
        org_display_name=_org_display_name(org, user_id),
        org_is_mine=_org_is_mine(org, user_id),
        version=version,
        release=meta.release,
        latest=meta.latest,
        preinstalled=flags[0],
        uninstall_disabled=flags[1],
    )


@router.post("/{org}/{skill_name}/versions/{version}", response_model=UploadResponse)
async def upload_version(
    org: str, skill_name: str, version: str, file: UploadFile,
    changelog: str = Form(""), overwrite: bool = Query(False),
    user_id: str | None = Depends(require_write_access),
):
    _validate_path_component(version, "version")
    skill_dir = _get_skill_dir(org, skill_name)
    skill_id = f"{org}/{skill_name}"

    # Private-space visibility: never let a caller write into another user's
    # private org, even for a brand-new skill_name. This prevents planting
    # skills in someone else's namespace (which would then lock them out via
    # the owner-only rule on subsequent uploads).
    if registry.is_user_org(org) and org != user_id:
        logger.warning(
            "Upload rejected: %s is in another user's private space (caller=%s)",
            skill_id, user_id,
        )
        raise HTTPException(status_code=404, detail=f"Organization not found: {org}")

    user_db = get_user_db()
    existing_owner = user_db.get_skill_owner(org, skill_name)
    if existing_owner is not None and existing_owner != user_id:
        logger.warning(
            "Upload rejected: %s owned by %s, requested by %s", skill_id, existing_owner, user_id
        )
        raise HTTPException(status_code=403, detail="Skill belongs to another user")

    # A skill directory that already exists WITHOUT an ownership row is a
    # system-preset skill — nobody may claim it via upload. Only genuine first
    # uploads (skill_dir does not exist yet) may auto-claim ownership.
    #
    # Exception: no-auth downgrade mode (`user_id is None` because no OAuth
    # providers are configured) is a fully-trusted-writer environment where
    # ownership rows are never created. Enforcing the preset guard there
    # would make every anonymously-created skill immutable after first write.
    if user_id is not None and existing_owner is None and skill_dir.is_dir():
        logger.warning(
            "Upload rejected: preset skill %s is read-only (no owner record)", skill_id
        )
        raise HTTPException(
            status_code=403,
            detail="预设 Skill 为系统只读，不能上传新版本。请先 fork 一份到你自己的空间。",
        )

    # Claim ownership up-front so concurrent first-time uploads for the same
    # (org, skill_name) can't split-brain (FS of one user, owner row of another).
    ownership_claimed_here = False
    if existing_owner is None and user_id is not None:
        user_db.record_skill_owner(org, skill_name, user_id)
        ownership_claimed_here = True
        actual_owner = user_db.get_skill_owner(org, skill_name)
        if actual_owner != user_id:
            logger.warning(
                "Upload rejected: ownership race lost for %s (winner=%s)", skill_id, actual_owner
            )
            raise HTTPException(status_code=403, detail="Skill belongs to another user")

    # Auto-create skill directory if it doesn't exist
    created_skill_dir = not skill_dir.is_dir()
    if created_skill_dir:
        skill_dir.mkdir(parents=True, exist_ok=True)
        logger.info("Creating new skill directory: %s", skill_dir)

    def _cleanup_on_error() -> None:
        """Undo a failed first-time upload: remove empty skill dir and release
        the ownership row we just claimed, so the caller doesn't squat on the
        name without successfully publishing anything."""
        dir_is_empty = True
        if created_skill_dir:
            try:
                versions_dir = skill_dir / "versions"
                if not versions_dir.exists() or not any(versions_dir.iterdir()):
                    shutil.rmtree(skill_dir, ignore_errors=True)
                else:
                    dir_is_empty = False
            except OSError:
                pass
        else:
            # Pre-existing skill dir: only revert ownership if there are no
            # successful versions on disk.
            versions_dir = skill_dir / "versions"
            if versions_dir.exists() and any(versions_dir.iterdir()):
                dir_is_empty = False
        if ownership_claimed_here and dir_is_empty:
            try:
                user_db.delete_skill_entry(org, skill_name)
            except Exception:
                logger.exception(
                    "Failed to revert ownership claim for %s after upload failure", skill_id,
                )

    version_dir = skill_dir / "versions" / version
    overwrite_backup: Path | None = None

    if version_dir.exists():
        if not overwrite:
            logger.warning("Upload rejected: %s version=%s already exists", skill_id, version)
            raise HTTPException(status_code=409, detail=f"Version {version} already exists")
        # Move old version to a temp location; only delete after successful extraction
        overwrite_backup = version_dir.with_name(f".{version}.bak")
        if overwrite_backup.exists():
            shutil.rmtree(overwrite_backup)
        version_dir.rename(overwrite_backup)

    # #31: Read with size limit
    content = await file.read(settings.max_upload_bytes + 1)
    logger.info("Upload started: %s version=%s overwrite=%s size=%d", skill_id, version, overwrite, len(content))
    if len(content) > settings.max_upload_bytes:
        logger.warning("Upload rejected: %s too large (%d bytes, max %d)", skill_id, len(content), settings.max_upload_bytes)
        _cleanup_on_error()
        raise HTTPException(
            status_code=413,
            detail=f"Upload too large. Maximum size: {settings.max_upload_bytes // (1024*1024)} MB",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        logger.warning("Upload rejected: %s invalid zip file", skill_id)
        _cleanup_on_error()
        raise HTTPException(status_code=400, detail="Invalid zip file")

    # #46: Zip bomb protection
    names = zf.namelist()
    if len(names) > settings.max_zip_files:
        logger.warning("Upload rejected: %s too many files (%d, max %d)", skill_id, len(names), settings.max_zip_files)
        _cleanup_on_error()
        raise HTTPException(status_code=400, detail=f"Too many files in zip (max {settings.max_zip_files})")

    total_uncompressed = sum(info.file_size for info in zf.infolist() if not info.is_dir())
    if total_uncompressed > settings.max_zip_uncompressed_bytes:
        logger.warning("Upload rejected: %s uncompressed too large (%d bytes)", skill_id, total_uncompressed)
        _cleanup_on_error()
        raise HTTPException(
            status_code=400,
            detail=f"Uncompressed size too large (max {settings.max_zip_uncompressed_bytes // (1024*1024)} MB)",
        )

    # Find SKILL.md in the zip
    has_skill_md = any(
        n == "SKILL.md" or n.endswith("/SKILL.md")
        for n in names
    )
    if not has_skill_md:
        logger.warning("Upload rejected: %s no SKILL.md in zip", skill_id)
        _cleanup_on_error()
        raise HTTPException(status_code=400, detail="Zip must contain a SKILL.md file")

    # Determine if all files share a common top-level directory prefix
    prefix = ""
    top_dirs = {n.split("/")[0] for n in names if "/" in n}
    top_files = {n for n in names if "/" not in n and n}
    if len(top_dirs) == 1 and not top_files:
        prefix = top_dirs.pop() + "/"

    # #36: Extract with rollback on failure
    version_dir.mkdir(parents=True, exist_ok=True)
    try:
        for member in zf.infolist():
            if member.is_dir():
                continue
            name = member.filename
            # Strip common prefix if exists
            if prefix and name.startswith(prefix):
                name = name[len(prefix):]
            if not name:
                continue
            # Filter out metadata.json and .git
            parts = Path(name).parts
            if any(p in UPLOAD_FILTER for p in parts):
                continue
            # #27: Path traversal protection
            clean_path = Path(name)
            if clean_path.is_absolute() or ".." in clean_path.parts:
                continue  # Skip dangerous paths
            target = (version_dir / clean_path).resolve()
            if not target.is_relative_to(version_dir.resolve()):
                continue  # Skip paths that escape version_dir
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member.filename))

        # Verify SKILL.md was extracted
        if not (version_dir / "SKILL.md").exists():
            logger.warning("Upload rejected: %s SKILL.md not found after extraction", skill_id)
            raise HTTPException(status_code=400, detail="SKILL.md not found after extraction")
    except HTTPException:
        shutil.rmtree(version_dir, ignore_errors=True)
        if overwrite_backup and overwrite_backup.exists():
            overwrite_backup.rename(version_dir)
        _cleanup_on_error()
        raise
    except Exception:
        # #36: Rollback on unexpected failure
        logger.error("Upload failed: %s unexpected error during extraction", skill_id, exc_info=True)
        shutil.rmtree(version_dir, ignore_errors=True)
        if overwrite_backup and overwrite_backup.exists():
            overwrite_backup.rename(version_dir)
        _cleanup_on_error()
        raise HTTPException(status_code=500, detail="Failed to extract zip file")

    # Similarity check: block if this version is the current release and similar
    # skills exist. Skipped entirely for user-private orgs (copies/forks in a
    # personal space are intentional derivatives). The fork lineage is still
    # excluded for public-org uploads to avoid flagging parents/siblings.
    pre_meta = load_metadata(skill_dir)
    if (
        settings.similarity_threshold > 0
        and overwrite
        and not registry.is_user_org(org)
    ):
        if pre_meta.release == version:
            info = parse_skill_md(skill_dir, org, version=version)
            if info:
                text = f"{info.name} {info.description}"
                exclude_set = _fork_lineage_exclude_set(skill_id, pre_meta)
                similar = search_engine.check_similarity(text, exclude_id=exclude_set)
                if similar:
                    logger.info("Upload blocked by similarity: %s similar to %s", skill_id, [(sid, round(s, 4)) for sid, s in similar])
                    # Rollback: restore the backup
                    shutil.rmtree(version_dir, ignore_errors=True)
                    if overwrite_backup and overwrite_backup.exists():
                        overwrite_backup.rename(version_dir)
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "message": "Similar skills already exist",
                            "similar_skills": [
                                {"id": sid, "score": round(score, 4)} for sid, score in similar
                            ],
                        },
                    )

    # Clean up overwrite backup on success
    if overwrite_backup and overwrite_backup.exists():
        shutil.rmtree(overwrite_backup, ignore_errors=True)

    # Update metadata. Decide append-vs-update from the actual pre-state of
    # meta.versions, not from the `overwrite` query param — clients that always
    # send overwrite=true (e.g. blade-agent's skill-publish) must still advance
    # meta.latest when uploading a genuinely new version number.
    meta = load_metadata(skill_dir)
    now = datetime.now(timezone.utc).isoformat()
    existing = next((v for v in meta.versions if v.version == version), None)
    if existing is not None:
        existing.created_at = now
        existing.changelog = changelog or None
    else:
        meta.versions.append(VersionInfo(version=version, created_at=now, changelog=changelog or None))
        meta.latest = version
    save_metadata(skill_dir, meta)

    # Reload skill if this version is the new active version
    registry.reload_skill(skill_id)

    if user_id is not None:
        user_db.install_skill(user_id, org, skill_name)

    logger.info("Upload completed: %s version=%s overwrite=%s", skill_id, version, overwrite)
    return UploadResponse(id=skill_id, version=version, message=f"Version {version} uploaded successfully")


@router.put("/{org}/{skill_name}/release")
async def set_release(
    org: str,
    skill_name: str,
    body: SetReleaseRequest,
    user_id: str | None = Depends(require_write_access),
):
    _validate_path_component(body.version, "version")
    skill_dir = _get_skill_dir(org, skill_name)
    skill_id = f"{org}/{skill_name}"
    # Private-space visibility: never leak "skill exists" to a non-owner via a
    # 403 response. Apply the same 404 guard as read/upload/fork/install so
    # that private skill names can't be enumerated through this endpoint.
    _assert_org_visible(org, skill_id, user_id)
    logger.info("Set release requested: %s version=%s by user=%s", skill_id, body.version, user_id)

    if not skill_dir.is_dir():
        logger.warning("Set release rejected: skill not found %s", skill_id)
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    user_db = get_user_db()
    owner = user_db.get_skill_owner(org, skill_name)
    if owner is None:
        if user_id is not None:
            raise HTTPException(
                status_code=403,
                detail="预设 Skill 为系统只读，不能切换正式版。",
            )
    elif owner != user_id:
        raise HTTPException(status_code=403, detail="Skill belongs to another user")

    meta = load_metadata(skill_dir)
    version_set = {v.version for v in meta.versions}
    if body.version not in version_set:
        logger.warning("Set release rejected: version %s not found for %s", body.version, skill_id)
        raise HTTPException(status_code=404, detail=f"Version {body.version} does not exist")

    # Similarity check before releasing. Skipped for user-private orgs; fork
    # lineage excluded for public orgs.
    if settings.similarity_threshold > 0 and not registry.is_user_org(org):
        info = parse_skill_md(skill_dir, org, version=body.version)
        if info:
            text = f"{info.name} {info.description}"
            exclude_set = _fork_lineage_exclude_set(skill_id, meta)
            similar = search_engine.check_similarity(text, exclude_id=exclude_set)
            if similar:
                logger.info("Set release blocked by similarity: %s version=%s", skill_id, body.version)
                raise HTTPException(
                    status_code=409,
                    detail={
                        "message": "Similar skills already exist",
                        "similar_skills": [
                            {"id": sid, "score": round(score, 4)} for sid, score in similar
                        ],
                    },
                )

    meta.release = body.version
    save_metadata(skill_dir, meta)

    # Reload skill to pick up the new release version
    registry.reload_skill(skill_id)

    logger.info("Release set: %s -> %s", skill_id, body.version)
    return {"message": f"Release set to {body.version}", "release": body.version}


@router.delete("/{org}/{skill_name}", status_code=204)
async def delete_skill(
    org: str, skill_name: str,
    user_id: str | None = Depends(require_write_access),
):
    """Delete an entire skill (all versions). Owner-only, strictly.

    Preset skills (no ownership row) are treated as system read-only — no user
    can delete them, even if authenticated. This prevents the old "legacy
    fallback" from letting any logged-in user wipe system content.
    """
    skill_dir = _get_skill_dir(org, skill_name)
    skill_id = f"{org}/{skill_name}"
    # Private-space visibility: return 404 uniformly for another user's private
    # skill rather than leaking existence via the 403/404 distinction.
    _assert_org_visible(org, skill_id, user_id)

    if not skill_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    user_db = get_user_db()
    owner = user_db.get_skill_owner(org, skill_name)
    if owner is None:
        # Ownerless skill: blocked for logged-in users (system-preset / read-only)
        # but allowed in no-auth downgrade mode where caller is None (trusted-
        # writer environment with no OAuth providers configured).
        if user_id is not None:
            logger.warning("Delete rejected: %s is preset/read-only", skill_id)
            raise HTTPException(
                status_code=403,
                detail="预设 Skill 为系统只读，不可删除。",
            )
    elif owner != user_id:
        # Owned skill by someone else: reject always, including when caller is
        # anonymous in downgrade mode — an explicit owner still has authority.
        logger.warning(
            "Delete rejected: %s owned by %s, requested by %s", skill_id, owner, user_id
        )
        raise HTTPException(status_code=403, detail="Skill belongs to another user")

    shutil.rmtree(skill_dir)
    registry.remove(skill_dir)
    user_db.delete_skill_entry(org, skill_name)
    logger.info("Deleted skill: %s", skill_id)


class ForkRequest(BaseModel):
    target_name: str


class ForkResponse(BaseModel):
    id: str
    org: str
    name: str


@router.post("/{org}/{skill_name}/fork", response_model=ForkResponse, status_code=201)
async def fork_skill(
    org: str,
    skill_name: str,
    body: ForkRequest,
    user_id: str = Depends(require_authenticated_user_id),
):
    """Create a copy of an existing skill in the caller's private space.

    Target org is always the caller's `user_id`. The fork includes all versions,
    metadata, and files of the source. The caller becomes the owner and has the
    skill auto-installed. A skill with the same name in the user's space causes
    a 409 so the client can prompt for a different name.
    """
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _validate_path_component(body.target_name, "target_name")

    source_dir = _get_skill_dir(org, skill_name)
    if not source_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Source skill not found: {org}/{skill_name}")

    # Private-space visibility: you can only fork your own private skills or
    # public-org skills. Forking from another user's private space would read
    # files you aren't allowed to see.
    if registry.is_user_org(org) and org != user_id:
        raise HTTPException(status_code=404, detail=f"Source skill not found: {org}/{skill_name}")

    # Make sure the user has a private space; then target into it.
    target_skills_dir = registry.ensure_user_space(user_id)
    target_org = user_id
    target_dir = target_skills_dir / body.target_name
    target_id = f"{target_org}/{body.target_name}"
    if target_dir.exists():
        raise HTTPException(
            status_code=409,
            detail=f"你的空间里已经有同名 Skill：{body.target_name}，请换个名字",
        )
    if (target_org, body.target_name) == (org, skill_name):
        raise HTTPException(status_code=400, detail="Target must differ from source")

    user_db = get_user_db()
    # Claim ownership first so a racing upload to the target loses cleanly.
    user_db.record_skill_owner(target_org, body.target_name, user_id)
    actual_owner = user_db.get_skill_owner(target_org, body.target_name)
    if actual_owner != user_id:
        raise HTTPException(status_code=409, detail="Ownership race lost for target")

    try:
        shutil.copytree(source_dir, target_dir)
    except FileExistsError:
        # A concurrent fork to the same target already finished and its files
        # are on disk. The winner's ownership/install rows are authoritative —
        # we must NOT strip them in our rollback (which would leave the
        # on-disk fork orphaned as ownerless).
        raise HTTPException(
            status_code=409,
            detail=f"你的空间里已经有同名 Skill：{body.target_name}，请换个名字",
        )
    except Exception:
        # Unknown filesystem failure. If the target dir is empty / partial,
        # remove any leftovers and release the ownership row; if someone else
        # populated it in the meantime, leave their state alone.
        target_populated = target_dir.is_dir() and any(target_dir.iterdir())
        if not target_populated:
            shutil.rmtree(target_dir, ignore_errors=True)
            user_db.delete_skill_entry(target_org, body.target_name)
        raise

    # Record lineage (informational — similarity check is skipped for user-org
    # anyway). Useful for future "show source" UX and dedup-by-lineage.
    # No need to scrub preinstalled/uninstall_disabled here: those flags now
    # live in the central skill_flags.json keyed by full skill_id, so a fresh
    # fork id (under the user's private space) naturally resolves to the
    # default (False, False).
    try:
        meta = load_metadata(target_dir)
        meta.forked_from = f"{org}/{skill_name}"
        save_metadata(target_dir, meta)
    except Exception:
        logger.exception("Failed to record forked_from for %s", target_id)

    user_db.install_skill(user_id, target_org, body.target_name)
    registry.reload_skill(target_id)
    logger.info(
        "Forked %s/%s -> %s by user %s", org, skill_name, target_id, user_id
    )
    return ForkResponse(id=target_id, org=target_org, name=body.target_name)


# #48: File listing (read-only, validates paths + private-space visibility)
@router.get("/{org}/{skill_name}/files", response_model=FileListResponse)
async def list_skill_files(
    org: str,
    skill_name: str,
    user_id: str | None = Depends(optional_user_id),
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
    _assert_org_visible(org, skill_id, user_id)
    skill = registry.get(skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    entries: list[FileEntry] = []
    for file_path in sorted(skill.path.rglob("*")):
        if not file_path.is_file():
            continue
        if any(part in IGNORE_DIRS for part in file_path.parts):
            continue
        rel = str(file_path.relative_to(skill.path))
        is_binary = file_path.suffix.lower() in BINARY_EXTENSIONS
        entries.append(FileEntry(path=rel, size=file_path.stat().st_size, is_binary=is_binary))
    return FileListResponse(files=entries)


@router.get("/{org}/{skill_name}/files/{file_path:path}", response_model=FileContentResponse)
async def get_file_content(
    org: str,
    skill_name: str,
    file_path: str,
    user_id: str | None = Depends(optional_user_id),
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
    _assert_org_visible(org, skill_id, user_id)
    skill = registry.get(skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    target = (skill.path / file_path).resolve()
    # #30: Fix path traversal check — use is_relative_to instead of startswith
    if not target.is_relative_to(skill.path.resolve()):
        raise HTTPException(status_code=403, detail="Access denied")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {file_path}")

    suffix = target.suffix.lower()
    if suffix in BINARY_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Binary file cannot be displayed")

    # #49: File size limit
    file_size = target.stat().st_size
    if file_size > settings.max_file_read_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File too large ({file_size} bytes). Max: {settings.max_file_read_bytes} bytes",
        )

    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File is not valid UTF-8 text")

    language = EXTENSION_LANGUAGE_MAP.get(suffix, "text")
    return FileContentResponse(path=file_path, content=content, language=language)


# #32: Streaming zip download
@router.get("/{org}/{skill_name}/download")
async def download_skill(
    org: str,
    skill_name: str,
    user_id: str | None = Depends(optional_user_id),
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
    _assert_org_visible(org, skill_id, user_id)
    skill = registry.get(skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    def generate_zip():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            skill_dir = skill.path

            def _add_tree(root: Path, prefix: str) -> None:
                for file_path in sorted(root.rglob("*")):
                    if not file_path.is_file():
                        continue
                    if any(part in DOWNLOAD_EXCLUDE_DIRS for part in file_path.parts):
                        continue
                    if file_path.name in DOWNLOAD_EXCLUDE_NAMES:
                        continue
                    rel = file_path.relative_to(root).as_posix()
                    arcname = f"{prefix}/{rel}"
                    zf.write(file_path, arcname)

            # Skill files: use skill_name as top-level directory (no version number)
            _add_tree(skill_dir, skill_name)

            # Bundle org-level shared directories (e.g. _common/) at the zip root.
            # _common/ lives under skills/ — for commands/ we go up to org root.
            # Path chain: versions/X.Y.Z → skill_name → skills|commands → org_root
            container = skill_dir.parent.parent.parent  # skills/ or commands/
            org_root = container.parent  # org root
            # Check skills/_common/ (shared across both skills and commands)
            common_dir = org_root / "skills" / "_common"
            if not common_dir.is_dir():
                # Fallback: check same container level
                common_dir = container / "_common"
            if common_dir.is_dir():
                _add_tree(common_dir, "_common")

        buf.seek(0)
        yield from iter(lambda: buf.read(8192), b"")

    return StreamingResponse(
        generate_zip(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(skill_id)}.zip"},
    )
