"""Resource handler base class and supporting types.

Every concrete resource type (MySQL datasource, MCP tool, Dify KB, etc.)
inherits from ``ResourceHandler`` and declares its config template and
actions.  The framework automatically wires up CRUD endpoints,
action dispatch, and template serving.
"""

from __future__ import annotations

import enum
import inspect
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar


# ---------------------------------------------------------------------------
# Capability enum – DEPRECATED, kept for backward compatibility
# ---------------------------------------------------------------------------

class Capability(str, enum.Enum):
    TEST_CONNECTION = "test_connection"
    DISCOVER = "discover"
    QUERY = "query"
    GET_SCHEMA = "get_schema"
    ENDPOINT_TEST = "endpoint_test"
    LIST_FILES = "list_files"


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
    secret: bool = False              # True → stored in secrets_json


# ---------------------------------------------------------------------------
# ActionDef – declarative action metadata
# ---------------------------------------------------------------------------

@dataclass
class ActionDef:
    """Describes an action that a handler supports."""
    key: str                                    # unique within handler, e.g. "test_connection"
    label: str                                  # display name, e.g. "测试连接"
    group: str = "default"                      # UI grouping, e.g. "connection", "query"
    description: str = ""                       # tooltip / help text
    params_schema: dict[str, Any] | None = None # JSON Schema for action parameters
    effects: dict[str, bool] = field(default_factory=dict)
    # Known effect keys:
    #   update_status  → update resource status + health log
    #   sync_tools     → sync discovered_tools from result.data["items"]
    #   update_extra   → persist extra dict mutations
    #   update_config  → persist config dict mutations
    dangerous: bool = False                     # frontend shows confirmation dialog


# ---------------------------------------------------------------------------
# ActionResult – unified return type for all handler actions
# ---------------------------------------------------------------------------

@dataclass
class ActionResult:
    success: bool
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    latency_ms: float | None = None
    effects: dict[str, bool] | None = None  # runtime override of ActionDef.effects


# ---------------------------------------------------------------------------
# ResourceHandler – the base class every concrete handler extends
# ---------------------------------------------------------------------------

class ResourceHandler(ABC):
    """Base class for resource type handlers.

    Subclasses **must** set the class-level identity attributes and implement
    :meth:`config_fields`.  Actions are declared via capability mixins or
    by overriding :meth:`list_actions`.
    """

    # --- Identity (subclass must set) ------------------------------------
    type_key: ClassVar[str]               # "datasource" | "tool" | "knowledgebase" | "scenario"
    subtype: ClassVar[str]                # "db" | "mcp" | "dify" | "scenario" …
    driver: ClassVar[str | None] = None   # "mysql" | "s3" | None
    display_name: ClassVar[str] = ""
    description: ClassVar[str] = ""

    # --- DEPRECATED: old capabilities set (derived from actions now) -----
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

    # --- Action system ---------------------------------------------------

    @classmethod
    def list_actions(cls) -> list[ActionDef]:
        """Return all actions this handler supports.

        Auto-collects from mixin methods named ``_*_actions``.
        Subclasses can override to add custom actions.
        """
        actions: list[ActionDef] = []
        seen_methods: set[str] = set()
        for klass in cls.__mro__:
            for attr_name in vars(klass):
                if attr_name.startswith("_") and attr_name.endswith("_actions") and attr_name not in seen_methods:
                    seen_methods.add(attr_name)
                    method = getattr(cls, attr_name, None)
                    if callable(method):
                        result = method()
                        if isinstance(result, list):
                            actions.extend(result)
        return actions

    @classmethod
    def get_action_def(cls, action_key: str) -> ActionDef | None:
        """Look up an ActionDef by key."""
        for a in cls.list_actions():
            if a.key == action_key:
                return a
        return None

    async def execute_action(
        self,
        action: str,
        config: dict,
        secrets: dict,
        extra: dict,
        params: dict[str, Any] | None = None,
    ) -> ActionResult:
        """Dispatch *action* dynamically to the matching method."""
        params = params or {}

        action_def = self.get_action_def(action)
        if action_def is None:
            raise ValueError(
                f"Unsupported action '{action}' for handler "
                f"{self.type_key}/{self.subtype}/{self.driver}"
            )

        method = getattr(self, action, None)
        if method is None or not callable(method):
            raise ValueError(
                f"Action '{action}' declared but no method found on "
                f"{self.__class__.__name__}"
            )

        # Build kwargs based on method signature
        sig = inspect.signature(method)
        kwargs: dict[str, Any] = {}
        param_names = set(sig.parameters.keys())

        if "config" in param_names:
            kwargs["config"] = config
        if "secrets" in param_names:
            kwargs["secrets"] = secrets
        if "extra" in param_names:
            kwargs["extra"] = extra
        if "params" in param_names:
            kwargs["params"] = params
        # Support direct param extraction (e.g. query(config, secrets, sql))
        if "sql" in param_names:
            kwargs["sql"] = params.get("sql", "")

        result = await method(**kwargs)

        # If method returns list (discover convention), wrap in ActionResult
        if isinstance(result, list):
            return ActionResult(
                success=True,
                message=f"Discovered {len(result)} items",
                data={"items": result},
            )

        return result

    # --- Health check (framework-only, not an exposed action) ------------

    async def health_check(self, config: dict, secrets: dict, extra: dict) -> bool:
        """Lightweight boolean health check (used by background daemon)."""
        try:
            result = await self.test_connection(config, secrets)
            return result.success
        except NotImplementedError:
            return True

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

    if provider_subtype == "http":
        parsed2 = urlsplit(normalized)
        path_lower = parsed2.path.lower()
        for suffix in _OPENAPI_SUFFIXES:
            if path_lower.endswith(suffix):
                new_path = parsed2.path[: -len(suffix)] or "/"
                return urlunsplit((parsed2.scheme, parsed2.netloc, new_path.rstrip("/"), parsed2.query, ""))

    return normalized
