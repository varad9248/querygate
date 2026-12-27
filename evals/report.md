# QueryGate Evaluation Report

## 1. Corpus & Split Methodology

- **Corpus (`data/corpus/manifest.json`):** 16 version-controlled Engineering & Company Handbook documents split across two workspaces (`ws_eng`: 10, `ws_ops`: 6) and three roles (`public_employee`, `engineer`, `admin`).
  - Includes **6 `admin`-only restricted documents** (production DB credentials policy, restricted auth token leak postmortem, KMS HSM ceremony runbook, FY2026 compensation bands, SOC 2 internal audit log, cloud vendor billing terms).
- **Embeddings & Chunking:** `BAAI/bge-small-en-v1.5` (384 dims, local ONNX via `fastembed`), tokenizer-counted chunks capped at `400` tokens (`target=360`, `overlap=40`), enforced in both Python and PostgreSQL `CHECK (token_count > 0 AND token_count <= 400)`.
- **Dev vs. Held-Out Test Split (Zero Overlap):**
  - `evals/dev.json` (**30 questions**: 24 answerable, 6 unanswerable): used **strictly** to tune `ABSTENTION_THRESHOLD`.
  - `evals/test.json` (**70 held-out questions**: 45 general answerable, 6 admin-authorized RBAC answerable, 9 non-admin RBAC zero-leak, 10 out-of-scope unanswerable): used **strictly** for reported metrics.
- **Reproducibility Tolerance:**
  - Deterministic retrieval metrics (`Recall@5`, `MRR`, RBAC zero-leak) run against cached local ONNX embeddings and are reproducible to **±0.00%** on the fixed corpus.
  - Live LLM metrics (citation count, wording, token usage) use `temperature=0.1` on `gemini-2.5-flash` with an explicit tolerance band of **±2%** across runs.

---

## 2. Retrieval Benchmark (`evals/test.json`, `n=70`, `top_k=5`)

Run command: `python evals/run_retrieval_eval.py`

| Mode | Recall@5 | MRR | RBAC Leaks | Avg Latency (ms) |
|---|---:|---:|---:|---:|
| `vector` | 1.0000 | 0.9559 | 0/9 | 32.0 |
| `hybrid` | 0.9804 | 0.9706 | 0/9 | 32.7 |
| `hybrid_rerank` | 1.0000 | 0.9902 | 0/9 | 1500.9 |

**Key Takeaways:**
- **MRR improved monotonically** at every stage: `0.9559` → `0.9706` → `0.9902`.
- **Zero RBAC leakage** (`0/9` restricted non-admin probes leaked across every mode).
- Local CPU cross-encoder reranking accounts for ~1.47s of latency (`1500.9 ms` vs `32.7 ms`). See [ADR-004](../ADR.md) for production optimization options (`candidate_k` tuning, INT8/GPU inference, or confidence-gated skipping).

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
- **Live Gemini 2.5 Flash Streaming Sample (`n=5`):**
  - Verified citations emitted: `5`
  - Hallucinated IDs dropped before emit: `0`
  - Zero hallucinated IDs in emitted `citation_list`: `True`

---

## 4. Failure Cases & Edge Cases Caught During Development

1. **PostgreSQL Planner Bypassing HNSW Index on Small Tables:**
   - During the Phase 2 `EXPLAIN` proof, disabling only `enable_seqscan = off` caused PostgreSQL to pick a B-tree `Bitmap Index Scan` on `idx_chunks_workspace` + `Sort` instead of `idx_chunks_embedding_hnsw` because the table had <50 rows.
   - **Fix:** Updated the `EXPLAIN` verification test in [test_retrieval_rbac.py](../tests/test_retrieval_rbac.py) to also set `SET LOCAL enable_bitmapscan = off;` and `SET LOCAL enable_sort = off;` alongside `SET LOCAL hnsw.iterative_scan = relaxed_order;`, confirming the actual HNSW `Index Scan` execution path.
2. **Preventing 512-Token Silent Truncation & BPE Boundary Drift:**
   - Character-based chunkers overflow 512-token reranker limits on dense markdown/code, and decoding/re-encoding sliced token IDs can occasionally drift by +1 token across BPE boundaries.
   - **Fix:** [chunker.py](../app/services/chunker.py) counts tokens with `BAAI/bge-small-en-v1.5`'s actual tokenizer (`add_special_tokens=True`), disables auto-truncation, trims boundary drift down to `<= 400`, and is double-enforced by PostgreSQL's `CHECK (token_count > 0 AND token_count <= 400)`.
