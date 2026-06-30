"""本地模式 skills 路由——路径与 Gitea 版一致，前端透明切换。

约束：无鉴权（直接暴露 fs 操作），无版本/release/diff/fork/star/category。
"""

from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile

from ...models import (
    FileContentResponse,
    FileListResponse,
    SearchResponse,
    SearchResult,
    SkillDetail,
    SkillListResponse,
    UploadResponse,
)
from .. import LOCAL_ORG, LOCAL_ORG_DISPLAY
from ..scanner import get_local_scanner, is_safe_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skills", tags=["skills"])

_MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def _check_org(org: str) -> None:
    """本地模式只有一个伪 org `local`——其它名字一律 404。"""
    if org != LOCAL_ORG:
        raise HTTPException(status_code=404, detail=f"Org not found: {org}")


def _check_id(value: str, name: str) -> None:
    if not is_safe_id(value or ""):
        raise HTTPException(status_code=400, detail=f"Invalid {name}")


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/orgs")
async def list_orgs() -> dict:
    return {
        "orgs": [LOCAL_ORG],
        "org_options": [
            {
                "id": LOCAL_ORG,
                "display_name": LOCAL_ORG_DISPLAY,
                "kind": "org",
                "is_mine": False,
                "can_author": True,
            }
        ],
    }


@router.get("/categories")
async def list_categories() -> dict:
    # 本地模式无 category——返回空让前端"分类"行隐藏
    return {"categories": []}


@router.get("", response_model=SkillListResponse)
async def list_skills(
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    org: str | None = Query(None),
):
    if org is not None and org != LOCAL_ORG:
        return SkillListResponse(skills=[], total=0, offset=offset, limit=limit)
    items = get_local_scanner().list_skills()
    total = len(items)
    page = items[offset : offset + limit]
    return SkillListResponse(skills=page, total=total, offset=offset, limit=limit)


@router.get("/search", response_model=SearchResponse)
async def search_skills(q: str = Query(..., min_length=1), limit: int = Query(10, ge=1, le=100)):
    """简单子串匹配——本地规模小，足够用。"""
    needle = q.strip().lower()
    items = get_local_scanner().list_skills()
    results: list[SearchResult] = []
    for s in items:
        if (
            needle in (s.display_name or "").lower()
            or needle in (s.description or "").lower()
            or needle in (s.name or "").lower()
        ):
            results.append(
                SearchResult(
                    id=s.id,
                    name=s.name,
                    display_name=s.display_name or s.name,
                    description=s.description or "",
                    score=1.0,
                    type="skill",
                    org_display_name=s.org_display_name,
                    org_is_mine=s.org_is_mine,
                    is_installed=s.is_installed,
                    is_preset=s.is_preset,
                    preinstalled=s.preinstalled,
                    uninstall_disabled=s.uninstall_disabled,
                    category=s.category,
                    install_count=s.install_count,
                    call_count=s.call_count,
                )
            )
            if len(results) >= limit:
                break
    return SearchResponse(results=results, total=len(results), query=q)


@router.post("", response_model=UploadResponse, status_code=201)
async def create_skill(
    display_name: str = Form(...),
    file: UploadFile = File(...),
    # 兼容 Gitea 版的 form 字段，但本地模式都忽略
    version: str = Form("v1"),
    org: str = Form(""),
):
    """新建 skill = 把 zip 解到 <root>/skills/<display_name>/。

    本地模式直接用 display_name 当目录名（含中文），方便用户 ls / cd 时认得；
    URL 走 encodeURIComponent。默认拒绝覆盖（同名返回 409）。
    """
    zip_bytes = await file.read()
    if len(zip_bytes) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="上传文件过大")
    skill_id = display_name.strip()
    if not is_safe_id(skill_id):
        raise HTTPException(
            status_code=400,
            detail="名字非法（不能含 / \\ : 控制字符 或 . / ..；最长 128）",
        )
    scanner = get_local_scanner()
    try:
        scanner.write_skill_from_zip(skill_id, zip_bytes, overwrite=False)
    except FileExistsError:
        raise HTTPException(
            status_code=409,
            detail=f"已存在同名 skill：{skill_id}（请改名或先删除）",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return UploadResponse(id=f"{LOCAL_ORG}/{skill_id}", version="main", message="created")


@router.get("/{org}/{skill_name}", response_model=SkillDetail)
async def get_skill(org: str, skill_name: str):
    _check_org(org)
    _check_id(skill_name, "skill_name")
    detail = get_local_scanner().get_skill_detail(skill_name)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    return detail


@router.delete("/{org}/{skill_name}", status_code=204)
async def delete_skill(org: str, skill_name: str):
    _check_org(org)
    _check_id(skill_name, "skill_name")
    if not get_local_scanner().delete_skill(skill_name):
        raise HTTPException(status_code=404, detail="Not found")


@router.get("/{org}/{skill_name}/files", response_model=FileListResponse)
async def list_skill_files(org: str, skill_name: str, ref: str | None = Query(None)):
    _check_org(org)
    _check_id(skill_name, "skill_name")
    res = get_local_scanner().list_skill_files(skill_name)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    return res


@router.get("/{org}/{skill_name}/files/{file_path:path}", response_model=FileContentResponse)
async def get_skill_file(
    org: str, skill_name: str, file_path: str, ref: str | None = Query(None)
):
    _check_org(org)
    _check_id(skill_name, "skill_name")
    res = get_local_scanner().read_skill_file(skill_name, file_path)
    if res is None:
        raise HTTPException(status_code=404, detail="File not found")
    return res


@router.get("/{org}/{skill_name}/download")
async def download_skill(org: str, skill_name: str, ref: str | None = Query(None)):
    _check_org(org)
    _check_id(skill_name, "skill_name")
    blob = get_local_scanner().archive_skill(skill_name)
    if blob is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    return Response(
        content=blob,
        media_type="application/zip",
        # RFC 5987：skill_name 允许 unicode（is_safe_id），裸放进 latin-1 的 header 会
        # UnicodeEncodeError。filename* 走 UTF-8 百分号编码；CLI 不读文件名、浏览器认 filename*。
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(skill_name + '.zip')}"},
    )

