from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from .providers import DiscoveredTool, get_provider
from .providers.openapi import OpenAPIProvider
from .search.document import SearchDocument, tool_document_id, tool_to_document
from .search.engine import search_engine
from .tool_models import HealthCheckLog, Tool, ToolProvider, utcnow_iso
from .tool_schemas import RegisterProviderRequest, UpdateProviderRequest

logger = logging.getLogger(__name__)

_OPENAPI_SUFFIXES = ("/openapi.json", "/openapi.yaml", "/openapi.yml")


def normalize_url(url: str, provider_type: str) -> str:
    normalized = _normalize_standard_url(url)
    if provider_type == "http":
        parsed = urlsplit(normalized)
        path_lower = parsed.path.lower()
        for suffix in _OPENAPI_SUFFIXES:
            if path_lower.endswith(suffix):
                new_path = parsed.path[: -len(suffix)] or "/"
                return urlunsplit((parsed.scheme, parsed.netloc, new_path.rstrip("/"), parsed.query, ""))
    return normalized


async def register_provider(
    request: RegisterProviderRequest,
    session,
) -> ToolProvider:
    normalized_url = normalize_url(request.url, request.provider_type)
    config_json, secrets_json = _build_provider_payload(request)

    existing = await _get_provider_by_unique_key(request.provider_type, normalized_url, session)
    is_new = existing is None
    provider = existing or ToolProvider(
        provider_type=request.provider_type,
        normalized_url=normalized_url,
    )

    provider.name = request.name
    provider.description = request.description
    provider.config_json = json.dumps(config_json)
    provider.secrets_json = json.dumps(secrets_json)
    provider.tags = ",".join(request.tags)
    provider.updated_at = utcnow_iso()
    if request.provider_type != "http":
        provider.openapi_spec_cache = None

    if is_new:
        session.add(provider)

    try:
        await session.commit()
    except Exception:
        # Handle race condition: another request may have inserted the same provider
        await session.rollback()
        existing = await _get_provider_by_unique_key(request.provider_type, normalized_url, session)
        if existing is None:
            raise
        provider = existing
        provider.name = request.name
        provider.description = request.description
        provider.config_json = json.dumps(config_json)
        provider.secrets_json = json.dumps(secrets_json)
        provider.tags = ",".join(request.tags)
        provider.updated_at = utcnow_iso()
        await session.commit()

    await session.refresh(provider)

    await _discover_and_sync_tools(provider, session)
    return provider


async def update_provider(
    provider_id: int,
    request: UpdateProviderRequest,
    session,
) -> ToolProvider:
    provider = await session.get(ToolProvider, provider_id)
    if provider is None:
        raise LookupError(f"Provider not found: {provider_id}")

    if request.name is not None:
        provider.name = request.name
    if request.description is not None:
        provider.description = request.description
    if request.tags is not None:
        provider.tags = ",".join(request.tags)

    url_changed = False
    if request.url is not None:
        new_normalized = normalize_url(request.url, provider.provider_type)
        if new_normalized != provider.normalized_url:
            provider.normalized_url = new_normalized
            url_changed = True
        # For http providers, update config with new openapi_url
        if provider.provider_type == "http":
            new_spec_url = _normalize_openapi_spec_url(request.url)
            old_config = json.loads(provider.config_json or "{}")
            if old_config.get("openapi_url") != new_spec_url:
                url_changed = True
            provider.config_json = json.dumps({"openapi_url": new_spec_url})

    if request.config is not None and not url_changed:
        # Only apply raw config if URL wasn't changed (URL change overrides config for http)
        if provider.provider_type == "mcp":
            transport = request.config.get("transport")
            if isinstance(transport, str) and transport in {"streamable_http", "sse"}:
                provider.config_json = json.dumps({"transport": transport})

    provider.updated_at = utcnow_iso()
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ValueError(f"A provider with this URL already exists") from exc
    await session.refresh(provider)

    # Re-discover tools when URL changes
    if url_changed:
        await _discover_and_sync_tools(provider, session)
        await session.refresh(provider)

    return provider


async def delete_provider(provider_id: int, session) -> None:
    provider = await session.get(ToolProvider, provider_id)
    if provider is None:
        raise LookupError(f"Provider not found: {provider_id}")
    tools = (
        await session.exec(select(Tool).where(Tool.provider_id == provider_id))
    ).all()
    doc_ids = [tool_document_id(provider_id, tool.tool_key) for tool in tools]

    await session.delete(provider)
    await session.commit()
    search_engine.remove_tools(doc_ids)


