"""Solution endpoints (slimmed).

No versions, no fork, no install / uninstall, no owner concept. Anyone with
`require_write_access` can upload or delete; reads are public.
"""

import io
import logging
import re
import shutil
import zipfile
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile
from fastapi.responses import StreamingResponse

from ...auth.deps import optional_user_id, require_write_access
from ...config import settings
from ...models import FileContentResponse, FileEntry, FileListResponse
from ..models import (
    SolutionDetail,
    SolutionListResponse,
    SolutionSummary,
    SolutionUploadResponse,
)
from ..parser import parse_solution_yaml
from ..registry import solution_registry

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/solutions", tags=["solutions"])

IGNORE_DIRS = {"__pycache__", ".git", "node_modules", ".venv", ".tox", "__MACOSX"}
# Files dropped when extracting an uploaded zip. `__MACOSX` and `.DS_Store`
# are added so Finder-created zips don't carry junk into the extracted tree
# (also prevents them from defeating the single-prefix strip below).
UPLOAD_FILTER = {".git", "__MACOSX", ".DS_Store"}
# Sensitive filenames hidden from every read path — files listing, single
# file fetch, and zip download. Reads and downloads must apply the same
# exclusion or callers can pull `.env` via `/files/.env` even though
# `/download` filters it.
SENSITIVE_NAMES = {".env", ".env.local", "credentials.json", ".secrets", ".htpasswd"}
DOWNLOAD_EXCLUDE_NAMES = SENSITIVE_NAMES
DOWNLOAD_EXCLUDE_DIRS = {"__pycache__", ".git", "node_modules", ".venv", ".tox", "__MACOSX"}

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
    ".j2": "jinja2",
}

_SAFE_NAME_RE = re.compile(r"^[\w][\w._-]*$", re.UNICODE)


def _validate_path_component(value: str, param_name: str) -> str:
    if not value or ".." in value or "/" in value or "\\" in value:
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}: {value!r}")
    if not _SAFE_NAME_RE.match(value):
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}: {value!r}")
    return value


def _get_solution_dir(org: str, solution_name: str) -> Path:
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    solutions_path = solution_registry.org_map.get(org)
    if not solutions_path:
        raise HTTPException(status_code=404, detail=f"Organization not found: {org}")
    return solutions_path / solution_name


def _to_summary(s) -> SolutionSummary:
    org_part, _, _ = s.id.partition("/")
    return SolutionSummary(
        id=s.id,
        name=s.name,
        description=s.description,
        org=org_part,
        version=s.version,
        layout_type=s.layout_type,
        role_count=len(s.roles),
        builtin_skill_count=len(s.builtin_skill_ids),
    )


def _to_detail(s) -> SolutionDetail:
    org_part, _, _ = s.id.partition("/")
    return SolutionDetail(
        id=s.id,
        name=s.name,
        description=s.description,
        org=org_part,
        version=s.version,
        manifest_version=s.manifest_version,
        layout_type=s.layout_type,
        initial_mode=s.initial_mode,
        initial_message=s.initial_message,
        skill_tools_enabled=s.skill_tools_enabled,
        roles=s.roles,
        data=s.data,
        builtin_skill_ids=s.builtin_skill_ids,
        builtin_skills=s.builtin_skills,
    )


@router.get("/orgs")
async def list_solution_orgs(_: str | None = Depends(optional_user_id)):
    """List org ids configured via SKILL_REGISTRY_SOLUTION_PATHS.

    Order follows the env list, so admins can control the chip ordering by
    arranging the paths array.
    """
    orgs = list(solution_registry.org_map.keys())
    return {
        "orgs": orgs,
        "org_options": [{"id": org, "display_name": org} for org in orgs],
    }


@router.get("", response_model=SolutionListResponse)
async def list_solutions(
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    org: str | None = Query(None),
    user_id: str | None = Depends(optional_user_id),
):
    if user_id is not None:
        response.headers["Cache-Control"] = "private, no-store"
    items = solution_registry.all_solutions()
    if org:
        items = [s for s in items if s.id.startswith(org + "/")]
    total = len(items)
    page = items[offset:offset + limit]
    summaries = [_to_summary(s) for s in page]
    return SolutionListResponse(solutions=summaries, total=total, offset=offset, limit=limit)


@router.get("/{org}/{solution_name}", response_model=SolutionDetail)
async def get_solution(
    org: str,
    solution_name: str,
    _: str | None = Depends(optional_user_id),
):
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    solution_id = f"{org}/{solution_name}"
    s = solution_registry.get(solution_id)
    if not s:
        raise HTTPException(status_code=404, detail=f"Solution not found: {solution_id}")
    return _to_detail(s)


