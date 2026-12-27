# QueryGate — Permission-Aware Enterprise RAG + Governed Action Platform

A from-scratch, production-oriented Backend + AI system built with **FastAPI, PostgreSQL (`pgvector` 0.8+ & `tsvector`), Redis, Gemini API (`google-genai`), local embeddings/reranking, and React/TypeScript**.

This project replaces framework wrappers with explicit backend control over SQL-level RBAC, hybrid retrieval + reranking, deterministic evaluations, human-in-the-loop (HITL) approvals, and a minimal **Server-Driven UI (SDUI)** contract.

Adding SDUI is intentional and strictly scoped: the backend decides whether to render an answer, its clickable sources, an `"I don't know"` abstention notice, or a tool approval request, and the frontend renders that typed payload. SDUI does not compensate for weak retrieval or missing evals, so it stays small.

---

## Tech Stack & Model Configuration

- **Backend:** Python 3.12, FastAPI, Pydantic v2, async PostgreSQL (`psycopg` / SQLAlchemy)
- **Database & Queue:** PostgreSQL with `pgvector` (v0.8.0+ for `hnsw.iterative_scan`) + `tsvector` GIN, Redis (async ingestion queue)
- **LLM (Official SDK only):**
  - SDK: `google-genai` (do **not** use deprecated `google-generativeai`)
  - Generation, Query Rewriting & Structured Outputs: `gemini-helium` (default) or `gemini-3.8-flash`, configured via `GEMINI_MODEL` in `.env` so both can be compared on the eval suite
- **Local Embeddings & Chunking (Single Model — Zero API Cost):**
  - `BAAI/bge-small-en-v1.5` (384 dimensions, 512-token max input) via `fastembed` or `sentence-transformers`
  - **Chunk cap:** 350–400 tokens, counted with `bge-small-en-v1.5`'s actual tokenizer (leaves headroom for `query + chunk` inside the reranker's 512-token limit and prevents silent truncation)
  - Fixed at 384 dimensions across the entire database—never mix embedding models in the same table
- **Reranker:** Local cross-encoder (`BAAI/bge-reranker-base` or `ms-marco-MiniLM-L-6-v2`)
- **Frontend:** React + TypeScript (typed SDUI renderer)
- **Infrastructure:** Docker Compose (local), GitHub Actions (retrieval eval CI)

---

## Test Corpus, RBAC Fixture & Eval Split

Store a fixed, version-controlled corpus in `data/corpus/` so benchmarks are 100% reproducible. Use a realistic **Engineering & Company Handbook** (public engineering runbooks, onboarding guides, incident postmortems, and HR/security policies) split across two workspaces and three roles:

- **Workspaces:** `ws_eng` (Engineering) and `ws_ops` (Operations)
- **Roles:** `public_employee`, `engineer`, `admin`
- **Restricted Fixtures:** Include at least 5 documents restricted strictly to `admin` (e.g., incident root-cause secrets, compensation bands, production DB credentials policy) so RBAC leakage and restricted-user top-K recall can be tested deterministically.
- **Dev vs. Held-Out Test Split:** Split the 100 golden questions into two files:
  - `evals/dev.json` (30 questions, including unanswerable cases): used **only** for tuning the reranker abstention threshold and retrieval parameters.
  - `evals/test.json` (70 held-out questions, including unanswerable + RBAC-restricted cases): used **only** for reported metrics. Never tune thresholds on `test.json`.

---

## Build Plan (No Dates — Gate-Driven)

Work through these phases in strict order. **Do not start the next phase until the current phase's "Done when" check passes.**

| Phase | Build | Done when |
|---|---|---|
| **1. Foundation** | FastAPI app skeleton, Postgres (`pgvector` 0.8+), Redis, Docker Compose, JWT login with workspace + role claims, async document ingestion (hash-based idempotency, 350–400 token tokenizer-counted chunking, local `bge-small-en-v1.5` embeddings), seed `data/corpus/`, write first 30 golden questions (`evals/dev.json`) | Automated tests pass for: (1) JWT login & workspace isolation, (2) re-uploading the exact same file creates zero duplicate documents or chunks, (3) no stored chunk exceeds 400 tokens under the model tokenizer, and (4) `evals/dev.json` (30 questions) is committed |
| **2. Retrieval** | SQL pre-filtered vector (`SET LOCAL hnsw.iterative_scan = relaxed_order;`) + full-text (`tsvector`) search, Reciprocal Rank Fusion (RRF), local cross-encoder reranker, add 70 held-out questions (`evals/test.json`) | Automated tests prove: (1) a restricted user receives zero forbidden chunks, (2) a heavily restricted user still receives the full expected top-K **and `EXPLAIN` confirms the HNSW index scan is actually used** (set `SET LOCAL enable_seqscan = off;` in the test if needed), and (3) you have a reproducible `Vector vs. Hybrid vs. Hybrid + Rerank` table measuring **Recall@5** and **MRR** on `evals/test.json` |
| **3. Answers + SDUI** | Gemini SSE streaming answers, validated post-stream `citation_list`, low-confidence abstention gate (threshold tuned strictly on `evals/dev.json`), React SDUI renderer (5 components only), first live deployment | A live URL streams grounded answers with clickable verified sources, and `evals/test.json` reports **correct abstention rate** on the held-out unanswerable subset |
| **4. Approval Action** | `"Create ticket"` tool, server-persisted approval state, SDUI `approval_card`, RBAC-verified approval endpoint, idempotent execution, full audit log, safe retries | No mutating tool runs without explicit server-verified approval, and clicking Approve twice creates exactly one ticket |
| **5. Proof** | Retrieval evals (`Recall@5`, `MRR`, RBAC zero-leak, HNSW `EXPLAIN` check) running on every PR via GitHub Actions; full Gemini answer/abstention evals runnable manually or nightly; per-query latency/token/cost logs; `ADR.md`, `evals/report.md`, 3-minute walkthrough video | A stranger can clone the repo, run it end-to-end from this `README.md`, and reproduce the benchmark numbers within a stated tolerance |

