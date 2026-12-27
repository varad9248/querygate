# QueryGate — Permission-Aware Enterprise RAG & Governed Action Platform

QueryGate is a full-stack, from-scratch Backend + AI platform built with **FastAPI, PostgreSQL (`pgvector` v0.8.0+ & `tsvector`), Redis, Gemini API (`google-genai`), local ONNX embeddings/reranking, and React/TypeScript**.

Instead of relying on wrapper frameworks like LangChain or LangGraph, QueryGate gives the backend explicit control over:
- **SQL-level RBAC** (permissions enforced inside the SQL `WHERE` clause — never post-filtered in Python)
- **Hybrid Retrieval + Reranking** (`pgvector` HNSW iterative scan + `tsvector` GIN + Reciprocal Rank Fusion + cross-encoder reranker)
- **Grounded Streaming & Citation Verification** (official `google-genai` SDK with post-stream `[chunk_id]` verification and a strict 5-component typed **Server-Driven UI** contract)
- **Human-in-the-Loop (HITL) Action Approvals** (server-persisted pending approvals, RBAC verification, `SELECT ... FOR UPDATE` + unique idempotency constraints, full audit log)
- **Production Controls** (role-scoped Redis semantic cache, multi-turn contextual query rewriting, per-query latency/cost telemetry, rate limiting, and zero-LLM PR CI)

---

## Architecture

```mermaid
flowchart LR
    UI["React + TS SDUI Chat UI"] -->|"JWT + SSE"| API["FastAPI Modular Monolith"]
    API -->|"LPUSH / BRPOP"| Redis["Redis (Queue, Rate Limit, Semantic Cache)"]
    Redis --> Worker["Async Ingestion Worker"]
    Worker -->|"bge-small-en-v1.5 (<=400 tok, 384d)"| PG["PostgreSQL 16 (pgvector 0.8+ & tsvector)"]
    API -->|"1. Optional multi-turn rewrite"| Gemini["Gemini API (google-genai)"]
    API -->|"2. Role-scoped cache lookup"| Redis
    API -->|"3. SQL pre-filtered HNSW + FTS (RRF k=60)"| PG
    API -->|"4. Cross-encoder rerank"| Rerank["ms-marco-MiniLM-L-6-v2"]
    Rerank -->|"Score < -1.6258"| Abstain["SDUI abstain_notice (No LLM call)"]
    Rerank -->|"Grounded context"| Gemini
    Gemini -->|"Streamed answer + verified citation_list"| UI
    API -->|"PENDING approval + audit_logs"| PG
    UI -->|"POST /approvals/:id/confirm (Idempotency-Key)"| API
```

---

## What Is Built

| Area | Details |
|---|---|
| **Auth & Isolation** | JWT authentication carrying `workspace_id` and `roles` (`public_employee`, `engineer`, `admin`). Short 60-minute expiry, Redis login rate limiting (10 attempts / 15 min), and cross-workspace isolation on every protected endpoint. |
| **Async Document Ingestion** | Redis-queued ingestion worker with SHA-256 `content_hash` idempotency, tokenizer-counted chunking via `BAAI/bge-small-en-v1.5` (hard 400-token cap), and local 384-dim ONNX embeddings. Admin-only upload endpoints with 1 MB max file size. |
| **Hybrid Retrieval** | SQL pre-filtered `pgvector` cosine search (`SET LOCAL hnsw.iterative_scan = relaxed_order;`) + PostgreSQL `tsvector` full-text search merged via Reciprocal Rank Fusion (`k=60`) and reranked with `Xenova/ms-marco-MiniLM-L-6-v2`. |
| **Multi-Turn Query Rewriting** | Accepts up to 6 recent turns of conversation history and rewrites follow-up questions into standalone search queries via `gemini-3.5-flash-lite` before cache lookup, retrieval, and generation. |
| **Role-Scoped Semantic Cache** | Redis cache partitioned by `semcache:{workspace_id}:{roles_hash}` (cosine `>= 0.95`). Ticket-creation requests bypass the cache, and ingesting a new document invalidates that workspace's cache. |
| **Typed 5-Component SDUI** | Versioned Pydantic v2 + TypeScript discriminated union (`schema_version: "1.0"`): `answer`, `citation_list`, `abstain_notice`, `approval_card`, and `error` — with safe fallback rendering and zero raw HTML injection. |
| **Governed Ticket Approvals** | Asking to create a ticket never executes directly. It creates a `PENDING` row in `approval_requests`, logs `APPROVAL_PROPOSED`, and emits an `approval_card`. Only `engineer`/`admin` users in the same workspace can confirm or reject; duplicate confirmations create exactly one ticket. |
| **Observability & Frontend** | Scrollable React chat UI with live collapsible reasoning steps, clickable `[1]` citation badges, smart auto-scroll with `↓` jump button, an **Ops & Audit** drawer (metrics, tickets, audit trail), and an **Upload Doc** modal with job polling. |
| **CI & Evaluation** | Fast, free GitHub Actions PR CI (`.github/workflows/ci.yml`) with **zero Gemini API calls** running PostgreSQL (`pgvector:0.8.0-pg16`), Redis, 32+ pytest checks, retrieval eval gates, and frontend build. |

---

## Verified Benchmark Results (Clean 16-Document Corpus)

Measured on a clean `querygate` database (`16` corpus documents, `17` chunks; automated tests run strictly against an isolated `querygate_test` database).

