# QueryGate Evaluation Report

## 1. Corpus & Split Methodology

- **Corpus (`data/corpus/manifest.json`):** 16 version-controlled Engineering & Company Handbook documents split across two workspaces (`ws_eng`: 10, `ws_ops`: 6) and three roles (`public_employee`, `engineer`, `admin`).
  - Includes **6 `admin`-only restricted documents** (production DB credentials policy, restricted auth token leak postmortem, KMS HSM ceremony runbook, FY2026 compensation bands, SOC 2 internal audit log, cloud vendor billing terms).
- **Embeddings & Chunking:** `BAAI/bge-small-en-v1.5` (384 dims, local ONNX via `fastembed`), tokenizer-counted chunks capped at `400` tokens (`target=360`, `overlap=40`), enforced in both Python and PostgreSQL `CHECK (token_count > 0 AND token_count <= 400)`.
- **Dev vs. Held-Out Test Split (Zero Overlap):**
  - `evals/dev.json` (**30 questions**: 24 answerable, 6 unanswerable): used **strictly** to tune `ABSTENTION_THRESHOLD`.
  - `evals/test.json` (**70 held-out questions**: 45 general answerable, 6 admin-authorized RBAC answerable, 9 non-admin RBAC zero-leak, 10 out-of-scope unanswerable): used **strictly** for reported metrics.
- **Reproducibility Tolerance:**
  - Deterministic retrieval metrics (`Recall@5`, `MRR`, RBAC zero-leak) run against cached local ONNX embeddings.
  - Live LLM metrics (citation count, wording, token usage) use `temperature=0.1` on `gemini-3.5-flash-lite` with an explicit tolerance band of **±2%** across runs.

---

## 2. Retrieval Benchmark (`evals/test.json`, `n=70`, `top_k=5`)

Run command: `python evals/run_retrieval_eval.py`

*Retrieval `Recall@5` and `MRR` are measured strictly on the **51 answerable** held-out questions (`45` general + `6` admin-authorized). RBAC leakage is checked on the **9 restricted non-admin probes**.*

| Mode | Recall@5 (n=51) | MRR (n=51) | RBAC Leaks (n=9) | Avg Latency (ms) |
|---|---:|---:|---:|---:|
| `vector` | 0.9804 | 0.9477 | 0/9 | 60.3 |
| `hybrid` | 0.9804 | 0.9657 | 0/9 | 65.8 |
| `hybrid_rerank` | 1.0000 | 0.9902 | 0/9 | 1766.4 |

**Key Takeaways:**
- **MRR improved monotonically** at every stage: `0.9477` → `0.9657` → `0.9902`.
- **Zero RBAC leakage** (`0/9` restricted non-admin probes leaked across every mode).
- Local CPU cross-encoder reranking is the primary latency driver (~1.7 s on CPU; see [ADR-004](../ADR.md)).

---

## 3. Abstention Threshold Tuning & Held-Out Eval

### Tuning on `evals/dev.json` (`n=30`) — `python evals/tune_abstention.py`
- Answerable top rerank scores (`n=24`): min `-5.4741`, max `8.1874`
- Unanswerable top rerank scores (`n=6`): min `-11.4353`, max `-3.3802`
- **Chosen `ABSTENTION_THRESHOLD`: `-1.6258`**
  - Dev Balanced Accuracy: `0.9583` (`0.9333` overall)
  - Dev Unanswerable Abstention Rate: `6/6 (100.00%)`
  - Dev Answerable Pass Rate: `22/24 (91.67%)`

### Evaluation on Held-Out `evals/test.json` (`n=70`) — `python evals/run_answer_eval.py --with-llm --llm-samples 5`
- **Correct Abstention Rate (all unanswerable): `19/19 (100.00%)`**
  - Out-of-scope unanswerable: `10/10 (100.00%)`
  - RBAC-restricted unanswerable (non-admin): `9/9 (100.00%)`
- **Answerable Pass Rate (not falsely abstained): `47/51 (92.16%)`**
- **Live `gemini-3.5-flash-lite` Streaming Sample (`n=5`):**
  - Verified citations emitted: `5`
  - Hallucinated IDs dropped before emit: `0`
  - Zero hallucinated IDs in emitted `citation_list`: `True`

---

## 4. Failure Cases & Edge Cases Caught During Development

