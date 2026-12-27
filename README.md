# QueryGate — Permission-Aware Enterprise RAG + Governed Action Platform

QueryGate is a from-scratch, modular-monolith Backend + AI system built with **FastAPI, PostgreSQL (`pgvector` 0.8.0+ & `tsvector`), Redis, Gemini API (`google-genai`), local ONNX embeddings/reranking, and React/TypeScript**.

It enforces **SQL-level RBAC** (zero post-filtering), **hybrid retrieval + cross-encoder reranking**, **deterministic abstention & evaluation gates**, **human-in-the-loop (HITL) approvals** with idempotent execution, and a strict **5-component Server-Driven UI (SDUI)** contract.

---

## Architecture

```mermaid
flowchart LR
    UI["React + TS SDUI Client"] -->|"JWT + SSE"| API["FastAPI Modular Monolith"]
    API -->|"LPUSH / BRPOP"| Redis["Redis Ingestion Queue"]
    Redis --> Worker["Async Ingestion Worker"]
    Worker -->|"bge-small-en-v1.5 tokenizer (<=400 tok) + 384d embed"| PG["PostgreSQL 16 (pgvector 0.8+ & tsvector)"]
    API -->|"SQL pre-filtered HNSW + FTS (RRF k=60)"| PG
    API -->|"Cross-encoder rerank"| Rerank["ms-marco-MiniLM-L-6-v2"]
    Rerank -->|"Score < dev threshold"| Abstain["SDUI abstain_notice (No LLM call)"]
    Rerank -->|"Grounded context"| Gemini["Gemini API (google-genai)"]
    Gemini -->|"answer deltas + post-stream citation_list"| UI
    API -->|"PENDING approval + audit_logs"| PG
    UI -->|"POST /approvals/:id/confirm (Idempotency-Key)"| API
```

---

## Measured Benchmark Results (`evals/test.json`, `n=70`, `top_k=5`)

*Retrieval `Recall@5` and `MRR` are computed strictly on the **51 answerable** held-out questions (`45` general + `6` admin-authorized). RBAC leakage is tested on the `9` restricted non-admin probes, and abstention is tested on all `19` unanswerable/restricted queries.*

| Mode | Recall@5 (n=51) | MRR (n=51) | RBAC Leaks (n=9) | Avg Latency (ms) |
|---|---:|---:|---:|---:|
| `vector` | 1.0000 | 0.9608 | 0/9 | 47.5 |
| `hybrid` | 1.0000 | 0.9902 | 0/9 | 45.2 |
| `hybrid_rerank` | 1.0000 | 0.9902 | 0/9 | 1139.4 |

- **Note on reranker role:** On this clean 16-document corpus, `hybrid` (`45.2 ms`) and `hybrid_rerank` (`1139.4 ms`) tied at `1.0000` Recall@5 and `0.9902` MRR, so the reranker's only remaining role here is abstention scoring.
- **Abstention Gate** (threshold **`-1.6258`**, tuned strictly on `evals/dev.json`):
  - **Correct Abstention Rate (all unanswerable on held-out `test.json`):** `19/19 (100.00%)` (`10/10` out-of-scope + `9/9` RBAC-restricted non-admin)
  - **Answerable Pass Rate:** `47/51 (92.16%)`

See [evals/report.md](evals/report.md) for full methodology and failure analyses, and [ADR.md](ADR.md) for architectural tradeoffs.

---

## 5-Step Local Quickstart (Local Development Server)

1. **Configure environment:**
   ```powershell
   Copy-Item .env.example .env
   # Add your GEMINI_API_KEY to .env (GEMINI_MODEL defaults to gemini-3.5-flash-lite)
   ```
2. **Start PostgreSQL (`pgvector:0.8.0-pg16`) and Redis:**
   ```powershell
   docker compose up -d
   ```
3. **Install dependencies, migrate, and seed the reproducible corpus:**
   ```powershell
   uv venv --python 3.12 .venv
   uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
   .venv\Scripts\python.exe -m app.services.seed
   ```
4. **Start the FastAPI backend:**
   ```powershell
   .venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
   ```
5. **Start the React + TypeScript SDUI frontend:**
   ```powershell
   Set-Location frontend
   npm install
   npm run dev
   ```
   Open `http://localhost:5173` and log in with a non-admin demo account (password: `password123`):
   - `alice.public@querygate.local` (`ws_eng`, `public_employee`)
   - `bob.eng@querygate.local` (`ws_eng`, `public_employee`, `engineer`)
   - `dan.public@querygate.local` (`ws_ops`, `public_employee`)

   *(Admin accounts `carol.admin@querygate.local` and `eve.admin@querygate.local` read their password from the `SEED_ADMIN_PASSWORD` environment variable and are intentionally not listed here.)*

Optional background ingestion worker:
```powershell
.venv\Scripts\python.exe -m app.workers.ingestion_worker
```

---

## Reproducing Tests & Evals

```powershell
# Full automated test suite (RBAC, HNSW EXPLAIN, idempotency, SDUI, approvals, telemetry)
.venv\Scripts\python.exe -m pytest -v

# Retrieval benchmark (Vector vs. Hybrid vs. Hybrid + Rerank) — zero Gemini calls
.venv\Scripts\python.exe evals/run_retrieval_eval.py

# Tune abstention threshold strictly on dev.json (30 questions)
.venv\Scripts\python.exe evals/tune_abstention.py

# Held-out abstention eval on test.json (70 questions; add --with-llm for live Gemini citation check)
.venv\Scripts\python.exe evals/run_answer_eval.py
```

---

## 3-Minute Demo Video Checklist

1. **(0:00–0:30)** Show `docker compose up -d` healthy services and the modular monolith layout (`api/`, `services/`, `retrieval/`, `llm/`, `workers/`, `schemas/`).
2. **(0:30–1:00)** Log in as `alice.public@querygate.local` (`public_employee`) and ask for an admin-only DB credential policy → show immediate `abstain_notice` with zero RBAC leakage.
3. **(1:00–1:40)** Log in as `bob.eng@querygate.local` (`engineer`), ask a runbook question → watch live SSE streaming `answer` + clickable verified `citation_list`.
4. **(1:40–2:20)** Ask `"Please create a high priority ticket to review deployment rollback steps"` → show the `PENDING` `approval_card`, click **Approve**, verify exactly one ticket created, and show `GET /audit-logs` + `GET /metrics/queries`.
5. **(2:20–3:00)** Show `pytest -v`, the `evals/run_retrieval_eval.py` benchmark table, and the zero-LLM GitHub Actions PR CI workflow (`.github/workflows/ci.yml`).
