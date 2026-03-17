from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Query

from ..models import (
    McpEndpoint,
    McpEndpointListResponse,
    McpLogEntry,
    McpLogListResponse,
)

router = APIRouter(prefix="/mcp", tags=["mcp"])

_mcp_registry = None


def set_mcp_registry(mcp_registry) -> None:
    global _mcp_registry
    _mcp_registry = mcp_registry


def _require_mcp_registry():
    if _mcp_registry is None:
        raise HTTPException(status_code=503, detail="MCP registry is not initialized")
    return _mcp_registry


@router.get("/endpoints", response_model=McpEndpointListResponse)
async def get_mcp_endpoints():
    mcp_registry = _require_mcp_registry()
    endpoints = [McpEndpoint(**asdict(endpoint)) for endpoint in mcp_registry.get_endpoints()]
    return McpEndpointListResponse(endpoints=endpoints)


@router.get("/logs", response_model=McpLogListResponse)
async def get_mcp_logs(
    skill_id: str | None = Query(None),
    limit: int = Query(50, ge=1, le=100),
):
    mcp_registry = _require_mcp_registry()
    logs = [McpLogEntry(**entry) for entry in mcp_registry.get_logs(skill_id=skill_id, limit=limit)]
    return McpLogListResponse(logs=logs)