3. **Ticket-Creation Intent Regex Missing Modifiers:**
   - The initial regex only allowed single domain nouns (`support|bug|incident|jira|ops`) between `create a` and `ticket`, missing `"create a high priority ticket"`.
   - **Fix:** Broadened `TICKET_INTENT_RE` in [app/services/approvals.py](../app/services/approvals.py) to allow up to 3 modifier tokens (`(?:[a-z0-9-]+\s+){0,3}ticket\b`), ensuring `PENDING` approval proposals trigger reliably.
4. **Hallucinated Inline Citation Stripping:**
   - Even with strict grounding instructions, LLMs can emit malformed or fabricated `[chunk_id]` tokens.
   - **Fix:** [app/llm/citations.py](../app/llm/citations.py) parses every `[id]` reference post-stream, checks membership against the user's retrieved top-K chunk map, drops non-existent IDs into `dropped_hallucinated_ids`, and emits only verified sources in `citation_list`.

---

## 5. Multi-Turn Contextual Query Rewriting (`evals/multiturn.json`, `n=10`)

Run command: `python evals/run_multiturn_eval.py`

| Strategy | Recall@5 | MRR |
|---|---:|---:|
| Without rewriting | 1.0000 | 0.9500 |
| With Gemini rewriting | 1.0000 | 1.0000 |

Contextual rewriting resolved pronoun/ellipsis follow-ups (`"What about for public employees?"`, `"What command rolls it back?"`) into standalone queries, lifting multi-turn MRR from **`0.9500` → `1.0000`**.

---

## 6. Role-Scoped Redis Semantic Cache Benchmark (`threshold=0.95`, `n=5` paraphrased pairs)

Run command: `python evals/run_cache_benchmark.py`

| Path | Avg Latency (ms) | LLM Calls |
|---|---:|---:|
| Cold miss (`embed + hybrid_rerank + store`) | 6885.3 | 5/5 |
| Semantic cache hit (`embed + Redis cosine`) | 44.3 | 3/5 |

- **Hit rate:** `2/5` (**40% LLM calls saved**)
- **Retrieval speedup:** **`155.6x` faster** on semantic cache hit
- **Security guarantee:** Partitioned by `semcache:{workspace_id}:{roles_hash}`; verified `0` cross-role leaks and automatic invalidation on new document ingestion.

---

## Resume Impact (XYZ Format)

- **Accomplished** zero RBAC data leakage (`0/9` restricted non-admin probes leaked) and `1.0000` Recall@5 / `0.9902` MRR on a 70-question held-out benchmark **by** engineering a permission-aware hybrid retrieval engine in PostgreSQL (`pgvector` v0.8.0+ with `SET LOCAL hnsw.iterative_scan = relaxed_order;`, `tsvector` GIN, RRF `k=60`, and local `ms-marco-MiniLM-L-6-v2` cross-encoder reranking) with SQL `WHERE` pre-filtering.
- **Accomplished** a `100.00%` correct abstention rate (`19/19` out-of-scope + unauthorized non-admin queries) and `0` hallucinated citations emitted across live Gemini 2.5 Flash streaming checks **by** tuning the reranker abstention threshold (`-1.6258`) strictly on a 30-question `dev.json` split and enforcing post-stream `[chunk_id]` verification inside a 5-component typed Pydantic/TypeScript SDUI contract.
- **Accomplished** a `155.6x` retrieval speedup (`6885.3 ms` → `44.3 ms`) and `40%` fewer LLM calls on paraphrased queries **by** implementing a role-scoped Redis semantic cache (`semcache:{workspace_id}:{roles_hash}`, cosine `>= 0.95`) with automatic write-time invalidation on new document ingestion.
- **Accomplished** `1.0000` multi-turn MRR (up from `0.9500`) on pronoun-heavy follow-up conversations **by** adding contextual query rewriting via the official `google-genai` SDK using the last 4 turns of conversation history and surfacing rewritten queries live in SSE reasoning steps.
- **Accomplished** exactly-once governed tool execution (`1` ticket created across duplicate confirmations, `0` unauthorized executions) with full `audit_logs` and per-query TTFT/cost telemetry **by** building server-persisted HITL approval workflows using `SELECT ... FOR UPDATE` locks, unique idempotency constraints, and 26 automated CI tests (zero LLM calls on PRs).

