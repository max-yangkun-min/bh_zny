import io
import zipfile
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from ..models import (
    FileContentResponse,
    FileEntry,
    FileListResponse,
    SearchResponse,
    SkillDetail,
    SkillListResponse,
    SkillSummary,
)
from ..registry import registry
from ..search.engine import search_engine

router = APIRouter(prefix="/skills", tags=["skills"])

IGNORE_DIRS = {"__pycache__", ".git", "node_modules", ".venv", ".tox"}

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


@router.get("", response_model=SkillListResponse)
async def list_skills():
    skills = registry.all_skills()
    summaries = [
        SkillSummary(id=s.id, name=s.name, description=s.description)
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
    return SkillDetail(
        id=skill.id,
        name=skill.name,
        description=skill.description,
        content=skill.content,
    )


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
