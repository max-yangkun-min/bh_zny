"""Resource handler base class and supporting types.

Every concrete resource type (MySQL datasource, MCP tool, Dify KB, etc.)
inherits from ``ResourceHandler`` and declares its config template and
capabilities.  The framework automatically wires up CRUD endpoints,
action dispatch, and template serving.
"""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar


# ---------------------------------------------------------------------------
# Capability enum – what a handler can do beyond basic CRUD
# ---------------------------------------------------------------------------

class Capability(str, enum.Enum):
    TEST_CONNECTION = "test_connection"
    DISCOVER = "discover"             # Tool discovery (MCP / OpenAPI)
    QUERY = "query"                   # Execute queries (databases)
    GET_SCHEMA = "get_schema"         # Schema introspection (databases)
    ENDPOINT_TEST = "endpoint_test"   # Per-endpoint testing (HTTP tools)
    LIST_FILES = "list_files"         # File listing (file datasources)


# ---------------------------------------------------------------------------
# Config field metadata – drives both backend validation and frontend forms
# ---------------------------------------------------------------------------

@dataclass
class ConfigField:
    key: str
    label: str
    field_type: str  # "text" | "number" | "password" | "boolean" | "select" | "textarea"
    placeholder: str = ""
    required: bool = False
    default: Any = None
    options: list[str] | None = None  # for "select" field_type
    secret: bool = False              # True → stored in secrets_json, masked in responses


# ---------------------------------------------------------------------------
# ActionResult – unified return type for all handler actions
# ---------------------------------------------------------------------------

@dataclass
class ActionResult:
    success: bool
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    latency_ms: float | None = None


# ---------------------------------------------------------------------------
# ResourceHandler – the base class every concrete handler extends
# ---------------------------------------------------------------------------

class ResourceHandler(ABC):
    """Base class for resource type handlers.

    Subclasses **must** set the class-level identity attributes and implement
    :meth:`config_fields`.  Override capability methods as needed.
    """

    # --- Identity (subclass must set) ------------------------------------
    type_key: ClassVar[str]               # "datasource" | "tool" | "knowledgebase" | "scenario"
    subtype: ClassVar[str]                # "db" | "mcp" | "dify" | "scenario" …
    driver: ClassVar[str | None] = None   # "mysql" | "s3" | None
    display_name: ClassVar[str] = ""
    description: ClassVar[str] = ""

    # --- Capabilities (subclass should override) -------------------------
    capabilities: ClassVar[set[Capability]] = set()

    # --- Config template -------------------------------------------------

    @abstractmethod
    def config_fields(self) -> list[ConfigField]:
        """Return the list of configuration fields for this handler."""
        ...

    def config_defaults(self) -> dict[str, Any]:
        """Derive default values from :meth:`config_fields`."""
        return {f.key: f.default for f in self.config_fields() if f.default is not None}

    def secret_keys(self) -> set[str]:
        """Return the set of config keys that are secrets."""
        return {f.key for f in self.config_fields() if f.secret}

    def validate_config(self, config: dict[str, Any]) -> None:
        """Validate *config* before saving.  Raise ``ValueError`` on failure."""
        for f in self.config_fields():
            if f.required and f.key not in config:
                raise ValueError(f"Missing required config field: {f.key}")

    # --- Capability implementations (override as needed) -----------------

    async def test_connection(self, config: dict, secrets: dict) -> ActionResult:
        raise NotImplementedError

    async def discover(self, config: dict, secrets: dict, extra: dict) -> list[dict]:
        """Discover child items (e.g. tools).  Return list of dicts."""
        raise NotImplementedError

    async def health_check(self, config: dict, secrets: dict, extra: dict) -> bool:
        """Lightweight boolean health check (used by background daemon)."""
        result = await self.test_connection(config, secrets)
        return result.success

    async def query(self, config: dict, secrets: dict, sql: str) -> ActionResult:
        raise NotImplementedError

    async def get_schema(self, config: dict, secrets: dict) -> ActionResult:
        raise NotImplementedError

    # --- Generic action dispatcher ----------------------------------------

    async def execute_action(
        self,
        action: str,
        config: dict,
        secrets: dict,
        extra: dict,
        params: dict[str, Any] | None = None,
    ) -> ActionResult:
        """Dispatch *action* to the appropriate capability method."""
        params = params or {}

        if action == Capability.TEST_CONNECTION and Capability.TEST_CONNECTION in self.capabilities:
            return await self.test_connection(config, secrets)

        if action == Capability.DISCOVER and Capability.DISCOVER in self.capabilities:
            items = await self.discover(config, secrets, extra)
            return ActionResult(
                success=True,
                message=f"Discovered {len(items)} items",
                data={"items": items},
            )

        if action == Capability.QUERY and Capability.QUERY in self.capabilities:
            sql = params.get("sql", "")
            if not sql:
                return ActionResult(success=False, message="Missing 'sql' parameter")
            return await self.query(config, secrets, sql)

        if action == Capability.GET_SCHEMA and Capability.GET_SCHEMA in self.capabilities:
            return await self.get_schema(config, secrets)

        # Fall through to handler-specific custom actions
        return await self.handle_custom_action(action, config, secrets, extra, params)

    async def handle_custom_action(
        self,
        action: str,
        config: dict,
        secrets: dict,
        extra: dict,
        params: dict[str, Any],
    ) -> ActionResult:
        """Override to add type-specific actions beyond the standard capabilities."""
        raise ValueError(f"Unsupported action '{action}' for handler {self.type_key}/{self.subtype}/{self.driver}")

    # --- Lifecycle hooks --------------------------------------------------

    async def on_create(self, config: dict, secrets: dict, extra: dict) -> dict:
        """Called after resource creation.  Return (possibly modified) *extra*."""
        return extra

    async def on_update(self, config: dict, secrets: dict, extra: dict, changed_fields: set[str]) -> dict:
        """Called after resource update.  Return (possibly modified) *extra*."""
        return extra

    async def on_delete(self, config: dict, secrets: dict, extra: dict) -> None:
        """Called before resource deletion."""

    # --- Representation ---------------------------------------------------

    def __repr__(self) -> str:
        driver_part = f"/{self.driver}" if self.driver else ""
        return f"<{self.__class__.__name__} {self.type_key}/{self.subtype}{driver_part}>"


# ---------------------------------------------------------------------------
# Shared utility: URL normalization for tool providers
# ---------------------------------------------------------------------------

_OPENAPI_SUFFIXES = ("/openapi.json", "/openapi.yaml", "/openapi.yml")


def normalize_provider_url(url: str, provider_subtype: str) -> str:
    """Normalize a provider URL for deduplication."""
    from urllib.parse import urlsplit, urlunsplit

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
    host_part = f"[{hostname}]" if ":" in hostname else hostname
    netloc = host_part
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{host_part}:{port}"

    path = parsed.path.rstrip("/")
    normalized = urlunsplit((scheme, netloc, path, parsed.query, ""))

    # For HTTP providers, strip OpenAPI spec suffixes
    if provider_subtype == "http":
        parsed2 = urlsplit(normalized)
        path_lower = parsed2.path.lower()
        for suffix in _OPENAPI_SUFFIXES:
            if path_lower.endswith(suffix):
                new_path = parsed2.path[: -len(suffix)] or "/"
                return urlunsplit((parsed2.scheme, parsed2.netloc, new_path.rstrip("/"), parsed2.query, ""))

    return normalized
