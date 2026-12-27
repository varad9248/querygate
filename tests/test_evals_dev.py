import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEV_EVAL_PATH = ROOT / "evals" / "dev.json"
MANIFEST_PATH = ROOT / "data" / "corpus" / "manifest.json"


def test_evals_dev_json_has_30_valid_questions_with_unanswerable_cases():
    assert DEV_EVAL_PATH.exists(), "evals/dev.json must exist"
    data = json.loads(DEV_EVAL_PATH.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    assert data["split"] == "dev"
    questions = data["questions"]
    assert len(questions) >= 30, f"Expected >= 30 questions in evals/dev.json, found {len(questions)}"

    valid_doc_ids = {doc["id"] for doc in manifest["documents"]}
    seen_ids = set()
    unanswerable_count = 0
    answerable_count = 0

    for q in questions:
        assert q["id"] not in seen_ids
        seen_ids.add(q["id"])
        assert q["workspace_id"] in {"ws_eng", "ws_ops"}
        assert isinstance(q["user_roles"], list) and len(q["user_roles"]) >= 1
        assert isinstance(q["question"], str) and len(q["question"].strip()) > 10
        assert isinstance(q["answerable"], bool)

        if q["answerable"]:
            answerable_count += 1
            assert len(q["expected_doc_ids"]) >= 1
            for doc_id in q["expected_doc_ids"]:
                assert doc_id in valid_doc_ids, f"Unknown doc id {doc_id} in {q['id']}"
        else:
            unanswerable_count += 1
            assert q["expected_doc_ids"] == []

    assert answerable_count >= 20
    assert unanswerable_count >= 5


def test_corpus_manifest_has_workspaces_and_at_least_5_admin_only_docs():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    docs = manifest["documents"]

    workspaces = {d["workspace_id"] for d in docs}
    assert workspaces == {"ws_eng", "ws_ops"}

    admin_only = [d for d in docs if d["allowed_roles"] == ["admin"]]
    assert len(admin_only) >= 5, f"Expected >= 5 admin-only docs, found {len(admin_only)}"

    for doc in docs:
        doc_path = ROOT / "data" / "corpus" / doc["path"]
        assert doc_path.exists(), f"Missing corpus file: {doc_path}"
