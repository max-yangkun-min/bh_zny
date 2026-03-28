from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from skill_registry.tool_models import ToolProvider


@dataclass(slots=True)
class DiscoveredTool:
    tool_key: str
    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


USER_AGENT = "BladeHub/1.0"


class BaseProvider(ABC):
    @abstractmethod
    async def discover_tools(self, provider: ToolProvider) -> list[DiscoveredTool]:
        raise NotImplementedError

    @abstractmethod
    async def health_check(self, provider: ToolProvider) -> bool:
        raise NotImplementedError
