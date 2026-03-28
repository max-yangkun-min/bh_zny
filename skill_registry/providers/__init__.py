from __future__ import annotations

from .base import BaseProvider, DiscoveredTool
from .dify import DifyProvider
from .mcp import MCPProvider
from .n8n import N8nProvider
from .openapi import OpenAPIProvider


def get_provider(provider_type: str) -> BaseProvider:
    if provider_type == "mcp":
        return MCPProvider()
    if provider_type == "n8n":
        return N8nProvider()
    if provider_type == "openapi":
        return OpenAPIProvider()
    if provider_type == "dify":
        return DifyProvider()
    raise ValueError(f"Unsupported provider type: {provider_type}")


__all__ = [
    "BaseProvider",
    "DifyProvider",
    "DiscoveredTool",
    "MCPProvider",
    "N8nProvider",
    "OpenAPIProvider",
    "get_provider",
]
