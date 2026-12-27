from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://querygate:querygate@localhost:5432/querygate"
    redis_url: str = "redis://localhost:6379/0"
    ingest_queue_key: str = "querygate:ingest:queue"

    jwt_secret: str = "dev-insecure-secret-change-in-production-32chars"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    retrieval_candidate_k: int = 20
    retrieval_rrf_k: int = 60
    retrieval_top_k: int = 5
    chunk_target_tokens: int = 360
    chunk_max_tokens: int = 400
    chunk_overlap_tokens: int = 40


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
