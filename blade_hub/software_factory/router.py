"""软件工厂模板路由（gitea-native，只读）——list / detail / files / file-content / media / download。

仅 gitea 模式挂载（见 main.py）。无 org 段、单段 slug（模板都在专用 org 下，内部映射到
`template--<slug>` repo）。读取用 admin token，所有用户只读可见 + 可下载，不涉及组织/权限。
"""

from __future__ import annotations

import logging
from urllib.parse import quote

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response

from ..config import settings
from ..local.scanner import is_safe_id
from ..models import FileContentResponse, FileListResponse
from . import gitea_reader
from .models import TemplateDetail, TemplateListResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/software-factory", tags=["software-factory"])


def _check_slug(slug: str) -> None:
    if not is_safe_id(slug or ""):
        raise HTTPException(status_code=400, detail="Invalid template slug")


@router.get("", response_model=TemplateListResponse)
async def list_templates(
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
):
    items = await gitea_reader.list_templates()
    total = len(items)
    page = items[offset : offset + limit]
    return TemplateListResponse(templates=page, total=total, offset=offset, limit=limit)


@router.get("/{slug}", response_model=TemplateDetail)
async def get_template(slug: str):
    _check_slug(slug)
    detail = await gitea_reader.get_detail(slug)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Template not found: {slug}")
    return detail


@router.get("/{slug}/files", response_model=FileListResponse)
async def list_template_files(slug: str):
    _check_slug(slug)
    res = await gitea_reader.list_files(slug)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Template not found: {slug}")
    return res


@router.get("/{slug}/files/{file_path:path}", response_model=FileContentResponse)
async def get_template_file(slug: str, file_path: str):
    _check_slug(slug)
    res = await gitea_reader.read_file(slug, file_path)
    if res is None:
        raise HTTPException(status_code=404, detail="File not found")
    return res


@router.get("/{slug}/media/{media_path:path}")
async def get_template_media(slug: str, media_path: str, request: Request):
    """流式返回素材（封面/截图/视频）——从 gitea `/media/` 端点透传，带 Range（视频可拖动）。"""
    _check_slug(slug)
    target = await gitea_reader.media_target(slug, media_path)
    if target is None:
        raise HTTPException(status_code=404, detail="Media not found")
    url, token = target
    headers = {"Authorization": f"token {token}"}
    rng = request.headers.get("range")
    if rng:
        headers["Range"] = rng
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=settings.gitea_http_timeout) as h:
            upstream = await h.get(url, headers=headers)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Media fetch failed")
    if upstream.status_code not in (200, 206):
        raise HTTPException(status_code=404, detail="Media not found")
    passthru = {"X-Content-Type-Options": "nosniff"}
    for k in ("content-range", "accept-ranges"):
        if k in upstream.headers:
            passthru[k] = upstream.headers[k]
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type"),
        headers=passthru,
    )


@router.get("/{slug}/download")
async def download_template(slug: str):
    _check_slug(slug)
    blob = await gitea_reader.archive(slug)
    if blob is None:
        raise HTTPException(status_code=404, detail=f"Template not found: {slug}")
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(slug + '.zip')}"},
    )