*Retrieval `Recall@5` and `MRR` are measured on the **51 answerable** held-out questions in `evals/test.json`. RBAC leakage is tested on **9 restricted non-admin probes**, and abstention on all **19 unanswerable/restricted queries**.*

| Mode | Recall@5 (n=51) | MRR (n=51) | RBAC Leaks (n=9) | Avg Latency (ms) |
|---|---:|---:|---:|---:|
| `vector` | 1.0000 | 0.9608 | 0/9 | 47.5 |
| `hybrid` | 1.0000 | 0.9902 | 0/9 | 45.2 |
| `hybrid_rerank` | 1.0000 | 0.9902 | 0/9 | 1139.4 |

- **Note on reranker role:** On this clean 16-document corpus, `hybrid` (`45.2 ms`) and `hybrid_rerank` (`1139.4 ms`) tied at `1.0000` Recall@5 and `0.9902` MRR, so the reranker's only remaining role here is abstention scoring.
- **Abstention Gate** (threshold `-1.6258`, tuned strictly on `evals/dev.json`):
  - **Correct abstention rate:** `19/19 (100.00%)` (`10/10` out-of-scope + `9/9` unauthorized non-admin)
  - **Answerable pass rate:** `47/51 (92.16%)`
- **Live `gemini-3.5-flash-lite` citation check (`n=5`):** `5` verified citations emitted, `0` hallucinated IDs dropped.
- **Semantic cache benchmark (retrieval + cache-write only, excluding Gemini generation time):** `1980.0 ms` cold miss (`rerank_ms`: `1903.1 ms` / `96.1%`) vs. `41.6 ms` warm semantic cache hit (`2/5` hits on paraphrased pairs).

See [evals/report.md](evals/report.md) for the full failure analysis and [ADR.md](ADR.md) for architectural tradeoffs.

---

## Project Structure

```text
app/
  api/          # FastAPI routes (auth, documents, retrieval, query, approvals, metrics)
  core/         # Settings, production validation, JWT & bcrypt security
  db/           # Async SQLAlchemy models, session, SQL migration runner
  llm/          # Official google-genai client, query rewriter, citation verifier
  retrieval/    # SQL pre-filtered vector + tsvector search, RRF, cross-encoder reranker
  schemas/      # Pydantic v2 models including the 5-component SDUI contract
  services/     # Tokenizer chunker, embeddings, queue, ingestion, approvals, semantic cache, telemetry
  workers/      # Async Redis document ingestion worker
data/corpus/    # Fixed 16-document Engineering & Company Handbook (ws_eng, ws_ops; 6 admin-only)
evals/          # dev.json, test.json, multiturn.json, benchmark scripts, report.md
frontend/       # Vite + React + TypeScript SDUI chat UI, Ops & Audit drawer, Upload Doc modal
migrations/     # Numbered SQL migrations (001–004)
tests/          # 37 automated pytest tests running against isolated querygate_test DB
```

---

## Local Quickstart (Development Server)

> **Privacy notice:** If hosting a shared demo, do not enter real or private data. Admin passwords are read from `SEED_ADMIN_PASSWORD` and are never published here.

### 1. Configure environment
```powershell
Copy-Item .env.example .env
# Add your GEMINI_API_KEY to .env (GEMINI_MODEL defaults to gemini-3.5-flash-lite)
```

### 2. Start PostgreSQL (`pgvector:0.8.0-pg16`) and Redis
```powershell
docker compose up -d
```

### 3. Install dependencies, run migrations, and seed the corpus
```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.venv\Scripts\python.exe -m app.services.seed
```

### 4. Start the FastAPI backend
```powershell
.venv\Scripts\python.exe -m app.run_dev
```
*(Uses `SelectorEventLoop` on Windows so `psycopg` async runs cleanly. API docs: `http://127.0.0.1:8000/docs`.)*

### 5. Start the React + TypeScript frontend
```powershell
Set-Location frontend
npm install
npm run dev
```
Open `http://127.0.0.1:5173` and log in with a non-admin demo account (password: `password123`):
- `alice.public@querygate.local` (`ws_eng`, `public_employee`)
- `bob.eng@querygate.local` (`ws_eng`, `public_employee`, `engineer`)
- `dan.public@querygate.local` (`ws_ops`, `public_employee`)

Optional background ingestion worker (needed for live file uploads via the **Upload Doc** modal):
```powershell
.venv\Scripts\python.exe -m app.workers.ingestion_worker
```

---

## Running Tests & Evaluations

```powershell
# Full automated test suite (37 tests on isolated querygate_test DB)
.venv\Scripts\python.exe -m pytest -v

# Retrieval benchmark (Vector vs. Hybrid vs. Hybrid + Rerank — zero Gemini calls)
.venv\Scripts\python.exe evals/run_retrieval_eval.py

# Tune abstention threshold strictly on dev.json
.venv\Scripts\python.exe evals/tune_abstention.py

# Held-out abstention & live Gemini citation eval on test.json
.venv\Scripts\python.exe evals/run_answer_eval.py --with-llm --llm-samples 5

# Cold-miss stage profiling & Redis semantic cache benchmark
.venv\Scripts\python.exe evals/run_cache_benchmark.py

# Frontend TypeScript check & production build
Set-Location frontend
npm run build
```

---

## Documentation

- [ADR.md](ADR.md) — Architectural decision records and tradeoffs
- [evals/report.md](evals/report.md) — Full benchmark results, failure analysis, and resume summary
- [plan.md](plan.md) — Build phases, SDUI contract, and engineering guardrails
