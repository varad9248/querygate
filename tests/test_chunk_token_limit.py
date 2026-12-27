import uuid

import pytest
from sqlalchemy import select, text

from app.db.models import DocumentChunk
from app.services.chunker import chunk_text, count_tokens
from app.services.ingestion import ingest_document


def test_long_and_unbroken_text_capped_at_400_tokens():
    long_doc = "\n\n".join(
        [
            (
                f"Section {i}: QueryGate enforces permission-aware SQL pre-filtering inside "
                "PostgreSQL using pgvector v0.8.0 iterative HNSW scans and tsvector GIN indexes. "
                "Every chunk is tokenized using the actual BAAI/bge-small-en-v1.5 tokenizer so "
                "that query plus chunk fits comfortably inside the 512-token reranker window."
            )
            for i in range(40)
        ]
    )
    chunks = chunk_text(long_doc)
    assert len(chunks) > 1
    for c in chunks:
        actual = count_tokens(c.content)
        assert 1 <= actual <= 400
        assert c.token_count == actual

    # Oversized single run-on sentence with no paragraph breaks or punctuation
    run_on = " ".join(["postgresql"] * 900)
    run_on_chunks = chunk_text(run_on)
    assert len(run_on_chunks) >= 3
    for c in run_on_chunks:
        actual = count_tokens(c.content)
        assert 1 <= actual <= 400
        assert c.token_count == actual


@pytest.mark.asyncio
async def test_all_stored_chunks_in_postgres_respect_400_token_limit(db_session):
    # Ensure at least one multi-chunk document is ingested into Postgres
    marker = uuid.uuid4().hex
    long_content = "\n\n".join(
        [
            (
                f"Paragraph {i} ({marker}): This reliability guideline documents safe schema "
                "migrations, HNSW index maintenance, Redis job TTL enforcement, and zero-trust "
                "workspace isolation checks across QueryGate engineering and operations teams."
            )
            for i in range(25)
        ]
    )
    result = await ingest_document(
        db_session,
        workspace_id="ws_eng",
        title=f"Long Chunk Verification {marker}",
        source_filename=f"long_{marker}.md",
        content=long_content,
        allowed_roles=["engineer", "admin"],
    )
    assert result.chunks_created > 1

    rows = (await db_session.execute(select(DocumentChunk))).scalars().all()
    assert len(rows) > 0

    for row in rows:
        recounted = count_tokens(row.content)
        assert 1 <= row.token_count <= 400
        assert 1 <= recounted <= 400, (
            f"Chunk {row.id} exceeded 400 tokens under bge-small-en-v1.5 tokenizer: {recounted}"
        )

    # Confirm embeddings are stored as 384-dim vectors and search_vector is populated
    stats = (
        await db_session.execute(
            text(
                "SELECT count(*) AS total, "
                "count(*) FILTER (WHERE vector_dims(embedding) <> 384) AS bad_dims, "
                "count(*) FILTER (WHERE search_vector IS NULL) AS missing_ts "
                "FROM document_chunks"
            )
        )
    ).mappings().one()
    assert stats["total"] > 0
    assert stats["bad_dims"] == 0
    assert stats["missing_ts"] == 0
