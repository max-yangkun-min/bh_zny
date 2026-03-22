import io
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import yaml
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse

from ..metadata import (
    load_metadata,
    resolve_active_version,
    save_metadata,
)
from ..models import (
    CompositeSkillCreate,
    FileContentResponse,
    FileEntry,
    FileListResponse,
    SearchResponse,
    SetReleaseRequest,
    SkillDetail,
    SkillListResponse,
    SkillSummary,
    SkillType,
    UploadResponse,
    VersionInfo,
    VersionListResponse,
)
from ..config import settings
from ..parser import parse_skill_md
from ..registry import registry
from ..search.engine import search_engine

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
_SAFE_NAME_RE = re.compile(r"^[\w][\w ._:-]*$", re.UNICODE)


def _validate_path_component(value: str, param_name: str) -> str:
    """Validate that a URL path parameter is safe (no traversal, no special chars)."""
    if not value or ".." in value or "/" in value or "\\" in value:
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}: {value!r}")
    if not _SAFE_NAME_RE.match(value):
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}: {value!r}")
    return value


# #33: API key authentication for write operations
async def _require_api_key(request: Request) -> None:
    if not settings.api_key:
        return  # No auth configured
    auth = request.headers.get("Authorization", "")
    if auth == f"Bearer {settings.api_key}" or auth == settings.api_key:
        return
    raise HTTPException(status_code=401, detail="Unauthorized: invalid or missing API key")


def _get_skill_dir(org: str, skill_name: str) -> Path:
    """Resolve the skill root directory from org and skill_name.

    Prefers the registered skill's path over raw directory probing.
    """
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
    # Use registry's resolved path first (respects parsed type)
    resolved = registry.skill_dir_for_id(skill_id)
    if resolved:
        return resolved
    raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")


def _get_org_root(org: str) -> Path:
    _validate_path_component(org, "org")
    org_root = registry.org_map.get(org)
    if not org_root:
        raise HTTPException(status_code=404, detail=f"Organization not found: {org}")
    return org_root


def _cleanup_on_error(skill_dir: Path, created_skill_dir: bool) -> None:
    """Remove auto-created skill directory if it is still empty."""
    if created_skill_dir:
        try:
            versions_dir = skill_dir / "versions"
            if not versions_dir.exists() or not any(versions_dir.iterdir()):
                shutil.rmtree(skill_dir, ignore_errors=True)
        except OSError:
            pass


def _prepare_version_dir(version_dir: Path, overwrite: bool) -> Path | None:
    overwrite_backup: Path | None = None
    if version_dir.exists():
        if not overwrite:
            raise HTTPException(status_code=409, detail=f"Version {version_dir.name} already exists")
        overwrite_backup = version_dir.with_name(f".{version_dir.name}.bak")
        if overwrite_backup.exists():
            shutil.rmtree(overwrite_backup)
        version_dir.rename(overwrite_backup)
    return overwrite_backup


def _rollback_version_dir(
    version_dir: Path,
    overwrite_backup: Path | None,
    skill_dir: Path,
    created_skill_dir: bool,
) -> None:
    shutil.rmtree(version_dir, ignore_errors=True)
    if overwrite_backup and overwrite_backup.exists():
        overwrite_backup.rename(version_dir)
    _cleanup_on_error(skill_dir, created_skill_dir)


def _finalize_metadata(skill_dir: Path, version: str, changelog: str, overwrite: bool) -> None:
    meta = load_metadata(skill_dir)
    now = datetime.now(timezone.utc).isoformat()
    if overwrite:
        for v in meta.versions:
            if v.version == version:
                v.created_at = now
                v.changelog = changelog or None
                break
        else:
            meta.versions.append(VersionInfo(version=version, created_at=now, changelog=changelog or None))
    else:
        meta.versions.append(VersionInfo(version=version, created_at=now, changelog=changelog or None))
        meta.latest = version
    save_metadata(skill_dir, meta)