---

## SDUI Scope & Streaming Contract

- **Five components only:** `answer`, `citation_list`, `abstain_notice`, `approval_card`, `error`.
- **One typed contract:** Versioned Pydantic models (`schema_version: "1.0"`) on the backend with matching TypeScript discriminated unions on the frontend.
- **Streaming + Validation Flow:** Because a full answer cannot be validated before streaming finishes, the backend streams in strict sequence:
  1. Emit validated `answer` delta chunks (typed JSON events over SSE) as Gemini streams tokens—or emit `abstain_notice` immediately if the reranker score is below the `dev`-tuned threshold.
  2. Once streaming completes, parse all inline `[chunk_id]` citations, verify every cited ID exists in the user's retrieved top-K chunks, drop/flag any hallucinated IDs, and emit a single validated `citation_list` component.
  3. If a mutating action is proposed, emit a validated `approval_card` component referencing a server-persisted `approval_id`.
- **Safe rendering:** The server sends structured JSON data only—never raw HTML, Markdown scripts, or JavaScript. Unknown component types must render a safe fallback component.
- **Server-side checks:** Clicking an approval button is only a *request*. The backend must re-verify the JWT user, their role permissions, the pending `approval_id`, and the idempotency key before executing any action.

---

## Eval CI & Repeatability Rules

- **PR CI (Fast & Free):** Run **retrieval evals only** (`Recall@5`, `MRR`, RBAC zero-leak, and HNSW `EXPLAIN` iterative-scan checks) on every pull request using cached local embeddings. Zero Gemini API calls in PR CI.
- **Full Answer Evals (Manual / Nightly):** Run full Gemini generation + citation accuracy + abstention rate evals manually or on a nightly schedule to avoid PR rate limits and API costs.
- **Reproducibility Tolerance:** Cache document embeddings in Postgres/fixtures and document an explicit tolerance band (e.g., `±2%` on LLM-graded metrics) in `evals/report.md`.

---

## Rules to Keep the Plan Fixed

1. **Gate-locked execution:** Do not start a phase until the previous phase's **"Done when"** condition is verified by an automated test or live check.
2. **Semantic cache is a stretch goal:** Do **not** build Redis semantic caching until after Phase 5 is complete.
3. **Cut scope in the right places:** If time gets tight, simplify CSS/styling and the video. Never cut SQL RBAC permissions, the eval suite, or the HITL approval flow.

---

## Agent Guardrails — Strictly Avoid These

If an AI coding agent is assisting with this repository, it **must obey** the following constraints:

- **NO orchestration frameworks:** Do **not** install or use `langchain`, `langchain-community`, `llama-index`, or `langgraph`. Write clean, explicit Python modules calling `google-genai` directly.
- **NO deprecated Gemini SDKs:** Do **not** use `google-generativeai`. Use `from google import genai` and read `GEMINI_MODEL` from `.env`.
- **NO character-based chunking:** Do **not** split chunks by character count. Count tokens with `bge-small-en-v1.5`'s actual tokenizer and cap chunks at 350–400 tokens.
- **NO post-filtering for RBAC:** Never fetch top-K vectors from Postgres and filter by `workspace_id` or `allowed_roles` in Python. Permissions **must** be enforced inside the SQL `WHERE` clause with `SET LOCAL hnsw.iterative_scan = relaxed_order;`, and the test must assert via `EXPLAIN` (with `SET LOCAL enable_seqscan = off;` if needed) that the HNSW index is used.
- **NO threshold tuning on `test.json`:** Tune the reranker abstention threshold strictly on `evals/dev.json`; report final numbers strictly on `evals/test.json`.
- **NO extra vector databases:** Do **not** add Pinecone, Qdrant, Weaviate, ChromaDB, or Milvus. Use PostgreSQL (`pgvector` + `tsvector`) as the single source of truth.
- **NO unsafe SDUI:** Do **not** let Gemini generate raw HTML, JSX, or arbitrary component names. Validate all backend SDUI payloads against the 5 Pydantic schemas before emitting them.
- **NO unverified tool execution:** Never let the LLM directly execute the `"Create ticket"` action. The LLM may only propose a pending action; execution requires a separate authenticated `POST /approvals/{id}/confirm` call with an idempotency key.
- **NO premature microservices or over-engineering:** Keep the backend as a clean modular monolith (`api/`, `services/`, `retrieval/`, `llm/`, `workers/`, `schemas/`).
- **NO fake benchmarks or mocked evals:** Never hardcode eval scores or mock the retrieval/LLM layer inside the Phase 2/5 evaluation scripts.
- **NO phase jumping:** Do not scaffold Phase 3/4/5 code while implementing Phase 1 or Phase 2. Finish and test the current phase first.
