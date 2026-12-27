import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import enforce_workspace_access, get_current_user, require_roles
from app.core.config import get_settings
from app.db.models import Document, DocumentChunk
from app.db.session import get_db
from app.schemas.auth import CurrentUser
from app.schemas.documents import (
    DocumentDetailOut,
    DocumentOut,
    IngestJobStatusOut,
    IngestResponse,
    IngestTextRequest,
)
from app.services.ingestion import compute_content_hash, enqueue_ingestion_job
from app.services.queue import get_job_status

router = APIRouter(prefix="/documents", tags=["documents"])

VALID_ROLES = {"public_employee", "engineer", "admin"}


def _validate_roles(roles: list[str]) -> list[str]:
    cleaned = sorted({r.strip() for r in roles if r.strip()})
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one allowed_role is required",
        )
    invalid = set(cleaned) - VALID_ROLES
    if invalid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid roles: {sorted(invalid)}",
        )
    return cleaned


@router.post("/ingest", response_model=IngestResponse, status_code=status.HTTP_202_ACCEPTED)
async def ingest_file(
    file: UploadFile = File(...),
    title: Annotated[str | None, Form()] = None,
    allowed_roles: Annotated[str, Form()] = "public_employee,engineer,admin",
    workspace_id: Annotated[str | None, Form()] = None,
    user: CurrentUser = Depends(require_roles("admin")),
) -> IngestResponse:
    settings = get_settings()
    if not settings.uploads_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Document uploads are disabled in production.",
        )
    target_workspace = workspace_id or user.workspace_id
    enforce_workspace_access(target_workspace, user)

    roles = _validate_roles(allowed_roles.split(","))
    raw_bytes = await file.read()
    if len(raw_bytes) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds maximum allowed size of {settings.max_upload_bytes} bytes (1 MB)",
        )
    try:
        content = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only UTF-8 text/markdown files are supported in Phase 1",
        ) from exc

    if not content.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )

    filename = file.filename or "uploaded.md"
    doc_title = (title or filename).strip()
    content_hash = compute_content_hash(content)

    job_id = await enqueue_ingestion_job(
        workspace_id=target_workspace,
        title=doc_title,
        source_filename=filename,
        content=content,
        allowed_roles=roles,
        content_hash=content_hash,
    )
    return IngestResponse(
        job_id=job_id,
        status="queued",
        content_hash=content_hash,
        workspace_id=target_workspace,
        message="Document queued for async ingestion",
    )


@router.post("/ingest-text", response_model=IngestResponse, status_code=status.HTTP_202_ACCEPTED)
async def ingest_text(
    payload: IngestTextRequest,
    user: CurrentUser = Depends(require_roles("admin")),
) -> IngestResponse:
    settings = get_settings()
    if not settings.uploads_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Document uploads are disabled in production.",
        )
    if len(payload.content.encode("utf-8")) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Text content exceeds maximum allowed size of {settings.max_upload_bytes} bytes (1 MB)",
        )
    roles = _validate_roles(payload.allowed_roles)
    content_hash = compute_content_hash(payload.content)
    job_id = await enqueue_ingestion_job(
        workspace_id=user.workspace_id,
        title=payload.title.strip(),
        source_filename=payload.source_filename.strip(),
        content=payload.content,
        allowed_roles=roles,
        content_hash=content_hash,
    )
    return IngestResponse(
        job_id=job_id,
        status="queued",
        content_hash=content_hash,
        workspace_id=user.workspace_id,
        message="Document queued for async ingestion",
    )


@router.get("/jobs/{job_id}", response_model=IngestJobStatusOut)
async def get_ingestion_job(
    job_id: str,
    user: CurrentUser = Depends(get_current_user),
) -> IngestJobStatusOut:
    data = await get_job_status(job_id)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ingestion job not found",
        )
    if data.get("workspace_id") and data["workspace_id"] != user.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-workspace job access is forbidden",
        )
    return IngestJobStatusOut(
        job_id=job_id,
        status=data.get("status", "unknown"),
        workspace_id=data.get("workspace_id"),
        document_id=data.get("document_id") or None,
        chunks_created=int(data["chunks_created"]) if data.get("chunks_created") else None,
        deduplicated=(data.get("deduplicated") == "true") if "deduplicated" in data else None,
        error=data.get("error") or None,
    )


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    workspace_id: str | None = Query(default=None),
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[DocumentOut]:
    if workspace_id is not None:
        enforce_workspace_access(workspace_id, user)

    stmt = (
        select(Document)
        .where(
            Document.workspace_id == user.workspace_id,
            Document.allowed_roles.overlap(user.roles),
        )
        .order_by(Document.created_at.desc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [DocumentOut.model_validate(doc) for doc in rows]


@router.get("/{document_id}", response_model=DocumentDetailOut)
async def get_document(
    document_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DocumentDetailOut:
    stmt = select(Document).where(Document.id == document_id)
    doc = (await db.execute(stmt)).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    enforce_workspace_access(doc.workspace_id, user)
    if not set(doc.allowed_roles).intersection(user.roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient role permissions to view this document",
        )

    chunk_count = (
        await db.execute(
            select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == doc.id)
        )
    ).scalar_one()

    return DocumentDetailOut(
        **DocumentOut.model_validate(doc).model_dump(),
        chunk_count=chunk_count,
    )
