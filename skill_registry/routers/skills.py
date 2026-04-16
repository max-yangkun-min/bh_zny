import io
import logging
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from ..auth.db import get_user_db
from ..auth.deps import optional_user_id, require_write_access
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


@router.get("/orgs")
async def list_orgs():
    return {"orgs": sorted(registry.org_map.keys())}


# #54: Pagination support
@router.get("", response_model=SkillListResponse)
async def list_skills(
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    org: str | None = Query(None),
    user_id: str | None = Depends(optional_user_id),
):
    skills = registry.all_skills()
    if org:
        skills = [s for s in skills if s.id.startswith(org + "/")]
    total = len(skills)
    page = skills[offset:offset + limit]

    owned: set[tuple[str, str]] = set()
    installed: set[tuple[str, str]] = set()
    if user_id is not None:
        user_db = get_user_db()
        owned = set(user_db.list_owned_skills(user_id))
        installed = set(user_db.list_installed_skills(user_id))

    summaries: list[SkillSummary] = []
    for s in page:
        org_part, _, name_part = s.id.partition("/")
        key = (org_part, name_part)
        summaries.append(
            SkillSummary(
                id=s.id,
                name=s.name,
                description=s.description,
                created_at=s.created_at,
                is_owner=(key in owned) if user_id is not None else None,
                is_installed=(key in installed) if user_id is not None else None,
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
    results = search_engine.search(q, top_k=limit, candidates=candidate_set, doc_type=type)
    logger.debug("Search: q=%r limit=%d type=%r installed_only=%s results=%d", q, limit, type, installed_only, len(results))
    return SearchResponse(results=results, total=len(results))


@router.get("/{org}/{skill_name}", response_model=SkillDetail)
async def get_skill(org: str, skill_name: str):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
    skill = registry.get(skill_id)
    if not skill:
        logger.debug("Skill not found: %s", skill_id)
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    skill_dir = _get_skill_dir(org, skill_name)
    meta = load_metadata(skill_dir)

    return SkillDetail(
        id=skill.id,
        name=skill.name,
        description=skill.description,
        content=skill.content,
        version=skill.version,
        release=meta.release,
        latest=meta.latest,
    )


@router.get("/{org}/{skill_name}/versions", response_model=VersionListResponse)
async def list_versions(org: str, skill_name: str):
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
async def get_skill_version(org: str, skill_name: str, version: str):
    _validate_path_component(version, "version")
    skill_dir = _get_skill_dir(org, skill_name)
    version_dir = skill_dir / "versions" / version
    if not version_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Version not found: {version}")

    info = parse_skill_md(skill_dir, org, version=version)
    if not info:
        raise HTTPException(status_code=404, detail=f"SKILL.md not found in version {version}")

    meta = load_metadata(skill_dir)
    return SkillDetail(
        id=info.id,
        name=info.name,
        description=info.description,
        content=info.content,
        version=version,
        release=meta.release,
        latest=meta.latest,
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

    user_db = get_user_db()
    existing_owner = user_db.get_skill_owner(org, skill_name)
    if existing_owner is not None and existing_owner != user_id:
        logger.warning(
            "Upload rejected: %s owned by %s, requested by %s", skill_id, existing_owner, user_id
        )
        raise HTTPException(status_code=403, detail="Skill belongs to another user")

    # Claim ownership up-front so concurrent first-time uploads for the same
    # (org, skill_name) can't split-brain (FS of one user, owner row of another).
    if existing_owner is None and user_id is not None:
        user_db.record_skill_owner(org, skill_name, user_id)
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
        """Remove auto-created skill directory if it's empty (no versions yet)."""
        if created_skill_dir:
            try:
                versions_dir = skill_dir / "versions"
                if not versions_dir.exists() or not any(versions_dir.iterdir()):
                    shutil.rmtree(skill_dir, ignore_errors=True)
            except OSError:
                pass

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

    # Similarity check: block if this version is the current release and similar skills exist
    if settings.similarity_threshold > 0 and overwrite:
        pre_meta = load_metadata(skill_dir)
        if pre_meta.release == version:
            info = parse_skill_md(skill_dir, org, version=version)
            if info:
                text = f"{info.name} {info.description}"
                similar = search_engine.check_similarity(text, exclude_id=skill_id)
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

    # Update metadata
    meta = load_metadata(skill_dir)
    now = datetime.now(timezone.utc).isoformat()
    if overwrite:
        # Update existing version entry instead of appending
        for v in meta.versions:
            if v.version == version:
                v.created_at = now
                v.changelog = changelog or None
                break
        # Don't update meta.latest on overwrite — the version already exists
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


@router.put("/{org}/{skill_name}/release", dependencies=[Depends(_require_write_access)])
async def set_release(org: str, skill_name: str, body: SetReleaseRequest):
    _validate_path_component(body.version, "version")
    skill_dir = _get_skill_dir(org, skill_name)
    skill_id = f"{org}/{skill_name}"
    logger.info("Set release requested: %s version=%s", skill_id, body.version)

    if not skill_dir.is_dir():
        logger.warning("Set release rejected: skill not found %s", skill_id)
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    meta = load_metadata(skill_dir)
    version_set = {v.version for v in meta.versions}
    if body.version not in version_set:
        logger.warning("Set release rejected: version %s not found for %s", body.version, skill_id)
        raise HTTPException(status_code=404, detail=f"Version {body.version} does not exist")

    # Similarity check before releasing
    if settings.similarity_threshold > 0:
        info = parse_skill_md(skill_dir, org, version=body.version)
        if info:
            text = f"{info.name} {info.description}"
            similar = search_engine.check_similarity(text, exclude_id=skill_id)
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
    """Delete an entire skill (all versions).

    Owner-only when ownership is recorded; legacy skills (no ownership row)
    remain deletable by any authenticated user.
    """
    skill_dir = _get_skill_dir(org, skill_name)
    skill_id = f"{org}/{skill_name}"

    if not skill_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    user_db = get_user_db()
    owner = user_db.get_skill_owner(org, skill_name)
    if owner is not None and owner != user_id:
        logger.warning(
            "Delete rejected: %s owned by %s, requested by %s", skill_id, owner, user_id
        )
        raise HTTPException(status_code=403, detail="Skill belongs to another user")

    shutil.rmtree(skill_dir)
    registry.remove(skill_dir)
    user_db.delete_skill_entry(org, skill_name)
    logger.info("Deleted skill: %s", skill_id)


# #48: File listing (read-only, no auth needed but validates paths)
@router.get("/{org}/{skill_name}/files", response_model=FileListResponse)
async def list_skill_files(org: str, skill_name: str):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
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
async def get_file_content(org: str, skill_name: str, file_path: str):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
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
async def download_skill(org: str, skill_name: str):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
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
                    rel = file_path.relative_to(root)
                    arcname = f"{prefix}/{rel}"
                    zf.write(file_path, arcname)

            # Skill files: use skill_name as top-level directory (no version number)
            _add_tree(skill_dir, skill_name)

            # Bundle org-level shared directories (e.g. _common/) inside
            # the skill directory so they are co-located after extraction.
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
                for file_path in sorted(common_dir.rglob("*")):
                    if not file_path.is_file():
                        continue
                    if any(part in DOWNLOAD_EXCLUDE_DIRS for part in file_path.parts):
                        continue
                    if file_path.name in DOWNLOAD_EXCLUDE_NAMES:
                        continue
                    rel = file_path.relative_to(common_dir.parent)
                    arcname = f"{skill_name}/{rel}"
                    zf.write(file_path, arcname)

        buf.seek(0)
        yield from iter(lambda: buf.read(8192), b"")

    return StreamingResponse(
        generate_zip(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(skill_id)}.zip"},
    )