async def refresh_provider(provider_id: int, session) -> ToolProvider:
    provider = await session.get(ToolProvider, provider_id)
    if provider is None:
        raise LookupError(f"Provider not found: {provider_id}")

    await _discover_and_sync_tools(provider, session)
    return provider


async def get_provider_with_tools(provider_id: int, session) -> tuple[ToolProvider, list[Tool]]:
    provider = await session.get(ToolProvider, provider_id)
    if provider is None:
        raise LookupError(f"Provider not found: {provider_id}")

    tools = (
        await session.exec(
            select(Tool).where(Tool.provider_id == provider_id).order_by(Tool.tool_key)
        )
    ).all()
    return provider, list(tools)


async def list_providers(session) -> list[ToolProvider]:
    providers = (await session.exec(select(ToolProvider).order_by(ToolProvider.id))).all()
    return list(providers)


async def list_tool_search_documents(session) -> list[SearchDocument]:
    providers = (await session.exec(select(ToolProvider).order_by(ToolProvider.id))).all()
    documents: list[SearchDocument] = []
    for provider in providers:
        if provider.id is None:
            continue
        tools = (
            await session.exec(select(Tool).where(Tool.provider_id == provider.id).order_by(Tool.tool_key))
        ).all()
        documents.extend(tool_to_document(tool, provider) for tool in tools)
    return documents


async def update_openapi_provider_from_spec(
    provider_id: int,
    content: str,
    session,
) -> ToolProvider:
    provider = await session.get(ToolProvider, provider_id)
    if provider is None:
        raise LookupError(f"Provider not found: {provider_id}")
    if provider.provider_type != "http":
        raise ValueError("OpenAPI spec upload is only supported for http providers")

    parser = OpenAPIProvider()
    try:
        spec = parser._parse_spec(content, "")  # noqa: SLF001
        discovered = parser._parse_tools(spec)  # noqa: SLF001
    except Exception as exc:
        provider.health_status = "unhealthy"
        provider.health_message = str(exc)
        provider.last_checked_at = utcnow_iso()
        provider.updated_at = utcnow_iso()
        await _record_health_check(provider, "unhealthy", str(exc), session)
        await session.commit()
        await session.refresh(provider)
        await _refresh_provider_search_documents(provider, session)
        raise

    provider.openapi_spec_cache = content
    await _sync_discovered_tools(provider, discovered, session)
    provider.health_status = "healthy"
    provider.health_message = f"已从上传的规范文件中发现 {len(discovered)} 个工具"
    provider.last_checked_at = utcnow_iso()
    provider.updated_at = utcnow_iso()
    await _record_health_check(provider, "healthy", provider.health_message, session)
    await session.commit()
    await session.refresh(provider)
    await _refresh_provider_search_documents(provider, session)
    return provider


def _normalize_standard_url(url: str) -> str:
    raw = url.strip()
    if not raw:
        raise ValueError("url is required")

    parsed = urlsplit(raw)
    if not parsed.scheme or not parsed.hostname:
        raise ValueError("url must be an absolute HTTP(S) URL")
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("url must use http or https")

    scheme = parsed.scheme.lower()
    hostname = parsed.hostname.lower()
    port = parsed.port
    # Preserve IPv6 brackets: urlsplit strips them from .hostname
    host_part = f"[{hostname}]" if ":" in hostname else hostname
    netloc = host_part
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host_part}:{port}"

    path = parsed.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, parsed.query, ""))


async def _get_provider_by_unique_key(provider_type: str, normalized_url: str, session) -> ToolProvider | None:
    statement = select(ToolProvider).where(
        ToolProvider.provider_type == provider_type,
        ToolProvider.normalized_url == normalized_url,
    )
    return (await session.exec(statement)).first()


def _build_provider_payload(request: RegisterProviderRequest) -> tuple[dict[str, Any], dict[str, str]]:
    config = dict(request.config)
    secrets: dict[str, str] = {}

    if request.provider_type == "mcp":
        transport = config.get("transport")
        if not isinstance(transport, str) or transport not in {"streamable_http", "sse"}:
            raise ValueError("mcp config.transport must be 'streamable_http' or 'sse'")
        return {"transport": transport}, {}

    if request.provider_type == "http":
        return {"openapi_url": _normalize_openapi_spec_url(request.url)}, {}

    raise ValueError(f"Unsupported provider type: {request.provider_type}")


