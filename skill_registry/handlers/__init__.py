"""Handler registry – central lookup for all resource type handlers."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .base import ResourceHandler

# ---------------------------------------------------------------------------
# Registry storage
# ---------------------------------------------------------------------------

_REGISTRY: dict[tuple[str, str, str | None], ResourceHandler] = {}


def register_handler(handler: ResourceHandler) -> ResourceHandler:
    """Register a handler instance.  Call at module level after instantiation."""
    key = (handler.type_key, handler.subtype, handler.driver)
    _REGISTRY[key] = handler
    return handler


def get_handler(type_key: str, subtype: str, driver: str | None = None) -> ResourceHandler:
    """Look up a handler by identity.  Falls back to ``driver=None``."""
    handler = _REGISTRY.get((type_key, subtype, driver))
    if handler is None and driver is not None:
        handler = _REGISTRY.get((type_key, subtype, None))
    if handler is None:
        raise ValueError(
            f"No handler registered for type={type_key!r} subtype={subtype!r} driver={driver!r}"
        )
    return handler


def list_handlers() -> list[ResourceHandler]:
    """Return all registered handlers."""
    return list(_REGISTRY.values())


def list_handlers_by_type(type_key: str) -> list[ResourceHandler]:
    """Return handlers filtered by *type_key*."""
    return [h for h in _REGISTRY.values() if h.type_key == type_key]


# ---------------------------------------------------------------------------
# Auto-discover: import handler modules to trigger registration
# ---------------------------------------------------------------------------

def _auto_discover() -> None:
    from .datasource import mysql, postgresql, s3  # noqa: F401
    from .datasource import redis, mongodb, clickhouse, doris, hive, elasticsearch  # noqa: F401
    from .datasource import ftp, hdfs, local  # noqa: F401
    from .datasource import imap, pop3  # noqa: F401
    from .datasource import kafka, rabbitmq, rocketmq  # noqa: F401
    from .tool import mcp, openapi  # noqa: F401
    from .knowledgebase import dify  # noqa: F401
    from .agent import dify as agent_dify  # noqa: F401
    from .scenario import default  # noqa: F401


_auto_discover()
