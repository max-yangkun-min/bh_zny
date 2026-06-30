"""本地模式 solutions 路由——和 Gitea 版同 path/同 shape，前端无感切换。"""

from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile

from ...models import FileContentResponse, FileListResponse
from ...solutions.models import (
    SolutionDetail,
    SolutionListResponse,
    SolutionUploadResponse,
)
from .. import LOCAL_ORG, LOCAL_ORG_DISPLAY
from ..scanner import get_local_scanner, is_safe_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/solutions", tags=["solutions"])

_MAX_UPLOAD_BYTES = 100 * 1024 * 1024


def _check_org(org: str) -> None:
    if org != LOCAL_ORG:
        raise HTTPException(status_code=404, detail=f"Org not found: {org}")


def _check_id(value: str, name: str) -> None:
    if not is_safe_id(value or ""):
        raise HTTPException(status_code=400, detail=f"Invalid {name}")


@router.get("/orgs")
async def list_solution_orgs() -> dict:
    return {
        "orgs": [LOCAL_ORG],
        "org_options": [{"id": LOCAL_ORG, "display_name": LOCAL_ORG_DISPLAY}],
    }


@router.get("", response_model=SolutionListResponse)
async def list_solutions(
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    org: str | None = Query(None),
):
    if org is not None and org != LOCAL_ORG:
        return SolutionListResponse(solutions=[], total=0, offset=offset, limit=limit)
    items = get_local_scanner().list_solutions()
    total = len(items)
    page = items[offset : offset + limit]
    return SolutionListResponse(solutions=page, total=total, offset=offset, limit=limit)


@router.get("/{org}/{solution_name}", response_model=SolutionDetail)
async def get_solution(org: str, solution_name: str):
    _check_org(org)
    _check_id(solution_name, "solution_name")
    detail = get_local_scanner().get_solution_detail(solution_name)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    return detail


@router.post("/{org}/{solution_name}", response_model=SolutionUploadResponse, status_code=201)
async def upload_solution(
    org: str, solution_name: str,
    file: UploadFile = File(...),
    overwrite: bool = Query(False),
):
    _check_org(org)
    _check_id(solution_name, "solution_name")
    zip_bytes = await file.read()
    if len(zip_bytes) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="上传文件过大")
    scanner = get_local_scanner()
    try:
        scanner.write_solution_from_zip(solution_name, zip_bytes, overwrite=overwrite)
    except FileExistsError:
        raise HTTPException(status_code=409, detail=f"{LOCAL_ORG}/{solution_name} 已存在；带 overwrite=true 覆盖")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return SolutionUploadResponse(id=f"{LOCAL_ORG}/{solution_name}", message="created")


@router.delete("/{org}/{solution_name}", status_code=204)
async def delete_solution(org: str, solution_name: str):
    _check_org(org)
    _check_id(solution_name, "solution_name")
    if not get_local_scanner().delete_solution(solution_name):
        raise HTTPException(status_code=404, detail="Not found")


@router.get("/{org}/{solution_name}/files", response_model=FileListResponse)
async def list_solution_files(org: str, solution_name: str):
    _check_org(org)
    _check_id(solution_name, "solution_name")
    res = get_local_scanner().list_solution_files(solution_name)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    return res


@router.get("/{org}/{solution_name}/files/{file_path:path}", response_model=FileContentResponse)
async def get_solution_file(org: str, solution_name: str, file_path: str):
    _check_org(org)
    _check_id(solution_name, "solution_name")
    res = get_local_scanner().read_solution_file(solution_name, file_path)
    if res is None:
        raise HTTPException(status_code=404, detail="File not found")
    return res


@router.get("/{org}/{solution_name}/download")
async def download_solution(org: str, solution_name: str):
    _check_org(org)
    _check_id(solution_name, "solution_name")
    blob = get_local_scanner().archive_solution(solution_name)
    if blob is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    return Response(
        content=blob,
        media_type="application/zip",
        # RFC 5987：solution_name 允许 unicode，裸放进 latin-1 header 会 UnicodeEncodeError。
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(solution_name + '.zip')}"},
    )
