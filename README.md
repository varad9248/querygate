# QueryGate — Permission-Aware Enterprise RAG & Governed Action Platform

![CI](https://github.com/varad9248/querygate/actions/workflows/ci.yml/badge.svg)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

QueryGate is a full-stack, from-scratch Backend + AI platform built with **FastAPI, PostgreSQL (`pgvector` v0.8.0+ & `tsvector`), Redis, Gemini API (`google-genai`), local ONNX embeddings/reranking, and React/TypeScript**.

Instead of relying on wrapper frameworks like LangChain or LangGraph, QueryGate gives the backend explicit control over:
- **SQL-level RBAC** (permissions enforced inside the SQL `WHERE` clause — never post-filtered in Python)
- **Hybrid Retrieval + Reranking** (`pgvector` HNSW iterative scan + `tsvector` GIN + Reciprocal Rank Fusion + cross-encoder reranker)
- **Single-Call Tagged Generation & Citation Verification** (official `google-genai` SDK returns a first-line tag — `ANSWER`, `CHAT`, `NOT_FOUND`, or `TICKET` — followed by plain-text grounded streaming, post-stream `[chunk_id]` verification, and a strict 5-component typed **Server-Driven UI** contract)
- **Human-in-the-Loop (HITL) Action Approvals** (server-persisted pending approvals, RBAC verification, `SELECT ... FOR UPDATE` + unique idempotency constraints, full audit log)
- **Production Controls** (role-scoped Redis semantic cache, multi-turn contextual query rewriting, per-query latency/cost telemetry, rate limiting, production upload lock, and zero-LLM PR CI)

---

## Architecture

```mermaid
flowchart TD
    UI["React Chat UI (SDUI)"] -->|"1. Question + JWT"| API["FastAPI Backend"]
    API -->|"2. Rate limits & cache"| Redis["Redis"]
    API -->|"3. Permission-filtered search"| PG["PostgreSQL (pgvector + FTS)"]
    PG -->|"Top candidates"| Rerank["Local Reranker (top 5)"]
    Rerank -->|"Top 5 chunks + doc titles"| Gemini["Gemini API"]
    Gemini -->|"ANSWER / CHAT / NOT_FOUND / TICKET"| API
    API -->|"4. Verify citations & save logs"| PG
    API -->|"5. Stream UI events"| UI
    UI -.->|"6. Approve ticket (if TICKET)"| API
```

> **In short:** Every request is checked against the user's JWT permissions inside PostgreSQL first. Only allowed chunks are sent to Gemini, which returns a single tag (`ANSWER`, `CHAT`, `NOT_FOUND`, or `TICKET`). FastAPI strips the tag, verifies every citation, saves logs/approvals, and streams safe JSON components back to the UI. *(In dev only, an optional Redis worker indexes uploaded docs into PostgreSQL.)*

---

## What Is Built

| Area | Details |
|---|---|
| **Auth & Isolation** | JWT authentication carrying `workspace_id` and `roles` (`public_employee`, `engineer`, `admin`). Short 60-minute expiry, Redis login rate limiting (10 failed attempts / 15 min per `(IP, email)`), and cross-workspace isolation on every protected endpoint. |
| **Async Document Ingestion** | Redis-queued ingestion worker with SHA-256 `content_hash` idempotency, tokenizer-counted chunking via `BAAI/bge-small-en-v1.5` (hard 400-token cap), and local 384-dim ONNX embeddings. In production (`ENV=production`), uploads are disabled (`403`) and the Upload Doc button is hidden because no worker is deployed. |
| **Hybrid Retrieval** | SQL pre-filtered `pgvector` cosine search (`SET LOCAL hnsw.iterative_scan = relaxed_order;`) + PostgreSQL `tsvector` full-text search merged via Reciprocal Rank Fusion (`k=60`). Optional cross-encoder reranking with `Xenova/ms-marco-MiniLM-L-6-v2` is controlled by `ENABLE_RERANKER` (defaults to `false`). |
| **Multi-Turn Query Rewriting** | Accepts up to 3 recent turns (6 messages, 600 chars each, including `(no answer found)` for abstained turns) and rewrites follow-ups into standalone search queries via `gemini-3.5-flash-lite` (5s timeout, fallback to original query) only when `history` is non-empty. |
| **Single-Call Tagged Generation** | Retrieves authorized chunks + all readable document titles for the user, then makes **one** Gemini call whose first line is `ANSWER`, `CHAT`, `NOT_FOUND`, or `TICKET`. Buffers and strips the tag line before streaming; retries once on transient `503`/`429`/timeout before any text is sent. |
| **Role-Scoped Semantic Cache** | Redis cache partitioned by `semcache:{workspace_id}:{roles_hash}` (cosine `>= 0.95`). Writes **only** for `ANSWER` replies with `>= 1` verified citation and `0` dropped hallucinated IDs. Ticket-creation requests bypass lookup and write. |
| **Typed 5-Component SDUI** | Versioned Pydantic v2 + TypeScript discriminated union (`schema_version: "1.0"`): `answer`, `citation_list`, `abstain_notice`, `approval_card`, and `error` — with safe fallback rendering and zero raw HTML injection. |
| **Governed Ticket Approvals** | Asking to create a ticket (`TICKET` tag or deterministic action regex) never executes directly. It persists a `PENDING` row in `approval_requests`, logs `APPROVAL_PROPOSED`, and emits an `approval_card`. Only `engineer`/`admin` users in the same workspace can confirm or reject; duplicate confirmations create exactly one ticket. |
| **CI & Evaluation** | Fast, free GitHub Actions PR CI (`.github/workflows/ci.yml`) with **zero Gemini API calls** running PostgreSQL (`pgvector:0.8.0-pg16`), Redis, **61** pytest checks, retrieval eval gates, and frontend build. |

---

## Verified Benchmark Results

### Retrieval (`evals/test.json`, Clean 16-Document Corpus)
*Retrieval `Recall@5` and `MRR` are measured on the **51 answerable** held-out questions. RBAC leakage is tested on **9 restricted non-admin probes**.*

| Mode | Recall@5 (n=51) | MRR (n=51) | RBAC Leaks (n=9) | Avg Latency (ms) |
|---|---:|---:|---:|---:|
| `vector` | 1.0000 | 0.9608 | 0/9 | 47.5 |
| `hybrid` | 1.0000 | 0.9902 | 0/9 | 45.2 |
| `hybrid_rerank` | 1.0000 | 0.9902 | 0/9 | 1139.4 |

### Hard Distractor Retrieval (`evals/datasets/`, 216 Documents, 108 Questions)
*Synthetic benchmark spanning 3 workspaces (`ws_acme`, `ws_cloud`, `ws_global`), 5 roles (`employee`, `manager`, `hr`, `finance`, `admin`), 2024/2025/2026 versioned policies, US/India/EU regional conflicts, and confusable acronym tiers (`78` answerable + `30` RBAC negative probes).*

| Mode | Recall@5 | MRR | p50 Latency (ms) | p95 Latency (ms) | RBAC Leaks |
|---|---:|---:|---:|---:|---:|
| `vector` | 1.0000 | 1.0000 | 34.9 | 53.4 | 0/30 |
| `hybrid` | 1.0000 | 0.9808 | 40.2 | 75.4 | 0/30 |
| `hybrid_rerank` | 1.0000 | 1.0000 | 963.5 | 1230.0 | 0/30 |

On templated synthetic queries, dense `vector` search hits `1.0000` MRR while `hybrid` dips slightly to `0.9808` because `tsvector` shares boilerplate tokens across versioned policies. `hybrid_rerank` recovers `1.0000` MRR, but at a ~24× latency penalty (`963.5 ms` vs. `40.2 ms` p50), which is why `ENABLE_RERANKER` defaults to `false`.

### Full Single-Call Tagged Generation (`evals/test.json`, `n=70`, `gemini-3.5-flash-lite`)
*Measured on the new single-call pipeline (no reranker-score abstention gate). Note: `test.json`'s earlier reranker-gate failures were already inspected prior to this run.*

| Metric | Result |
|---|---|
| **Correct Refusals (all unanswerable)** | **19/19 (100.00%)** (`10/10` out-of-scope + `9/9` non-admin RBAC) |
| **Answerable Pass Rate (`ANSWER` tag)** | **51/51 (100.00%)** (`51/51` with `>= 1` verified citation) |
| **Citation Validity** | **56/56 (100.00%)**, `0` dropped hallucinated IDs |
| **Errors** | `0` |
| **Latency** | avg retrieval `1193.4 ms`, avg LLM `2164.0 ms`, avg total `3357.5 ms`, p95 total `6343.2 ms` |

- **Semantic cache benchmark (retrieval + cache-write only, excluding Gemini generation time):** `1980.0 ms` cold miss (`rerank_ms`: `1903.1 ms` / `96.1%`) vs. `41.6 ms` warm semantic cache hit (`2/5` hits on paraphrased pairs).

See [evals/report.md](evals/report.md) for the `dev.json` tuning run, the 15-row live acceptance table, and [ADR.md](ADR.md) for architectural tradeoffs.

---

## Project Structure

```text
app/
  api/          # FastAPI routes (auth, documents, retrieval, query, approvals, metrics)
  core/         # Settings (postgresql:// normalization), production validation, JWT & bcrypt security
  db/           # Async SQLAlchemy models, session, SQL migration runner
  llm/          # Official google-genai single-call tagged client, query rewriter, citation verifier
  retrieval/    # SQL pre-filtered vector + tsvector search, RRF, cross-encoder reranker
  schemas/      # Pydantic v2 models including the 5-component SDUI contract
  services/     # Tokenizer chunker, embeddings, queue, ingestion, approvals, semantic cache, telemetry
  workers/      # Async Redis document ingestion worker
data/corpus/    # Engineering & Company Handbook (ws_eng, ws_ops; 6 admin-only + 2 role guides)
evals/          # dev.json, test.json, multiturn.json, benchmark & acceptance scripts, report.md
frontend/       # Vite + React + TypeScript SDUI chat UI, Ops & Audit drawer, conditional Upload Doc modal
migrations/     # Numbered SQL migrations (001–004)
tests/          # 61 automated pytest tests running against isolated querygate_test DB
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

### 3. Install dependencies, run Alembic migrations, and seed the corpus
```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.venv\Scripts\alembic.exe upgrade head
.venv\Scripts\python.exe -m app.services.seed
```
*(The Redis ingestion worker now uses Redis Streams with consumer groups, `XACK`, and `XAUTOCLAIM` crash recovery. Check migration state anytime with `alembic current`. PostgreSQL Row-Level Security policies are enabled via Alembic revision `0002_enable_rls` for non-superuser app roles using `app.workspace_id` and `app.user_roles` session GUCs.)*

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

Optional background ingestion worker (needed for live file uploads in development):
```powershell
.venv\Scripts\python.exe -m app.workers.ingestion_worker
```

---

## Running Tests & Evaluations

```powershell
# Full automated test suite (61 tests on isolated querygate_test DB)
.venv\Scripts\python.exe -m pytest -v

# Retrieval benchmark (Vector vs. Hybrid vs. Hybrid + Rerank — zero Gemini calls)
.venv\Scripts\python.exe evals/run_retrieval_eval.py

# Live single-call tagged-generation eval on dev.json or test.json
.venv\Scripts\python.exe evals/run_answer_eval.py --dataset dev --show-failures
.venv\Scripts\python.exe evals/run_answer_eval.py --dataset test --show-failures

# Live 15-row acceptance test suite (against running backend on :8000)
.venv\Scripts\python.exe evals/run_acceptance_tests.py

# Cold-miss stage profiling & Redis semantic cache benchmark
.venv\Scripts\python.exe evals/run_cache_benchmark.py

# Frontend TypeScript check & production build
Set-Location frontend
npm run build
```

---

## Documentation

- [ADR.md](ADR.md) — Architectural decision records and tradeoffs
- [evals/report.md](evals/report.md) — Full benchmark results, acceptance tests, and resume summary
