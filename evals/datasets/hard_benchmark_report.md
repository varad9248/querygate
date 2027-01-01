# Hard 216-Document Retrieval Benchmark (`evals/datasets/`)

- **Corpus:** 216 documents across 3 workspaces (`ws_acme`, `ws_cloud`, `ws_global`) and 5 roles (`employee`, `manager`, `hr`, `finance`, `admin`)
- **Questions:** 108 total (78 answerable, 30 RBAC negative probes)
- **Hard distractors:** 2024/2025/2026 versioned policies, US/India/EU regional conflicts, confusable acronyms/tiers (`QGS-*`, `ARC-*`, `IAM-*`, `DR-*`, `KMS-*`, `SLA-*`)
- **Database:** isolated `querygate_hard_eval` (`pgvector` v0.8.0+ + `tsvector` GIN, `top_k=5`)

| Mode | Recall@5 | MRR | p50 Latency (ms) | p95 Latency (ms) | RBAC Leaks |
|---|---:|---:|---:|---:|---:|
| `vector` | 1.0000 | 1.0000 | 34.9 | 53.4 | 0/30 |
| `hybrid` | 1.0000 | 0.9808 | 40.2 | 75.4 | 0/30 |
| `hybrid_rerank` | 1.0000 | 1.0000 | 963.5 | 1230.0 | 0/30 |
