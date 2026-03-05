import io
import zipfile
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from ..models import SearchResponse, SkillDetail
from ..registry import registry
from ..search.engine import search_engine

router = APIRouter(prefix="/skills", tags=["skills"])


@router.get("/search", response_model=SearchResponse)
async def search_skills(q: str = Query(..., min_length=1), limit: int = Query(10, ge=1, le=100)):
    results = search_engine.search(q, top_k=limit)
    return SearchResponse(results=results, total=len(results))


@router.get("/{skill_id}", response_model=SkillDetail)
async def get_skill(skill_id: str):
    skill = registry.get(skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail=f"Skill not found: {skill_id}")
    return SkillDetail(
        id=skill.id,
        name=skill.name,
        description=skill.description,
        content=skill.content,
    )


@router.get("/{skill_id}/download")
async def download_skill(skill_id: str):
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