@router.post("/{org}/{solution_name}", response_model=SolutionUploadResponse)
async def upload_solution(
    org: str,
    solution_name: str,
    file: UploadFile,
    overwrite: bool = Query(False),
    _user_id: str | None = Depends(require_write_access),
):
    """Upload a solution zip; replaces the entire solution directory.

    Without `overwrite=true`, returns 409 when a solution with the same id
    already exists. With `overwrite=true`, the existing directory is renamed
    to `<id>.bak` first; on any failure during validation or extraction the
    backup is restored.
    """
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    solutions_root = solution_registry.org_map.get(org)
    if not solutions_root:
        raise HTTPException(status_code=404, detail=f"Organization not found: {org}")

    solution_id = f"{org}/{solution_name}"
    solution_dir = solutions_root / solution_name
    backup: Path | None = None
    if solution_dir.exists():
        if not overwrite:
            raise HTTPException(status_code=409, detail=f"Solution {solution_id} already exists")
        backup = solution_dir.with_name(f".{solution_name}.bak")
        if backup.exists():
            shutil.rmtree(backup)
        solution_dir.rename(backup)

    def _restore_backup() -> None:
        if backup and backup.exists() and not solution_dir.exists():
            backup.rename(solution_dir)

    def _fail(status: int, detail: str):
        _restore_backup()
        return HTTPException(status_code=status, detail=detail)

    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise _fail(
            413, f"Upload too large (max {settings.max_upload_bytes // (1024*1024)} MB)"
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise _fail(400, "Invalid zip file")

    names = zf.namelist()
    if len(names) > settings.max_solution_zip_files:
        raise _fail(400, f"Too many files in zip (max {settings.max_solution_zip_files})")
    total_uncompressed = sum(info.file_size for info in zf.infolist() if not info.is_dir())
    if total_uncompressed > settings.max_zip_uncompressed_bytes:
        raise _fail(
            400,
            f"Uncompressed too large (max {settings.max_zip_uncompressed_bytes // (1024*1024)} MB)",
        )

    has_solution_yaml = any(n == "solution.yaml" or n.endswith("/solution.yaml") for n in names)
    if not has_solution_yaml:
        raise _fail(400, "Zip must contain a solution.yaml file")

    # Detect a single common top-level prefix so users can zip "MySolution/"
    # and get the contents extracted at the solution root. Skip macOS Finder
    # artefacts (`__MACOSX/`, `.DS_Store`) when computing the prefix —
    # otherwise a Finder zip looks like 2 top-level dirs and no prefix gets
    # stripped, then extraction fails because solution.yaml is one level deep.
    def _ignored_at_prefix_scan(name: str) -> bool:
        first = name.split("/", 1)[0]
        return first in UPLOAD_FILTER or first == "__MACOSX"

    prefix = ""
    relevant = [n for n in names if n and not _ignored_at_prefix_scan(n)]
    top_dirs = {n.split("/")[0] for n in relevant if "/" in n}
    top_files = {n for n in relevant if "/" not in n}
    if len(top_dirs) == 1 and not top_files:
        prefix = top_dirs.pop() + "/"

    # mkdir is inside the try block so a failure here (ENOSPC, permission,
    # etc) goes through the rollback path that restores the overwrite backup.
    # Otherwise the .bak rename would orphan the previous solution on disk.
    try:
        solution_dir.mkdir(parents=True, exist_ok=True)
        for member in zf.infolist():
            if member.is_dir():
                continue
            name = member.filename
            if prefix and name.startswith(prefix):
                name = name[len(prefix):]
            if not name:
                continue
            parts = Path(name).parts
            if any(p in UPLOAD_FILTER for p in parts):
                continue
            clean_path = Path(name)
            if clean_path.is_absolute() or ".." in clean_path.parts:
                continue
            target = (solution_dir / clean_path).resolve()
            if not target.is_relative_to(solution_dir.resolve()):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member.filename))

        if not (solution_dir / "solution.yaml").exists():
            raise HTTPException(status_code=400, detail="solution.yaml not found after extraction")

        # Real-parse validation: extract+exists isn't enough; reject malformed
        # YAML now and roll back rather than persist a broken solution that
        # would silently fail to appear in list/detail.
        probe = parse_solution_yaml(solution_dir, org)
        if probe is None:
            raise HTTPException(
                status_code=400,
                detail="solution.yaml failed validation (invalid YAML, oversized, or non-dict)",
            )
    except HTTPException:
        shutil.rmtree(solution_dir, ignore_errors=True)
        _restore_backup()
        raise
    except Exception:
        logger.error("Solution upload failed: %s", solution_id, exc_info=True)
        shutil.rmtree(solution_dir, ignore_errors=True)
        _restore_backup()
        raise HTTPException(status_code=500, detail="Failed to extract zip file")

    # Success: drop the backup
    if backup and backup.exists():
        shutil.rmtree(backup, ignore_errors=True)

    solution_registry.reload_solution(solution_id)
    return SolutionUploadResponse(
        id=solution_id,
        message=f"Solution {solution_id} uploaded successfully",
    )