1. **PostgreSQL Planner Bypassing HNSW Index on Small Tables:**
   - During the Phase 2 `EXPLAIN` proof, disabling only `enable_seqscan = off` caused PostgreSQL to pick a B-tree `Bitmap Index Scan` on `idx_chunks_workspace` + `Sort` instead of `idx_chunks_embedding_hnsw` because the table had <50 rows.
   - **Fix:** Updated the `EXPLAIN` verification test in [test_retrieval_rbac.py](../tests/test_retrieval_rbac.py) to also set `SET LOCAL enable_bitmapscan = off;` and `SET LOCAL enable_sort = off;` alongside `SET LOCAL hnsw.iterative_scan = relaxed_order;`, confirming the actual HNSW `Index Scan` execution path.
2. **Preventing 512-Token Silent Truncation & BPE Boundary Drift:**
   - **Fix:** [chunker.py](../app/services/chunker.py) counts tokens with `BAAI/bge-small-en-v1.5`'s actual tokenizer (`add_special_tokens=True`), trims boundary drift down to `<= 400`, and is double-enforced by PostgreSQL's `CHECK (token_count > 0 AND token_count <= 400)`.
3. **Ticket-Creation Intent Regex Missing Modifiers:**
   - **Fix:** Broadened `TICKET_INTENT_RE` in [app/services/approvals.py](../app/services/approvals.py) to allow up to 3 modifier tokens so `"create a high priority ticket"` reliably proposes a `PENDING` approval.
4. **Semantic Cache Edge Cases (Action Replay & Ambiguous Follow-Ups):**
   - **Fix:** Ticket-intent queries bypass both semantic cache lookup and write, and multi-turn rewriting always runs *before* cache lookup and write so ambiguous follow-ups never collide across conversations.

---

## 5. Multi-Turn Query Rewriting (`evals/multiturn.json`, `n=10`)

Run command: `python evals/run_multiturn_eval.py`

| Strategy | Recall@5 (n=10) | MRR (n=10) |
|---|---:|---:|
| Without rewriting | 1.0000 | 0.9500 |
| With Gemini rewriting | 1.0000 | 1.0000 |

*(Small `n=10` functional sanity set verifying that follow-up queries are rewritten into standalone queries before retrieval.)*

---

## 6. Role-Scoped Redis Semantic Cache Benchmark (`threshold=0.95`, `n=5` paraphrased pairs, warmed-up local CPU)

Run command: `python evals/run_cache_benchmark.py`

| Path | Avg Latency (ms) | LLM Calls |
|---|---:|---:|
| Cold miss (`embed + hybrid_rerank + store`) | 6182.3 | 5/5 |
| Semantic cache hit (`embed + Redis cosine`) | 44.2 | 3/5 |

- **Hit rate:** `2/5` (directional small-sample sanity check on local CPU — `ws_eng` accumulates extra chunks across repeated local pytest runs, inflating CPU reranker cold latency relative to a clean corpus).
- **Security invariant:** Partitioned by `semcache:{workspace_id}:{roles_hash}` with `0` cross-role leaks verified by automated tests and write-time invalidation on new document ingestion.

---

## Resume Impact (XYZ Format)

- **Accomplished** zero RBAC data leakage (`0/9` restricted non-admin probes) and `1.0000` Recall@5 / `0.9902` MRR on **51 answerable** held-out questions **by** engineering a permission-aware hybrid retrieval pipeline in PostgreSQL (`pgvector` v0.8.0+ with `SET LOCAL hnsw.iterative_scan = relaxed_order;`, `tsvector` GIN, RRF `k=60`, and local `ms-marco-MiniLM-L-6-v2` cross-encoder reranking) with SQL `WHERE` pre-filtering.
- **Accomplished** `100.00%` correct abstention (`19/19` out-of-scope and unauthorized non-admin queries) with `0` hallucinated citations emitted across live `gemini-3.5-flash-lite` streaming checks (`n=5`) **by** tuning the abstention threshold (`-1.6258`) strictly on a 30-question `dev.json` split and enforcing post-stream `[chunk_id]` verification inside a 5-component typed Pydantic/TypeScript SDUI contract.
- **Accomplished** exactly-once governed tool execution (`1` ticket created across duplicate confirmations, `0` unapproved or cross-workspace executions) with full `audit_logs`, role-scoped Redis semantic caching, and **28/28** passing automated CI tests (zero LLM calls on PRs) **by** building server-persisted HITL approvals using `SELECT ... FOR UPDATE` locks and unique idempotency constraints.