def _check_similarity_on_overwrite(skill_dir: Path, org: str, version: str, skill_id: str) -> None:
    if settings.similarity_threshold <= 0:
        return
    pre_meta = load_metadata(skill_dir)
    if pre_meta.release != version:
        return
    info = parse_skill_md(skill_dir, org, version=version)
    if not info:
        return
    text = f"{info.name} {info.description}"
    similar = search_engine.check_similarity(text, exclude_id=skill_id)
    if similar:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Similar skills already exist",
                "similar_skills": [
                    {"id": sid, "score": round(score, 4)} for sid, score in similar
                ],
            },
        )


def _build_command_md(
    skill_name: str, body: CompositeSkillCreate, existing_file: Path | None = None,
) -> str:
    # When name/description are omitted, preserve existing frontmatter values
    existing_name = skill_name
    existing_desc = ""
    if existing_file and existing_file.exists():
        try:
            import re
            text = existing_file.read_text(encoding="utf-8")
            fm_match = re.match(r"\A---[ \t]*\n(.*?\n)---[ \t]*\n", text, re.DOTALL)
            if fm_match:
                fm = yaml.safe_load(fm_match.group(1))
                if isinstance(fm, dict):
                    existing_name = str(fm.get("name", skill_name))
                    existing_desc = str(fm.get("description", ""))
        except Exception:
            pass

    frontmatter = {
        "name": body.name if body.name is not None else existing_name,
        "description": body.description if body.description is not None else existing_desc,
    }
    command_md = "---\n"
    command_md += yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False)
    command_md += "---\n"
    command_md += body.content
    if not command_md.endswith("\n"):
        command_md += "\n"
    return command_md


@router.get("/orgs")
async def list_orgs():
    return {"orgs": sorted(registry.org_map.keys())}


# #54: Pagination support
@router.get("", response_model=SkillListResponse)
async def list_skills(
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    org: str | None = Query(None),
    type: SkillType | None = Query(None),
):
    skills = registry.all_skills()
    if org:
        skills = [s for s in skills if s.id.startswith(org + "/")]
    if type is not None:
        skills = [s for s in skills if s.type == type]
    total = len(skills)
    page = skills[offset:offset + limit]
    summaries = [
        SkillSummary(
            id=s.id,
            name=s.name,
            description=s.description,
            created_at=s.created_at,
            type=s.type,
            context=s.context,
        )
        for s in page
    ]
    return SkillListResponse(skills=summaries, total=total, offset=offset, limit=limit)


@router.get("/search", response_model=SearchResponse)
async def search_skills(
    q: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=100),
    candidates: list[str] | None = Query(None),
):
    candidate_set = set(candidates) if candidates else None
    results = search_engine.search(q, top_k=limit, candidates=candidate_set)
    return SearchResponse(results=results, total=len(results))


@router.get("/{org}/{skill_name}", response_model=SkillDetail)
async def get_skill(org: str, skill_name: str):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    skill_id = f"{org}/{skill_name}"
    skill = registry.get(skill_id)
    if not skill:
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
        type=skill.type,
        context=skill.context,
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
        raise HTTPException(status_code=404, detail=f"Entry file not found in version {version}")

    meta = load_metadata(skill_dir)
    return SkillDetail(
        id=info.id,
        name=info.name,
        description=info.description,
        content=info.content,
        version=version,
        release=meta.release,
        latest=meta.latest,
        type=info.type,
        context=info.context,
    )


# #33: Write operations require API key
@router.post("/{org}/{skill_name}/versions/{version}", response_model=UploadResponse,
             dependencies=[Depends(_require_api_key)])
