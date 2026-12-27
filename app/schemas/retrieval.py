from typing import Literal
import uuid

from pydantic import BaseModel, Field

RetrievalMode = Literal["vector", "hybrid", "hybrid_rerank"]


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    mode: RetrievalMode = "hybrid_rerank"
    top_k: int = Field(default=5, ge=1, le=50)
    candidate_k: int = Field(default=20, ge=1, le=100)


class RetrievedChunkOut(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    workspace_id: str
    title: str
    source_filename: str
    allowed_roles: list[str]
    chunk_index: int
    content: str
    score: float
    vector_rank: int | None = None
    fts_rank: int | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None


class SearchResponse(BaseModel):
    query: str
    mode: RetrievalMode
    workspace_id: str
    roles: list[str]
    total_returned: int
    latency_ms: float
    results: list[RetrievedChunkOut]
