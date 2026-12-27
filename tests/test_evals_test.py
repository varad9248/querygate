import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEV_EVAL_PATH = ROOT / "evals" / "dev.json"
TEST_EVAL_PATH = ROOT / "evals" / "test.json"
MANIFEST_PATH = ROOT / "data" / "corpus" / "manifest.json"


def test_evals_test_json_has_70_questions_and_zero_dev_overlap():
    assert TEST_EVAL_PATH.exists(), "evals/test.json must exist"
    test_data = json.loads(TEST_EVAL_PATH.read_text(encoding="utf-8"))
    dev_data = json.loads(DEV_EVAL_PATH.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    assert test_data["split"] == "test"
    questions = test_data["questions"]
    assert len(questions) == 70, f"Expected 70 questions in evals/test.json, found {len(questions)}"

    valid_doc_ids = {doc["id"] for doc in manifest["documents"]}
    dev_questions_norm = {q["question"].strip().lower() for q in dev_data["questions"]}

    seen_ids = set()
    seen_texts = set()
    answerable_count = 0
    unanswerable_count = 0
    rbac_count = 0

    for q in questions:
        assert q["id"] not in seen_ids
        seen_ids.add(q["id"])

        q_norm = q["question"].strip().lower()
        assert q_norm not in dev_questions_norm, f"Question overlaps dev.json: {q['id']}"
        assert q_norm not in seen_texts, f"Duplicate question in test.json: {q['id']}"
        seen_texts.add(q_norm)

        assert q["workspace_id"] in {"ws_eng", "ws_ops"}
        assert isinstance(q["user_roles"], list) and len(q["user_roles"]) >= 1
        assert isinstance(q["answerable"], bool)
        assert isinstance(q["rbac_restricted"], bool)

        if q["rbac_restricted"]:
            rbac_count += 1
        if q["answerable"]:
            answerable_count += 1
            assert len(q["expected_doc_ids"]) >= 1
            assert len(q["expected_source_files"]) >= 1
            for doc_id in q["expected_doc_ids"]:
                assert doc_id in valid_doc_ids
        else:
            unanswerable_count += 1
            assert q["expected_doc_ids"] == []
            for doc_id in q.get("forbidden_doc_ids", []):
                assert doc_id in valid_doc_ids

    assert answerable_count >= 40
    assert unanswerable_count >= 15  # 10 out-of-scope + 9 RBAC non-admin
    assert rbac_count >= 10