async def upload_version(
    org: str, skill_name: str, version: str, file: UploadFile,
    changelog: str = Form(""), overwrite: bool = Query(False),
):
    _validate_path_component(skill_name, "skill_name")
    _validate_path_component(version, "version")
    org_root = _get_org_root(org)
    skill_dir = org_root / "skills" / skill_name
    skill_id = f"{org}/{skill_name}"
    composite_dir = org_root / "commands" / skill_name
    if composite_dir.is_dir():
        raise HTTPException(status_code=409, detail=f"Composite skill already exists: {skill_id}")

    # Auto-create skill directory if it doesn't exist
    created_skill_dir = not skill_dir.is_dir()
    if created_skill_dir:
        skill_dir.mkdir(parents=True, exist_ok=True)

    version_dir = skill_dir / "versions" / version
    overwrite_backup: Path | None = None

    # #31: Read with size limit
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        _cleanup_on_error(skill_dir, created_skill_dir)
        raise HTTPException(
            status_code=413,
            detail=f"Upload too large. Maximum size: {settings.max_upload_bytes // (1024*1024)} MB",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        _cleanup_on_error(skill_dir, created_skill_dir)
        raise HTTPException(status_code=400, detail="Invalid zip file")

    # #46: Zip bomb protection
    names = zf.namelist()
    if len(names) > settings.max_zip_files:
        _cleanup_on_error(skill_dir, created_skill_dir)
        raise HTTPException(status_code=400, detail=f"Too many files in zip (max {settings.max_zip_files})")

    total_uncompressed = sum(info.file_size for info in zf.infolist() if not info.is_dir())
    if total_uncompressed > settings.max_zip_uncompressed_bytes:
        _cleanup_on_error(skill_dir, created_skill_dir)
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
        _cleanup_on_error(skill_dir, created_skill_dir)
        raise HTTPException(status_code=400, detail="Zip must contain a SKILL.md file")

    # Determine if all files share a common top-level directory prefix
    prefix = ""
    top_dirs = {n.split("/")[0] for n in names if "/" in n}
    top_files = {n for n in names if "/" not in n and n}
    if len(top_dirs) == 1 and not top_files:
        prefix = top_dirs.pop() + "/"

    # #36: Extract with rollback on failure
    overwrite_backup = _prepare_version_dir(version_dir, overwrite)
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
            raise HTTPException(status_code=400, detail="SKILL.md not found after extraction")
        # Reject if COMMAND.md also exists (mutual exclusion)
        if (version_dir / "COMMAND.md").exists():
            raise HTTPException(status_code=400, detail="SKILL.md and COMMAND.md cannot coexist in the same version")
    except HTTPException:
        _rollback_version_dir(version_dir, overwrite_backup, skill_dir, created_skill_dir)
        raise
    except Exception:
        _rollback_version_dir(version_dir, overwrite_backup, skill_dir, created_skill_dir)
        raise HTTPException(status_code=500, detail="Failed to extract zip file")

    # Similarity check: block if this version is the current release and similar skills exist
    if overwrite:
        try:
            _check_similarity_on_overwrite(skill_dir, org, version, skill_id)
        except HTTPException:
            _rollback_version_dir(version_dir, overwrite_backup, skill_dir, created_skill_dir)
            raise

    # Clean up overwrite backup on success
    if overwrite_backup and overwrite_backup.exists():
        shutil.rmtree(overwrite_backup, ignore_errors=True)

    _finalize_metadata(skill_dir, version, changelog, overwrite)

    # Reload skill if this version is the new active version
    registry.reload_skill(skill_id)

    return UploadResponse(id=skill_id, version=version, message=f"Version {version} uploaded successfully")


@router.post(
    "/{org}/{skill_name}/versions/{version}/command",
    response_model=UploadResponse,
    dependencies=[Depends(_require_api_key)],
)
async def upload_command_version(
    org: str,
    skill_name: str,
    version: str,
    body: CompositeSkillCreate,
    overwrite: bool = Query(False),
    changelog: str = Query(""),
):
    _validate_path_component(skill_name, "skill_name")
    _validate_path_component(version, "version")
    org_root = _get_org_root(org)
    skill_dir = org_root / "commands" / skill_name
    skill_id = f"{org}/{skill_name}"
    atomic_dir = org_root / "skills" / skill_name
    if atomic_dir.is_dir():
        raise HTTPException(status_code=409, detail=f"Atomic skill already exists: {skill_id}")

    # Preserve frontmatter from existing version (overwrite) or active version (new)
    existing_cmd_file: Path | None = None
    if overwrite:
        existing_cmd_file = skill_dir / "versions" / version / "COMMAND.md"
    elif skill_dir.is_dir():
        meta = load_metadata(skill_dir)
        active = resolve_active_version(meta)
        if active:
            existing_cmd_file = skill_dir / "versions" / active / "COMMAND.md"
    command_md = _build_command_md(skill_name, body, existing_file=existing_cmd_file)
    if len(command_md.encode("utf-8")) > settings.max_skill_md_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"COMMAND.md too large. Maximum size: {settings.max_skill_md_bytes} bytes",
        )

    created_skill_dir = not skill_dir.is_dir()
    if created_skill_dir:
        skill_dir.mkdir(parents=True, exist_ok=True)

    version_dir = skill_dir / "versions" / version
    overwrite_backup = _prepare_version_dir(version_dir, overwrite)

    try:
        version_dir.mkdir(parents=True, exist_ok=True)
        command_file = version_dir / "COMMAND.md"
        command_file.write_text(command_md, encoding="utf-8")
    except Exception:
        _rollback_version_dir(version_dir, overwrite_backup, skill_dir, created_skill_dir)
        raise HTTPException(status_code=500, detail="Failed to write COMMAND.md")

    if overwrite:
        try:
            _check_similarity_on_overwrite(skill_dir, org, version, skill_id)
        except HTTPException:
            _rollback_version_dir(version_dir, overwrite_backup, skill_dir, created_skill_dir)
            raise

    if overwrite_backup and overwrite_backup.exists():
        shutil.rmtree(overwrite_backup, ignore_errors=True)

    _finalize_metadata(skill_dir, version, changelog, overwrite)
    registry.reload_skill(skill_id)

    return UploadResponse(id=skill_id, version=version, message=f"Version {version} uploaded successfully")


