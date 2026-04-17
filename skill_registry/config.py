import json
import logging
from pathlib import Path
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode

logger = logging.getLogger(__name__)
DEFAULT_JWT_SECRET = "skill-registry-dev-secret"
MIN_JWT_SECRET_LENGTH = 32
# Product-level contract between blade-agent and skill-registry. Both sides
# default to this audience so a clean deployment works without any env config.
# Override via SKILL_REGISTRY_OIDC_RESOURCE_AUDIENCE if a different value is
# needed (e.g. different API gateway prefix).
DEFAULT_OIDC_RESOURCE_AUDIENCE = "https://blade-hq.internal/api"


class Settings(BaseSettings):
    model_config = {"env_prefix": "SKILL_REGISTRY_", "env_file": ".env", "env_file_encoding": "utf-8"}

    skill_paths: list[str] = ["./data/skills"]
    # Root directory for per-user private skill spaces. Each user's personal
    # folder is created at `<user_skill_path>/<user_id>/skills/` on first login.
    user_skill_path: str = "./data/users"
    port: int = 8010
    host: str = "0.0.0.0"

    # Embedding provider: "local", "openai", or "none"
    embedding_provider: str = "none"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_embedding_model: str = "text-embedding-3-small"

    # Search weights (#57: validated + normalized)
    bm25_weight: float = 0.4
    embedding_weight: float = 0.6

    # Similarity threshold for release check (0 to disable)
    similarity_threshold: float = 0.9

    # #63: Whether to block release when similarity check fails
    similarity_check_strict: bool = False

    # Incremental embedding update (false = full rebuild on every change)
    incremental_embedding: bool = True

    # Watcher
    use_polling: bool = False
    debounce_ms: int = 500

    # #65: CORS origins (configurable)
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # Auth
    jwt_secret: str = DEFAULT_JWT_SECRET
    auth_db_path: str = "./data/auth.db"
    oidc_issuer_url: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    # Product-level audience contract with blade-agent. Hardcoded default so
    # a clean deployment works without env config. Set this env var only if the
    # audience value needs to differ from DEFAULT_OIDC_RESOURCE_AUDIENCE.
    oidc_allowed_audiences: list[str] | str = [DEFAULT_OIDC_RESOURCE_AUDIENCE]
    # The `resource` parameter passed to Casdoor during OAuth authorize, which
    # determines the `aud` claim in the resulting token. Must match the
    # audience whitelist above.
    oidc_resource_audience: str = DEFAULT_OIDC_RESOURCE_AUDIENCE
    oidc_jwks_cache_ttl_seconds: int = 300
    oauth_allowed_redirect_origins: Annotated[list[str], NoDecode] = []
    oauth_callback_base_url: str = ""
    oauth_tls_verify: bool = True

    # #31/#46: Upload limits
    max_upload_bytes: int = 50 * 1024 * 1024  # 50 MB
    max_zip_files: int = 500
    max_zip_uncompressed_bytes: int = 200 * 1024 * 1024  # 200 MB

    # #49/#50: Read limits
    max_file_read_bytes: int = 2 * 1024 * 1024  # 2 MB
    max_skill_md_bytes: int = 1 * 1024 * 1024  # 1 MB

    # Tool registry
    db_path: str = "./data/tool_registry.db"
    health_check_interval: int = 300
    health_check_timeout: int = 10
    health_check_log_retain: int = 100

    # #70: Field validation
    @field_validator("bm25_weight", "embedding_weight")
    @classmethod
    def _validate_weights(cls, v: float) -> float:
        if v < 0:
            raise ValueError("Weight must be non-negative")
        return v

    @field_validator("similarity_threshold")
    @classmethod
    def _validate_threshold(cls, v: float) -> float:
        if v < 0 or v > 1:
            raise ValueError("Similarity threshold must be between 0 and 1")
        return v

    @field_validator("debounce_ms")
    @classmethod
    def _validate_debounce(cls, v: int) -> int:
        if v < 0:
            raise ValueError("debounce_ms must be non-negative")
        return v

    @field_validator("cors_origins", "oauth_allowed_redirect_origins", mode="before")
    @classmethod
    def _parse_origin_lists(cls, value):
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).rstrip("/") for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("Origin list JSON must decode to a list")
                return [str(item).rstrip("/") for item in parsed if str(item).strip()]
            return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
        return value

    @field_validator("oidc_allowed_audiences", mode="before")
    @classmethod
    def _parse_oidc_audiences(cls, value):
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("OIDC audience JSON must decode to a list")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        return value

    @field_validator(
        "health_check_interval",
        "health_check_timeout",
        "health_check_log_retain",
        "oidc_jwks_cache_ttl_seconds",
    )
    @classmethod
    def _validate_positive_ints(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("Value must be positive")
        return v

    def oidc_enabled(self) -> bool:
        return bool(
            self.oidc_issuer_url.strip()
            and self.oidc_client_id.strip()
            and self.oidc_client_secret.strip()
        )

    def _oidc_field_values(self) -> dict[str, bool]:
        return {
            "SKILL_REGISTRY_OIDC_ISSUER_URL": bool(self.oidc_issuer_url.strip()),
            "SKILL_REGISTRY_OIDC_CLIENT_ID": bool(self.oidc_client_id.strip()),
            "SKILL_REGISTRY_OIDC_CLIENT_SECRET": bool(self.oidc_client_secret.strip()),
            "SKILL_REGISTRY_OIDC_ALLOWED_AUDIENCES": bool(self.oidc_allowed_audiences),
        }

    def resolved_skill_paths(self) -> list[Path]:
        return [Path(p).resolve() for p in self.skill_paths]

    def validate_skill_paths(self) -> dict[str, Path]:
        """Validate paths and return {org_name: skills_dir} mapping.

        Each path must end with a 'skills' directory.
        The parent directory name is the org name, which must be unique.
        """
        result: dict[str, Path] = {}
        for p in self.resolved_skill_paths():
            if not p.exists():
                logger.error("Skill path does not exist: %s", p)
                raise ValueError(f"Path does not exist: {p}")
            if p.name != "skills":
                logger.error("Skill path must end with 'skills': %s", p)
                raise ValueError(f"Path must point to a 'skills' directory, got: {p}")
            org_name = p.parent.name
            if org_name in result:
                logger.error("Duplicate org name '%s': %s and %s", org_name, result[org_name], p)
                raise ValueError(
                    f"Duplicate organization name '{org_name}': {result[org_name]} and {p}"
                )
            result[org_name] = p
        return result

    def normalized_weights(self) -> tuple[float, float]:
        """Return (bm25_weight, embedding_weight) normalized to sum to 1."""
        total = self.bm25_weight + self.embedding_weight
        if total <= 0:
            return 0.5, 0.5
        return self.bm25_weight / total, self.embedding_weight / total

    def validate_auth_security(self, oauth_providers: list[str]) -> None:
        oidc_fields = self._oidc_field_values()
        configured_fields = [name for name, enabled in oidc_fields.items() if enabled]
        if configured_fields and len(configured_fields) != len(oidc_fields):
            missing_fields = [name for name, enabled in oidc_fields.items() if not enabled]
            raise ValueError(
                "Incomplete OIDC configuration; missing: " + ", ".join(sorted(missing_fields))
            )
        if not oauth_providers:
            return
        if not self.oidc_allowed_audiences:
            raise ValueError(
                "SKILL_REGISTRY_OIDC_ALLOWED_AUDIENCES must be configured when OIDC is enabled"
            )
        if self.jwt_secret == DEFAULT_JWT_SECRET:
            raise ValueError(
                "SKILL_REGISTRY_JWT_SECRET must be explicitly set when OAuth providers are enabled"
            )
        if len(self.jwt_secret) < MIN_JWT_SECRET_LENGTH:
            raise ValueError(
                f"SKILL_REGISTRY_JWT_SECRET must be at least {MIN_JWT_SECRET_LENGTH} characters when OAuth providers are enabled"
            )


settings = Settings()
