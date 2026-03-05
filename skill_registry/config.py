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

    # Watcher
    use_polling: bool = False
    debounce_ms: int = 500

    def resolved_skill_paths(self) -> list[Path]:
        return [Path(p).resolve() for p in self.skill_paths]


settings = Settings()
