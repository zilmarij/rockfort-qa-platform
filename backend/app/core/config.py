from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (see .env.example)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Rockfort QA Platform"
    database_url: str = "postgresql+psycopg://qa:qa@localhost:5432/qa"

    jwt_secret: str = "dev-only-insecure-secret-change-me-in-env-0123456789"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 8

    cors_origins: list[str] = ["http://localhost:5173"]

    # --- AI providers ---
    gemini_api_key: str | None = None
    # "gemini" for real embeddings; "local" = deterministic hashing embedder (tests / offline demo, lexical only)
    embedding_provider: str = "gemini"
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768
    ai_request_timeout_s: float = 30.0
    ai_max_retries: int = 4

    # --- Vector store ---
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection_prefix: str = "kb_chunks"


@lru_cache
def get_settings() -> Settings:
    return Settings()
