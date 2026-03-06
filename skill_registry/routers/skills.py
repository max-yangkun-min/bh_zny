import io
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse

from ..metadata import (
    load_metadata,
    resolve_active_version,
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

router = APIRouter(prefix="/skills", tags=["skills"])

IGNORE_DIRS = {"__pycache__", ".git", "node_modules", ".venv", ".tox"}
UPLOAD_FILTER = {"metadata.json", ".git"}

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


def _get_skill_dir(org: str, skill_name: str) -> Path:
    """Resolve the skill root directory from org and skill_name."""
    skill_id = f"{org}/{skill_name}"
    skills_path = registry._org_map.get(org)
    if not skills_path:
        raise HTTPException(status_code=404, detail=f"Organization not found: {org}")
    return skills_path / skill_name


@router.get("/orgs")
async def list_orgs():
    return {"orgs": sorted(registry._org_map.keys())}


@router.get("", response_model=SkillListResponse)
async def list_skills():
    skills = registry.all_skills()
    summaries = [
        SkillSummary(id=s.id, name=s.name, description=s.description, created_at=s.created_at)
        for s in skills
    ]
    return SkillListResponse(skills=summaries, total=len(summaries))


@router.get("/search", response_model=SearchResponse)
async def search_skills(q: str = Query(..., min_length=1), limit: int = Query(10, ge=1, le=100)):
    results = search_engine.search(q, top_k=limit)
    return SearchResponse(results=results, total=len(results))


@router.get("/{org}/{skill_name}", response_model=SkillDetail)
async def get_skill(org: str, skill_name: str):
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
async def upload_version(org: str, skill_name: str, version: str, file: UploadFile, changelog: str = Form("")):
    skill_dir = _get_skill_dir(org, skill_name)
    skill_id = f"{org}/{skill_name}"
    version_dir = skill_dir / "versions" / version

    if version_dir.exists():
        raise HTTPException(status_code=409, detail=f"Version {version} already exists")

    # Read and extract zip
    content = await file.read()
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="Invalid zip file")

    # Find SKILL.md in the zip (may be at root or inside a single top-level dir)
    names = zf.namelist()
    has_skill_md = any(
        n == "SKILL.md" or n.endswith("/SKILL.md")
        for n in names
    )
    if not has_skill_md:
        raise HTTPException(status_code=400, detail="Zip must contain a SKILL.md file")

    # Determine if all files share a common top-level directory prefix
    prefix = ""
    top_dirs = {n.split("/")[0] for n in names if "/" in n}
    top_files = {n for n in names if "/" not in n and n}
    if len(top_dirs) == 1 and not top_files:
        prefix = top_dirs.pop() + "/"

    # Extract files
    version_dir.mkdir(parents=True, exist_ok=True)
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
        target = version_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(zf.read(member.filename))

    # Verify SKILL.md was extracted
    if not (version_dir / "SKILL.md").exists():
        # Clean up
        import shutil
        shutil.rmtree(version_dir)
        raise HTTPException(status_code=400, detail="SKILL.md not found after extraction")

    # Update metadata
    meta = load_metadata(skill_dir)
    now = datetime.now(timezone.utc).isoformat()
    meta.versions.append(VersionInfo(version=version, created_at=now, changelog=changelog or None))
    meta.latest = version
    save_metadata(skill_dir, meta)

    # Reload skill if this version is the new active version
    registry.reload_skill(skill_id)

    return UploadResponse(id=skill_id, version=version, message=f"Version {version} uploaded successfully")


@router.put("/{org}/{skill_name}/release")
async def set_release(org: str, skill_name: str, body: SetReleaseRequest):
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


@router.get("/{org}/{skill_name}/files", response_model=FileListResponse)
async def list_skill_files(org: str, skill_name: str):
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
    skill_id = f"{org}/{skill_name}"
    skill = registry.get(skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    target = (skill.path / file_path).resolve()
    # Path traversal check
    if not str(target).startswith(str(skill.path.resolve())):
        raise HTTPException(status_code=403, detail="Access denied")
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {file_path}")

    suffix = target.suffix.lower()
    if suffix in BINARY_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Binary file cannot be displayed")

    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File is not valid UTF-8 text")

    language = EXTENSION_LANGUAGE_MAP.get(suffix, "text")
    return FileContentResponse(path=file_path, content=content, language=language)


@router.get("/{org}/{skill_name}/download")
async def download_skill(org: str, skill_name: str):
    skill_id = f"{org}/{skill_name}"
    skill = registry.get(skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        skill_dir = skill.path
        for file_path in sorted(skill_dir.rglob("*")):
            if file_path.is_file() and "__pycache__" not in file_path.parts:
                arcname = str(file_path.relative_to(skill_dir.parent))
                zf.write(file_path, arcname)
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(skill_id)}.zip"},
    )
