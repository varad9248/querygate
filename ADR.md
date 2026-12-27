# Architecture Decision Records (ADR) — QueryGate

This document records the core architectural decisions behind **QueryGate** and the concrete tradeoffs observed during implementation and benchmarking.

---

## ADR-001: Official `google-genai` SDK Over Orchestration Frameworks

- **Status:** Accepted
- **Decision:** Call Gemini directly through the official `google-genai` SDK (`from google import genai`) in [gemini.py](app/llm/gemini.py), reading `GEMINI_MODEL` (`gemini-3.5-flash-lite` by default) from `.env`. Do **not** install `langchain`, `langchain-community`, `llama-index`, `langgraph`, or deprecated `google-generativeai`.
- **Rationale:**
  - Full control over SSE event framing, TTFT measurement, token usage capture, and post-stream citation validation.
  - Smaller dependency surface, faster installs, predictable async behavior with FastAPI.
  - Zero hidden prompt rewriting or opaque retry loops that could distort eval reproducibility.
- **Tradeoff:** We maintain small, explicit Python modules for chunking, RRF, citation parsing, and tool proposal instead of using prebuilt chains—about 400 lines of straightforward code with complete testability.

---

## ADR-002: Single PostgreSQL Database (`pgvector` 0.8+ & `tsvector`) Over Dedicated Vector DBs

- **Status:** Accepted
- **Decision:** Store users, documents, chunks, 384-dim `vector` embeddings, `tsvector` full-text vectors, approvals, tickets, audit logs, and query telemetry in a single PostgreSQL 16 instance with `pgvector` v0.8.0+. Enforce RBAC **inside the SQL `WHERE` clause** (`workspace_id = :workspace_id AND allowed_roles && CAST(:roles AS text[])`) with `SET LOCAL hnsw.iterative_scan = relaxed_order;`.
- **Rationale:**
  - Eliminates dual-write consistency bugs between a relational DB and an external vector store (Pinecone/Qdrant/Weaviate/ChromaDB).
  - SQL pre-filtering prevents RBAC leakage and avoids the classic **post-filtering empty-top-K problem** where a restricted user gets fewer than `K` results because top vectors belonged to forbidden documents.
  - `pgvector` 0.8.0's `hnsw.iterative_scan = relaxed_order` keeps traversing the HNSW graph until the filtered top-K is satisfied.
- **Tradeoff:** Requires careful indexing (`idx_chunks_embedding_hnsw`, `idx_chunks_search_vector`, `idx_chunks_allowed_roles`, `idx_chunks_workspace`). On very small tables (<100 rows), PostgreSQL's planner prefers `Seq Scan` / `Bitmap Index Scan`, so our `EXPLAIN` test explicitly sets `enable_seqscan`, `enable_bitmapscan`, and `enable_sort` to `off` to verify the HNSW index scan path.

---

## ADR-003: Local `BAAI/bge-small-en-v1.5` Embeddings & Tokenizer-Capped Chunking (350–400 Tokens)

- **Status:** Accepted
- **Decision:** Use `BAAI/bge-small-en-v1.5` (384 dims) locally via `fastembed` (ONNX) with its **actual HuggingFace tokenizer** in [chunker.py](app/services/chunker.py). Enforce a target of 360 tokens, overlap of 40 tokens, and a hard maximum of 400 tokens (backed by a PostgreSQL `CHECK (token_count > 0 AND token_count <= 400)` constraint).
- **Rationale:**
  - Zero API cost for embeddings and deterministic CI execution on every pull request.
  - Character-based splitting silently overflows 512-token model limits on dense markdown/code. Counting actual tokens with `add_special_tokens=True` leaves ~112 tokens of headroom for `query + chunk` inside the cross-encoder reranker's 512-token window.
- **Tradeoff:** Fixed at 384 dimensions across `document_chunks`; switching embedding models requires a shadow column or full re-embedding migration.

---

## ADR-004: Local Cross-Encoder Reranking & Latency Tradeoff

