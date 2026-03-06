from pathlib import Path

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = {"env_prefix": "SKILL_REGISTRY_", "env_file": ".env", "env_file_encoding": "utf-8"}

    skill_paths: list[str] = ["./data/skills"]
    port: int = 8000
    host: str = "0.0.0.0"

    # Embedding provider: "local", "openai", or "none"
    embedding_provider: str = "none"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    openai_api_key: str = ""
    openai_base_url: str = ""
    openai_embedding_model: str = "text-embedding-3-small"

    # Search weights
    bm25_weight: float = 0.4
    embedding_weight: float = 0.6

    # Similarity threshold for release check (0 to disable)
    similarity_threshold: float = 0.9

    # Watcher
    use_polling: bool = False
    debounce_ms: int = 500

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
                raise ValueError(f"Path does not exist: {p}")
            if p.name != "skills":
                raise ValueError(f"Path must point to a 'skills' directory, got: {p}")
            org_name = p.parent.name
            if org_name in result:
                raise ValueError(
                    f"Duplicate organization name '{org_name}': {result[org_name]} and {p}"
                )
            result[org_name] = p
        return result


settings = Settings()
