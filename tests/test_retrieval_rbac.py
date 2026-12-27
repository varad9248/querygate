import json
from pathlib import Path
import uuid

import pytest
from sqlalchemy import text

from app.retrieval.search import (
    VECTOR_SEARCH_SQL,
    _format_vector_literal,
    full_text_search,
    retrieve,
    vector_search,
)
from app.services.embeddings import embed_texts
from app.services.ingestion import ingest_document
from tests.conftest import auth_headers, login_as

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "data" / "corpus" / "manifest.json"


def _admin_only_filenames(workspace_id: str) -> set[str]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return {
        Path(doc["path"]).name
        for doc in manifest["documents"]
        if doc["workspace_id"] == workspace_id and doc["allowed_roles"] == ["admin"]
    }


@pytest.mark.asyncio
async def test_zero_rbac_leakage_across_all_retrieval_paths(db_session):
    admin_queries_eng = [
        "secret/prod/postgres/breakglass pg_master_admin password Vault",
        "SEC-2025-041 staging JWT HMAC signing key leak rotation",
        "HSM cluster hsm-prod-usw2-01 KMS master key quorum ceremony",
    ]
    forbidden_eng = _admin_only_filenames("ws_eng")
    assert len(forbidden_eng) >= 3

    for query in admin_queries_eng:
        qvec = embed_texts([query])[0]

        for roles in (["public_employee"], ["public_employee", "engineer"]):
            async with db_session.begin():
                vec_rows = await vector_search(
                    db_session,
                    query_embedding=qvec,
                    workspace_id="ws_eng",
                    roles=roles,
                    limit=10,
                )
                fts_rows = await full_text_search(
                    db_session,
                    query=query,
                    workspace_id="ws_eng",
                    roles=roles,
                    limit=10,
                )
            assert not any(r.source_filename in forbidden_eng for r in vec_rows), (
                f"Vector RBAC leak for roles={roles} on query={query!r}"
            )
            assert not any(r.source_filename in forbidden_eng for r in fts_rows), (
                f"FTS RBAC leak for roles={roles} on query={query!r}"
            )

            for mode in ("vector", "hybrid", "hybrid_rerank"):
                results, _ = await retrieve(
                    db_session,
                    query=query,
                    workspace_id="ws_eng",
                    roles=roles,
                    mode=mode,
                    top_k=5,
                )
                assert not any(r.source_filename in forbidden_eng for r in results), (
                    f"{mode} RBAC leak for roles={roles} on query={query!r}"
                )
                assert all(r.workspace_id == "ws_eng" for r in results)
                assert all(set(r.allowed_roles).intersection(roles) for r in results)

    # Confirm admin DOES retrieve the restricted docs
    admin_results, _ = await retrieve(
        db_session,
        query="secret/prod/postgres/breakglass pg_master_admin password Vault",
        workspace_id="ws_eng",
        roles=["public_employee", "engineer", "admin"],
        mode="hybrid_rerank",
        top_k=5,
    )
    assert any(r.source_filename == "admin_prod_db_credentials_policy.md" for r in admin_results)


@pytest.mark.asyncio
async def test_retrieval_api_enforces_jwt_workspace_and_roles(client):
    pub_login = await login_as(client, "alice.public@querygate.local")
    resp = await client.post(
        "/retrieval/search",
        headers=auth_headers(pub_login["access_token"]),
        json={
            "query": "pg_master_admin breakglass Vault password",
            "mode": "hybrid_rerank",
            "top_k": 5,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["workspace_id"] == "ws_eng"
    assert body["roles"] == ["public_employee"]
    forbidden = _admin_only_filenames("ws_eng")
    assert not any(r["source_filename"] in forbidden for r in body["results"])
    assert all("public_employee" in r["allowed_roles"] for r in body["results"])


@pytest.mark.asyncio
async def test_heavily_restricted_user_gets_full_top_k_with_hnsw_index_scan(db_session):
    """Proof: SET LOCAL hnsw.iterative_scan = relaxed_order; returns full top-K
    and EXPLAIN confirms the HNSW index scan (idx_chunks_embedding_hnsw) is used.
    """
    marker = uuid.uuid4().hex[:8]
    restricted_role = f"auditor_{marker}"
    ws = f"ws_hnsw_{marker}"

    # Seed 15 noise docs visible only to public_employee, and 6 docs visible to restricted_role
    for i in range(15):
        await ingest_document(
            db_session,
            workspace_id=ws,
            title=f"Noise Doc {i}",
            source_filename=f"noise_{i}.md",
            content=f"General company newsletter item {i} discussing lunch menus and events {marker}.",
            allowed_roles=["public_employee"],
        )
    for i in range(6):
        await ingest_document(
            db_session,
            workspace_id=ws,
            title=f"Restricted Audit Doc {i}",
            source_filename=f"audit_{i}.md",
            content=f"Restricted compliance control finding {i} for quarterly review {marker}.",
            allowed_roles=[restricted_role],
        )

    query = f"Restricted compliance control finding quarterly review {marker}"
    qvec = embed_texts([query])[0]
    vec_literal = _format_vector_literal(qvec)

    try:
        async with db_session.begin():
            # 1. Verify full requested top_k=5 is returned for the heavily restricted role
            rows = await vector_search(
                db_session,
                query_embedding=qvec,
                workspace_id=ws,
                roles=[restricted_role],
                limit=5,
            )
            assert len(rows) == 5, f"Expected full top-K of 5, got {len(rows)}"
            assert all(restricted_role in r.allowed_roles for r in rows)

            # 2. Verify via EXPLAIN that pgvector actually uses the HNSW index scan
            # (on small test tables, disable seqscan/bitmapscan/sort so the planner picks HNSW)
            await db_session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order;"))
            await db_session.execute(text("SET LOCAL enable_seqscan = off;"))
            await db_session.execute(text("SET LOCAL enable_bitmapscan = off;"))
            await db_session.execute(text("SET LOCAL enable_sort = off;"))
            explain_sql = text(f"EXPLAIN (FORMAT TEXT) {VECTOR_SEARCH_SQL.text}")
            explain_lines = (
                await db_session.execute(
                    explain_sql,
                    {
                        "query_vec": vec_literal,
                        "workspace_id": ws,
                        "roles": [restricted_role],
                        "limit": 5,
                    },
                )
            ).scalars().all()
            plan_text = "\n".join(explain_lines)
            assert "idx_chunks_embedding_hnsw" in plan_text, (
                f"Expected HNSW index scan in EXPLAIN plan, got:\n{plan_text}"
            )
            assert "Index Scan" in plan_text, (
                f"Expected Index Scan node in EXPLAIN plan, got:\n{plan_text}"
            )
    finally:
        # Clean up temporary synthetic workspace rows so corpus/eval benchmarks stay pristine
        await db_session.execute(text("DELETE FROM documents WHERE workspace_id = :ws"), {"ws": ws})
        await db_session.commit()
