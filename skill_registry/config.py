import json
import logging
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    model_config = {
        "env_prefix": "SKILL_REGISTRY_",
        "env_file": ".env",
        "env_file_encoding": "utf-8",
    }

    skill_paths: list[str] = ["./data/skills"]
    # Root directory for per-user private skill spaces. Each user's personal
    # folder is created at `<user_skill_path>/<user_id>/skills/` on first login.
    user_skill_path: str = "./data/users"

    # Solution: a higher-level "workbench" packaging unit (one solution.yaml +
    # N roles + bundled builtin skills). Storage is flat — no versions/ layer:
    #   <solution_paths[i]>/<solution-id>/solution.yaml
    # Each path must end with "solutions"; its parent directory name is the
    # org id. Pass multiple entries (JSON array env / repeated CLI flag) to
    # mount multiple orgs.
    solution_paths: list[str] = ["./data/solutions/default/solutions"]

    # Per-solution upload limits — a single solution legitimately ships more
    # files than a single skill (multiple roles × builtin skills × init
    # scripts), so the file-count cap is raised.
    max_solution_zip_files: int = 1000
    max_solution_yaml_bytes: int = 256 * 1024  # 256 KB
    # Aggregate cap on builtin SKILL.md content embedded in a single solution
    # detail response. Each individual file is already capped by
    # `max_skill_md_bytes`, but without an aggregate budget a solution with
    # hundreds of near-max files would balloon both startup scans and the
    # detail payload. When the running total exceeds this budget, remaining
    # builtin skills come back with `content=""`; the frontend already shows
    # a "content too large — see file browser" hint in that state.
    max_solution_total_builtin_bytes: int = 4 * 1024 * 1024  # 4 MB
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
    auth_db_path: str = "./data/auth.db"
    # OAuth 配置统一由 blade-auth-client 从 YAML 读取,见
    # blade-oauth/sdk/python/docs/接入指南.md。env 变量名跟 SDK 约定保持
    # 一致(``OAUTH_CONFIG_YAML_PATH``,无 SKILL_REGISTRY_ 前缀),运维
    # bind-mount 时跨服务共用一个路径变量。``alias=`` 让 pydantic-settings
    # 直接认字面 env 名,不再套 SKILL_REGISTRY_ 前缀。
    oauth_config_yaml_path: str = Field(
        default="./configs/oauth_config.yaml",
        alias="OAUTH_CONFIG_YAML_PATH",
    )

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

    # Path to a JSON file listing which skill ids are "精选" (preinstalled,
    # auto-installed at first /api/me/skills hit) and which are locked
    # (uninstall_disabled). See skill_registry_data/skill_flags.json for the
    # canonical schema. Optional — when unset, every skill is treated as
    # non-preinstalled and uninstallable.
    skill_flags_path: str | None = None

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

    @field_validator("cors_origins", mode="before")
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

    @field_validator(
        "health_check_interval",
        "health_check_timeout",
        "health_check_log_retain",
    )
    @classmethod
    def _validate_positive_ints(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("Value must be positive")
        return v

    def auth_enabled(self) -> bool:
        return Path(self.oauth_config_yaml_path).is_file()

    def resolved_skill_paths(self) -> list[Path]:
        return [Path(p).resolve() for p in self.skill_paths]

    def resolved_solution_paths(self) -> list[Path]:
        return [Path(p).resolve() for p in self.solution_paths]

    def validate_solution_paths(self) -> dict[str, Path]:
        """Validate solution paths the same way as skill paths.

        Each path must end with a 'solutions' directory; the parent name is
        the org. MVP allows missing directories — they are auto-created so
        the first run on a fresh checkout doesn't fail.
        """
        result: dict[str, Path] = {}
        for p in self.resolved_solution_paths():
            if p.name != "solutions":
                logger.error("Solution path must end with 'solutions': %s", p)
                raise ValueError(f"Path must point to a 'solutions' directory, got: {p}")
            if not p.exists():
                logger.info("Solution path missing, creating: %s", p)
                p.mkdir(parents=True, exist_ok=True)
            org_name = p.parent.name
            if org_name in result:
                raise ValueError(
                    f"Duplicate solution org name '{org_name}': {result[org_name]} and {p}"
                )
            result[org_name] = p
        return result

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

settings = Settings()