@router.put("/{org}/{skill_name}/release", dependencies=[Depends(_require_api_key)])
async def set_release(org: str, skill_name: str, body: SetReleaseRequest):
    _validate_path_component(body.version, "version")
    skill_dir = _get_skill_dir(org, skill_name)
    skill_id = f"{org}/{skill_name}"

    if not skill_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    meta = load_metadata(skill_dir)
    version_set = {v.version for v in meta.versions}
    if body.version not in version_set:
        raise HTTPException(status_code=404, detail=f"Version {body.version} does not exist")

    # Similarity check before releasing
    if settings.similarity_threshold > 0:
        info = parse_skill_md(skill_dir, org, version=body.version)
        if info:
            text = f"{info.name} {info.description}"
            similar = search_engine.check_similarity(text, exclude_id=skill_id)
            if similar:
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

    return {"message": f"Release set to {body.version}", "release": body.version}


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

            def _add_tree(root: Path, base_for_arcname: Path) -> None:
                for file_path in sorted(root.rglob("*")):
                    if not file_path.is_file():
                        continue
                    if any(part in DOWNLOAD_EXCLUDE_DIRS for part in file_path.parts):
                        continue
                    if file_path.name in DOWNLOAD_EXCLUDE_NAMES:
                        continue
                    arcname = str(file_path.relative_to(base_for_arcname))
                    zf.write(file_path, arcname)

            # Skill files: versions/X.Y.Z/* → arcname relative to versions/
            _add_tree(skill_dir, skill_dir.parent)

            # Bundle org-level shared directories (e.g. _common/) inside
            # the version directory so they are co-located after extraction.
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
                version_name = skill_dir.name  # e.g. "1.0.0"
                for file_path in sorted(common_dir.rglob("*")):
                    if not file_path.is_file():
                        continue
                    if any(part in DOWNLOAD_EXCLUDE_DIRS for part in file_path.parts):
                        continue
                    if file_path.name in DOWNLOAD_EXCLUDE_NAMES:
                        continue
                    rel = file_path.relative_to(common_dir.parent)
                    arcname = f"{version_name}/{rel}"
                    zf.write(file_path, arcname)

        buf.seek(0)
        yield from iter(lambda: buf.read(8192), b"")

    return StreamingResponse(
        generate_zip(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(skill_id)}.zip"},
    )