- **Status:** Accepted
- **Decision:** Fuse top-20 vector and top-20 full-text candidates using deterministic Reciprocal Rank Fusion (`k=60`), then rerank with local `Xenova/ms-marco-MiniLM-L-6-v2` via `fastembed` down to top-5.
- **Measured Tradeoff (Clean 16-doc corpus, `evals/test.json`, `n=51` answerable, CPU):**
  - `vector`: Recall@5 `1.0000`, MRR `0.9608`, Avg Latency **`47.5 ms`**
  - `hybrid`: Recall@5 `1.0000`, MRR **`0.9902`**, Avg Latency **`45.2 ms`**
  - `hybrid_rerank`: Recall@5 `1.0000`, MRR **`0.9902`**, Avg Latency **`1139.4 ms`**
- **Role on Small Corpus & Current Status:** On the clean 16-document corpus, `hybrid` (`45.2 ms`) and `hybrid_rerank` (`1139.4 ms`) tied at `1.000` Recall@5 / `0.990` MRR. Originally the reranker also supplied scores for a threshold-based abstention gate; after moving to single-call tagged generation (`ADR-007`), `top_rerank_score` is logged for telemetry only and no longer triggers abstention.
- **Production Optimization Path:** Reranking adds ~1.1 s on local CPU because it scores up to 20 `(query, chunk)` pairs sequentially. In production, this latency can be cut dramatically by (a) lowering `candidate_k` from 20 to 10–12, (b) running ONNX with GPU/quantized INT8 inference, or (c) skipping reranking when the top RRF score already exceeds a high-confidence margin.

---

## ADR-005: Strict 5-Component SDUI with Post-Stream Citation Verification

- **Status:** Accepted
- **Decision:** Validate every SSE event against a versioned Pydantic v2 discriminated union (`schema_version: "1.0"`) containing **exactly five components**: `answer`, `citation_list`, `abstain_notice`, `approval_card`, `error`. Mirror those types in TypeScript (`frontend/src/types/sdui.ts`) with a safe fallback component for unknown types.
- **Rationale:**
  - The server sends structured JSON only—never raw HTML or scripts—eliminating XSS from prompt injection.
  - Because an answer cannot be fully checked before streaming finishes, inline `[chunk_id]` citations are parsed and verified against the user's retrieved top-K chunks **after** streaming completes; any hallucinated IDs are stripped into `dropped_hallucinated_ids` before emitting `citation_list`.
- **Tradeoff:** Slight UI delay for clickable source chips until the final token arrives, in exchange for guaranteed zero fabricated citation links.

---

## ADR-006: Server-Persisted HITL Approvals with `SELECT ... FOR UPDATE` + Idempotency Constraints

- **Status:** Accepted
- **Decision:** The LLM / query handler **never** executes mutating tools directly. Detecting explicit ticket-creation intent persists a `PENDING` row in `approval_requests`, logs `APPROVAL_PROPOSED`, and emits an `approval_card`. Execution happens only via `POST /approvals/{id}/confirm` by an authenticated `engineer` or `admin` in the same workspace, protected by `SELECT ... FOR UPDATE` and `UNIQUE (tickets.approval_request_id)`.
- **Rationale:**
  - Prevents prompt-injection-driven side effects and enforces defense-in-depth RBAC server-side (`public_employee` and cross-workspace callers are denied with `403` and logged to `audit_logs`).
  - Double-clicking **Approve** or retrying after a network timeout creates **exactly one** ticket (`idempotent_replay: true`).
- **Tradeoff:** Adds an extra user confirmation round-trip and three tables (`approval_requests`, `tickets`, `audit_logs`), which is essential for governed enterprise actions.

---

## ADR-007: Single-Call Tagged Generation Replacing Pre-Retrieval Router & Score Gate

