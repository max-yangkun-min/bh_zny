"""Public, service-scoped configuration consumed by the Hub frontend."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status

from .. import public_config_service
from ..public_config_schemas import PublicConfigOut
from ..public_config_service import (
    PublicAssetAccessError,
    PublicAssetNotFoundError,
    PublicAssetUnavailableError,
)

router = APIRouter(prefix="/config", tags=["config"])


@router.get("", response_model=PublicConfigOut)
async def read_config(response: Response) -> PublicConfigOut:
    response.headers["Cache-Control"] = "no-store"
    return PublicConfigOut.model_validate(
        await public_config_service.get_public_config()
    )


@router.get("/assets/{key}")
async def proxy_config_asset(key: str, v: str | None = None) -> Response:
    try:
        asset = await public_config_service.get_public_asset(key, v)
    except PublicAssetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.code,
            headers=exc.headers,
        ) from exc
    except PublicAssetAccessError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.code,
        ) from exc
    except PublicAssetUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=exc.code,
        ) from exc

    headers = {
        "Cache-Control": asset.cache_control,
        "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
        "X-Content-Type-Options": "nosniff",
    }
    if asset.etag:
        headers["ETag"] = asset.etag
    return Response(
        content=asset.content, media_type=asset.content_type, headers=headers
    )