@router.delete("/{org}/{solution_name}", status_code=204)
async def delete_solution(
    org: str,
    solution_name: str,
    _user_id: str | None = Depends(require_write_access),
):
    solution_dir = _get_solution_dir(org, solution_name)
    solution_id = f"{org}/{solution_name}"
    if not solution_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Solution not found: {solution_id}")
    shutil.rmtree(solution_dir)
    solution_registry.remove(solution_dir)


@router.get("/{org}/{solution_name}/files", response_model=FileListResponse)
async def list_solution_files(
    org: str,
    solution_name: str,
    _: str | None = Depends(optional_user_id),
):
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    solution_id = f"{org}/{solution_name}"
    s = solution_registry.get(solution_id)
    if not s:
        raise HTTPException(status_code=404, detail=f"Solution not found: {solution_id}")

    entries: list[FileEntry] = []
    for file_path in sorted(s.path.rglob("*")):
        # Skip symlinks across all read paths — a non-sensitive-named link
        # pointing to .env / credentials.json would otherwise be exposed by
        # the download endpoint (zf.write follows symlinks), and listing
        # them invites confusion. Solution packages don't need symlinks.
        if file_path.is_symlink():
            continue
        if not file_path.is_file():
            continue
        if any(part in IGNORE_DIRS for part in file_path.parts):
            continue
        if file_path.name in SENSITIVE_NAMES:
            continue
        rel = str(file_path.relative_to(s.path))
        is_binary = file_path.suffix.lower() in BINARY_EXTENSIONS
        entries.append(FileEntry(path=rel, size=file_path.stat().st_size, is_binary=is_binary))
    return FileListResponse(files=entries)


@router.get("/{org}/{solution_name}/files/{file_path:path}", response_model=FileContentResponse)
async def get_solution_file(
    org: str,
    solution_name: str,
    file_path: str,
    _: str | None = Depends(optional_user_id),
):
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    solution_id = f"{org}/{solution_name}"
    s = solution_registry.get(solution_id)
    if not s:
        raise HTTPException(status_code=404, detail=f"Solution not found: {solution_id}")

    target = (s.path / file_path).resolve()
    s_resolved = s.path.resolve()
    if not target.is_relative_to(s_resolved):
        raise HTTPException(status_code=403, detail="Access denied")
    # Apply the same hidden-dir filter the list / download paths use —
    # otherwise a caller could guess `.git/config`, `.venv/...`, etc. and
    # read them directly even though they're hidden everywhere else.
    rel_parts = target.relative_to(s_resolved).parts
    if any(part in IGNORE_DIRS for part in rel_parts):
        raise HTTPException(status_code=404, detail=f"File not found: {file_path}")
    # Same sensitive-name exclusion the listing applies. Otherwise listing
    # hides them but a direct GET still returns the content.
    if target.name in SENSITIVE_NAMES:
        raise HTTPException(status_code=404, detail=f"File not found: {file_path}")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {file_path}")

    suffix = target.suffix.lower()
    if suffix in BINARY_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Binary file cannot be displayed")

    file_size = target.stat().st_size
    if file_size > settings.max_file_read_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File too large ({file_size} bytes)",
        )

    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File is not valid UTF-8 text")

    language = EXTENSION_LANGUAGE_MAP.get(suffix, "text")
    return FileContentResponse(path=file_path, content=content, language=language)


@router.get("/{org}/{solution_name}/download")
async def download_solution(
    org: str,
    solution_name: str,
    _: str | None = Depends(optional_user_id),
):
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    solution_id = f"{org}/{solution_name}"
    s = solution_registry.get(solution_id)
    if not s:
        raise HTTPException(status_code=404, detail=f"Solution not found: {solution_id}")

    def generate_zip():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for file_path in sorted(s.path.rglob("*")):
                # Symlinks are skipped because zf.write follows them — a
                # link with a non-sensitive name (e.g. `hello.txt -> .env`)
                # would slip past the DOWNLOAD_EXCLUDE_NAMES filter and end
                # up archived under the symlink's name. Downloads are public,
                # so the bypass is exploitable.
                if file_path.is_symlink():
                    continue
                if not file_path.is_file():
                    continue
                if any(part in DOWNLOAD_EXCLUDE_DIRS for part in file_path.parts):
                    continue
                if file_path.name in DOWNLOAD_EXCLUDE_NAMES:
                    continue
                rel = file_path.relative_to(s.path).as_posix()
                arcname = f"{solution_name}/{rel}"
                zf.write(file_path, arcname)
        buf.seek(0)
        yield from iter(lambda: buf.read(8192), b"")

    return StreamingResponse(
        generate_zip(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(solution_id)}.zip"},
    )