- **Status:** Accepted
- **Decision:** Replace the separate pre-retrieval intent router and reranker-score abstention gate with a single Gemini call (`gemini-3.5-flash-lite`) in [query.py](app/api/query.py) and [gemini.py](app/llm/gemini.py). Keep the instant zero-LLM greeting matcher, instant JWT-scoped `my_access` shortcut, deterministic ticket-action regex, and SQL RBAC filtering. Only when `history` is non-empty, run [rewriter.py](app/llm/rewriter.py) (`5.0s` timeout, fallback to original query) before retrieval. Pass the authorized chunks, all readable document titles for the user, recent history (max 3 turns / 6 messages, 600 chars each), original question, and search query into one generation call whose first line must be `ANSWER`, `CHAT`, `NOT_FOUND`, or `TICKET`.
- **Rationale:**
  - Eliminates a redundant LLM round-trip on every turn-1 query.
  - Fixes wording sensitivity where broad or partial-answer questions (e.g., `dev-31`: *"How do I document an incident and what are my next steps?"*) were falsely abstained by a rigid cross-encoder logit cutoff.
  - Lets `CHAT` overview questions list the user's actual authorized document titles without citing chunks, while `NOT_FOUND` cleanly emits `abstain_notice` and `TICKET` (or the deterministic ticket regex) routes to the proposal-only HITL approval card.
  - On transient `503`/`429`/timeout errors before any text is sent, retries once and then surfaces a friendly `"busy"` SDUI `error` card.
- **Measured Result (`evals/test.json`, `n=70`, `gemini-3.5-flash-lite` — noting earlier failures had been inspected):**
  - Correct refusals: **`19/19 (100.00%)`** (`10/10` out-of-scope + `9/9` non-admin RBAC)
  - Answerable pass rate: **`51/51 (100.00%)`** (`51/51` with `>=1` verified citation)
  - Citation validity: **`56/56 (100.00%)`**, `0` dropped hallucinated IDs, `0` errors
- **Tradeoff:** Every non-shortcut query makes one Gemini call instead of letting low-scoring queries abstain locally before calling the LLM; `GLOBAL_DAILY_LLM_LIMIT` and per-`(user_id, client_ip)` rate limits protect spend.

---

## ADR-008: Role-Scoped Redis Semantic Cache with Strict Citation-Gated Writes

- **Status:** Accepted
- **Decision:** Cache grounded responses in Redis partitioned strictly by `semcache:{workspace_id}:{sha256(sorted(roles))[:16]}` with cosine similarity threshold `>= 0.95` over 384-dim `bge-small-en-v1.5` query embeddings ([semantic_cache.py](app/services/semantic_cache.py)).
  - **Strict write rule:** Write **only** for `ANSWER` responses with `>= 1` verified citation and `0` dropped hallucinated IDs. `CHAT`, `NOT_FOUND`, `TICKET`, and `my_access` never write to the cache.
  - **Action bypass:** Ticket-creation intent bypasses both cache lookup and cache write so a cache hit can never replay a stale `approval_card`.
  - **Rewritten-query keying:** Multi-turn rewriting always runs *before* cache lookup and write so ambiguous follow-ups never collide across chats.
  - **Invalidation scope:** Invalidate all cache buckets for a workspace whenever a new (non-deduplicated) document is ingested. *Note: only additive document ingestion is currently exposed (no document-delete or role-update endpoints exist yet); any future delete/role mutation endpoint must call `invalidate_workspace_cache(workspace_id)`.*
- **Measured Result (`evals/run_cache_benchmark.py`, `n=5` paraphrased pairs, warmed-up local CPU — retrieval + cache-write only, excluding Gemini generation time):**
  - Cold miss (`embed + hybrid_rerank + store`): `1980.0 ms` | Semantic cache hit (`embed + Redis cosine`): `41.6 ms`
  - Hit rate at strict `0.95` threshold: `2/5` (small sample — directional only, not a production SLA)
- **Security Rationale:** Partitioning by exact `(workspace_id, roles_hash)` prevents an `admin`'s cached answer from ever being served to a `public_employee` or `engineer`.

---

## Known Limitations

- **Redis Ingestion Queue (`BRPOP`):** The background ingestion worker ([ingestion_worker.py](app/workers/ingestion_worker.py)) currently pops jobs with `BRPOP`, which removes the message from Redis before processing completes. A mid-job worker crash can lose a queued job; production hardening would switch to Redis 6.2+ `BLMOVE` into a per-worker processing list with acknowledgement/recovery semantics. In production (`ENV=production`), live uploads are disabled (`403`) until a dedicated worker is deployed.
- **Typo Sensitivity:** PostgreSQL full-text search uses stemming (`to_tsvector('english', ...)`) without fuzzy trigram matching (`pg_trgm`). Vector similarity still handles most typos, as verified in live acceptance row 5 (`"onboraded toady"`).

