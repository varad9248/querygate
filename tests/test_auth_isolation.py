import pytest

from app.core.security import decode_access_token
from tests.conftest import auth_headers, login_as


@pytest.mark.asyncio
async def test_jwt_login_contains_workspace_and_role_claims(client):
    data = await login_as(client, "bob.eng@querygate.local")
    assert data["token_type"] == "bearer"
    assert data["workspace_id"] == "ws_eng"
    assert "engineer" in data["roles"]

    claims = decode_access_token(data["access_token"])
    assert claims["workspace_id"] == "ws_eng"
    assert claims["roles"] == ["public_employee", "engineer"]
    assert claims["email"] == "bob.eng@querygate.local"


@pytest.mark.asyncio
async def test_invalid_login_and_missing_token_rejected(client):
    bad = await client.post(
        "/auth/login",
        json={"email": "bob.eng@querygate.local", "password": "wrong-password"},
    )
    assert bad.status_code == 401

    unauth = await client.get("/documents")
    assert unauth.status_code == 401


@pytest.mark.asyncio
async def test_workspace_isolation_enforced(client):
    eng_login = await login_as(client, "carol.admin@querygate.local")
    ops_login = await login_as(client, "eve.admin@querygate.local")

    # Listing documents with a foreign workspace_id query param is forbidden
    resp = await client.get(
        "/documents",
        params={"workspace_id": "ws_ops"},
        headers=auth_headers(eng_login["access_token"]),
    )
    assert resp.status_code == 403

    # Each admin sees ONLY their own workspace's documents
    eng_docs = (
        await client.get("/documents", headers=auth_headers(eng_login["access_token"]))
    ).json()
    ops_docs = (
        await client.get("/documents", headers=auth_headers(ops_login["access_token"]))
    ).json()
    assert len(eng_docs) > 0
    assert len(ops_docs) > 0
    assert all(d["workspace_id"] == "ws_eng" for d in eng_docs)
    assert all(d["workspace_id"] == "ws_ops" for d in ops_docs)

    # Fetching a ws_ops document by ID using a ws_eng admin JWT returns 403
    ops_doc_id = ops_docs[0]["id"]
    cross_doc = await client.get(
        f"/documents/{ops_doc_id}",
        headers=auth_headers(eng_login["access_token"]),
    )
    # Cross-workspace doc is completely hidden by PostgreSQL RLS (404, no existence leak)
    assert cross_doc.status_code in (403, 404)

    # Uploading into a foreign workspace returns 403
    cross_ingest = await client.post(
        "/documents/ingest",
        headers=auth_headers(eng_login["access_token"]),
        data={"workspace_id": "ws_ops", "allowed_roles": "admin"},
        files={"file": ("sneak.md", b"Cross-workspace test content.", "text/markdown")},
    )
    assert cross_ingest.status_code == 403


@pytest.mark.asyncio
async def test_role_based_document_visibility(client):
    pub_login = await login_as(client, "alice.public@querygate.local")
    admin_login = await login_as(client, "carol.admin@querygate.local")

    pub_docs = (
        await client.get("/documents", headers=auth_headers(pub_login["access_token"]))
    ).json()
    admin_docs = (
        await client.get("/documents", headers=auth_headers(admin_login["access_token"]))
    ).json()

    assert len(admin_docs) > len(pub_docs)
    assert all("public_employee" in d["allowed_roles"] for d in pub_docs)

    # Public employee cannot fetch an admin-only document by ID
    admin_only = [d for d in admin_docs if d["allowed_roles"] == ["admin"]]
    assert len(admin_only) >= 3
    forbidden = await client.get(
        f"/documents/{admin_only[0]['id']}",
        headers=auth_headers(pub_login["access_token"]),
    )
    # Restricted doc is completely hidden by PostgreSQL RLS (404, no existence leak)
    assert forbidden.status_code in (403, 404)