def _normalize_openapi_spec_url(url: str) -> str:
    normalized = _normalize_standard_url(url)
    parsed = urlsplit(normalized)
    path_lower = parsed.path.lower()
    if path_lower.endswith(("openapi.json", "openapi.yaml", "openapi.yml")):
        return normalized
    new_path = parsed.path.rstrip("/") + "/openapi.json"
    return urlunsplit((parsed.scheme, parsed.netloc, new_path, parsed.query, ""))


async def _discover_and_sync_tools(provider: ToolProvider, session) -> None:
    provider_impl = get_provider(provider.provider_type)

    try:
        discovered = await provider_impl.discover_tools(provider)
    except Exception as exc:
        message = str(exc)
        provider.health_status = "unhealthy"
        provider.health_message = message
        provider.last_checked_at = utcnow_iso()
        provider.updated_at = utcnow_iso()
        await _record_health_check(provider, "unhealthy", message, session)
        await session.commit()
        await session.refresh(provider)
        await _refresh_provider_search_documents(provider, session)
        logger.warning(
            "Tool discovery failed for provider_id=%s type=%s url=%s error=%s",
            provider.id,
            provider.provider_type,
            provider.normalized_url,
            exc,
        )
        return

    if provider.provider_type == "http":
        openapi_url = _load_json_object(provider.config_json).get("openapi_url", provider.normalized_url)
        provider.openapi_spec_cache = await _maybe_fetch_openapi_cache(str(openapi_url))

    await _sync_discovered_tools(provider, discovered, session)
    provider.health_status = "healthy"
    provider.health_message = f"已发现 {len(discovered)} 个工具"
    provider.last_checked_at = utcnow_iso()
    provider.updated_at = utcnow_iso()
    await _record_health_check(provider, "healthy", provider.health_message, session)
    await session.commit()
    await session.refresh(provider)
    await _refresh_provider_search_documents(provider, session)


async def _sync_discovered_tools(
    provider: ToolProvider,
    discovered: list[DiscoveredTool],
    session,
) -> None:
    if provider.id is None:
        raise ValueError("provider must be persisted before syncing tools")

    existing_tools = (
        await session.exec(select(Tool).where(Tool.provider_id == provider.id))
    ).all()
    existing_by_key = {tool.tool_key: tool for tool in existing_tools}
    discovered_keys: set[str] = set()

    for item in discovered:
        discovered_keys.add(item.tool_key)
        tool = existing_by_key.get(item.tool_key)
        if tool is None:
            session.add(
                Tool(
                    provider_id=provider.id,
                    tool_key=item.tool_key,
                    name=item.name,
                    description=item.description,
                    input_schema_json=json.dumps(item.input_schema),
                    extra_json=json.dumps(item.extra),
                )
            )
            continue

        tool.name = item.name
        tool.description = item.description
        tool.input_schema_json = json.dumps(item.input_schema)
        tool.extra_json = json.dumps(item.extra)
        tool.updated_at = utcnow_iso()

    for tool in existing_tools:
        if tool.tool_key not in discovered_keys:
            await session.delete(tool)


async def _record_health_check(provider: ToolProvider, status: str, message: str | None, session) -> None:
    if provider.id is None:
        return
    session.add(
        HealthCheckLog(
            provider_id=provider.id,
            status=status,
            message=message,
        )
    )


async def _maybe_fetch_openapi_cache(openapi_url: str) -> str | None:
    provider = OpenAPIProvider()
    try:
        response = await provider._get(openapi_url)  # noqa: SLF001
    except Exception:
        return None
    return response.text


def _load_json_object(value: str | dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object")
    return parsed


async def _refresh_provider_search_documents(provider: ToolProvider, session) -> None:
    if provider.id is None:
        return
    tools = (
        await session.exec(select(Tool).where(Tool.provider_id == provider.id).order_by(Tool.tool_key))
    ).all()
    search_engine.update_tools(
        [tool_to_document(tool, provider) for tool in tools],
        provider_id=provider.id,
    )
