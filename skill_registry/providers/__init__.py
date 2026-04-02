from __future__ import annotations

from .base import BaseProvider, DiscoveredTool
from .mcp import MCPProvider
from .openapi import OpenAPIProvider


def get_provider(provider_type: str) -> BaseProvider:
    if provider_type == "mcp":
        return MCPProvider()
    if provider_type == "http":
        return OpenAPIProvider()
    raise ValueError(f"Unsupported provider type: {provider_type}")


__all__ = [
    "BaseProvider",
    "DiscoveredTool",
    "MCPProvider",
    "OpenAPIProvider",
    "get_provider",
]
