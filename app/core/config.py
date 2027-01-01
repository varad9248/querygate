from functools import lru_cache
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"
    # API runtime connection (NOSUPERUSER NOBYPASSRLS role: querygate_app)
    database_url: str = "postgresql+psycopg://querygate:querygate@localhost:5432/querygate"
    # Dedicated BYPASSRLS role for ingestion worker / seeding (falls back to database_url)
    worker_database_url: str = ""
    # Dedicated owner role for Alembic migrations (falls back to database_url)
    migration_database_url: str = ""
    redis_url: str = "redis://localhost:6379/0"

    @field_validator("database_url", "worker_database_url", "migration_database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        if isinstance(value, str):
            if value.startswith("postgres://"):
                return "postgresql+psycopg://" + value[len("postgres://") :]
            if value.startswith("postgresql://") and "+psycopg" not in value:
                return "postgresql+psycopg://" + value[len("postgresql://") :]
        return value

    @property
    def effective_worker_database_url(self) -> str:
        return self.worker_database_url or self.database_url

    @property
    def effective_migration_database_url(self) -> str:
        return self.migration_database_url or self.database_url

    @property
    def is_production(self) -> bool:
        return self.env.strip().lower() == "production"

    @property
    def uploads_enabled(self) -> bool:
        return not self.is_production
    ingest_queue_key: str = "querygate:ingest:queue"

    jwt_secret: str = "dev-insecure-secret-change-in-production-32chars"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    seed_admin_password: str = ""

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    enable_reranker: bool = False
    retrieval_candidate_k: int = 20
    retrieval_rrf_k: int = 60
    retrieval_top_k: int = 5
    abstention_threshold: float = -1.6258
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    semantic_cache_enabled: bool = True
    semantic_cache_similarity_threshold: float = 0.95
    semantic_cache_ttl_seconds: int = 3600
    query_rate_limit_per_hour: int = 20
    login_rate_limit_per_15m: int = 10
    global_daily_llm_limit: int = 200
    max_upload_bytes: int = 1_048_576
    max_request_body_bytes: int = 2_097_152
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    chunk_target_tokens: int = 360
    chunk_max_tokens: int = 400
    chunk_overlap_tokens: int = 40

    def validate_production(self) -> None:
        """Fail fast on insecure defaults when ENV=production."""
        if self.env.strip().lower() != "production":
            return
        weak_secrets = {
            "",
            "dev-insecure-secret-change-in-production-32chars",
            "change-me-to-a-long-random-secret-in-production",
        }
        if self.jwt_secret in weak_secrets or len(self.jwt_secret) < 32:
            raise RuntimeError(
                "SECURITY: JWT_SECRET must be set to a random string (>= 32 chars) in production."
            )
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        if not origins or "*" in origins:
            raise RuntimeError(
                "SECURITY: CORS_ORIGINS must list explicit origins (never '*') in production."
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
