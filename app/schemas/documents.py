import uuid
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: str
    title: str
    source_filename: str
    content_hash: str
    allowed_roles: list[str]
    status: str
    created_at: datetime


class DocumentDetailOut(DocumentOut):
    chunk_count: int


class IngestResponse(BaseModel):
    job_id: str
    status: str
    content_hash: str
    workspace_id: str
    message: str


class IngestJobStatusOut(BaseModel):
    job_id: str
    status: str
    workspace_id: str | None = None
    document_id: str | None = None
    chunks_created: int | None = None
    deduplicated: bool | None = None
    error: str | None = None


class IngestTextRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    source_filename: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1)
    allowed_roles: list[str] = Field(default_factory=lambda: ["public_employee", "engineer", "admin"])
