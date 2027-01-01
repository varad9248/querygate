from dataclasses import dataclass
import hashlib
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Document, DocumentChunk
from app.db.session import set_rls_bypass
from app.services.chunker import chunk_text
from app.services.embeddings import embed_texts
from app.services.queue import push_ingest_job, update_job_status
from app.services.semantic_cache import invalidate_workspace_cache


@dataclass(frozen=True)
class IngestionResult:
    document_id: uuid.UUID
    content_hash: str
    chunks_created: int
    deduplicated: bool


def compute_content_hash(content: str) -> str:
    """Compute SHA-256 hash over normalized UTF-8 text bytes for idempotency."""
    normalized = content.replace("\r\n", "\n").encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


async def enqueue_ingestion_job(
    *,
    workspace_id: str,
    title: str,
    source_filename: str,
    content: str,
    allowed_roles: list[str],
    content_hash: str | None = None,
) -> str:
    job_id = str(uuid.uuid4())
    digest = content_hash or compute_content_hash(content)
    payload: dict[str, Any] = {
        "workspace_id": workspace_id,
        "title": title,
        "source_filename": source_filename,
        "content": content,
        "allowed_roles": allowed_roles,
        "content_hash": digest,
    }
    await push_ingest_job(job_id, payload)
    return job_id


async def ingest_document(
    session: AsyncSession,
    *,
    workspace_id: str,
    title: str,
    source_filename: str,
    content: str,
    allowed_roles: list[str],
    content_hash: str | None = None,
) -> IngestionResult:
    """Persist a document and its tokenizer-capped, embedded chunks idempotently.

    If (workspace_id, content_hash) already exists, zero duplicate documents or
    chunks are created.
    """
    digest = content_hash or compute_content_hash(content)
    roles = sorted(set(allowed_roles))
    # Ingestion workers/seeders check workspace-wide content_hash deduplication across all roles
    await set_rls_bypass(session)

    existing_stmt = select(Document.id).where(
        Document.workspace_id == workspace_id,
        Document.content_hash == digest,
    )
    existing_id = (await session.execute(existing_stmt)).scalar_one_or_none()
    if existing_id is not None:
        return IngestionResult(
            document_id=existing_id,
            content_hash=digest,
            chunks_created=0,
            deduplicated=True,
        )

    chunks = chunk_text(content)
    if not chunks:
        raise ValueError("Document produced zero chunks after tokenization")

    embeddings = embed_texts([c.content for c in chunks])

    # DB-level atomic insert prevents race-condition duplicates across concurrent workers
    insert_doc_stmt = (
        pg_insert(Document)
        .values(
            workspace_id=workspace_id,
            title=title,
            source_filename=source_filename,
            content_hash=digest,
            allowed_roles=roles,
            raw_content=content,
            status="ready",
        )
        .on_conflict_do_nothing(constraint="uq_documents_workspace_content_hash")
        .returning(Document.id)
    )
    inserted_id = (await session.execute(insert_doc_stmt)).scalar_one_or_none()

    if inserted_id is None:
        # Lost a concurrent race — return the winning document ID with zero duplicates
        existing_id = (await session.execute(existing_stmt)).scalar_one()
        await session.rollback()
        return IngestionResult(
            document_id=existing_id,
            content_hash=digest,
            chunks_created=0,
            deduplicated=True,
        )

    chunk_rows = [
        DocumentChunk(
            document_id=inserted_id,
            workspace_id=workspace_id,
            allowed_roles=roles,
            chunk_index=chunk.index,
            content=chunk.content,
            token_count=chunk.token_count,
            embedding=vector,
        )
        for chunk, vector in zip(chunks, embeddings, strict=True)
    ]
    session.add_all(chunk_rows)
    await session.commit()

    # New document content invalidates all role-scoped semantic cache buckets for this workspace
    try:
        await invalidate_workspace_cache(workspace_id)
    except Exception:
        pass

    return IngestionResult(
        document_id=inserted_id,
        content_hash=digest,
        chunks_created=len(chunk_rows),
        deduplicated=False,
    )


async def process_job(session: AsyncSession, job: dict[str, Any]) -> IngestionResult:
    job_id = job["job_id"]
    await update_job_status(job_id, {"status": "processing", "workspace_id": job["workspace_id"]})
    try:
        result = await ingest_document(
            session,
            workspace_id=job["workspace_id"],
            title=job["title"],
            source_filename=job["source_filename"],
            content=job["content"],
            allowed_roles=job["allowed_roles"],
            content_hash=job.get("content_hash"),
        )
        await update_job_status(
            job_id,
            {
                "status": "completed",
                "workspace_id": job["workspace_id"],
                "document_id": str(result.document_id),
                "chunks_created": result.chunks_created,
                "deduplicated": result.deduplicated,
                "error": "",
            },
        )
        return result
    except Exception as exc:
        await session.rollback()
        await update_job_status(
            job_id,
            {
                "status": "failed",
                "workspace_id": job["workspace_id"],
                "error": str(exc),
            },
        )
        raise
