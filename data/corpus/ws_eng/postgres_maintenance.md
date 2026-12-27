# PostgreSQL Vacuum, Indexing & Backup Guide

QueryGate stores documents, role metadata, full-text search vectors (`tsvector`), and 384-dimensional `pgvector` embeddings in PostgreSQL 16 with `pgvector` v0.8.0+.

## Autovacuum Tuning

Heavy document ingestion and re-indexing generate dead tuples inside `document_chunks`. Production overrides autovacuum settings per table: `autovacuum_vacuum_scale_factor = 0.05` and `autovacuum_analyze_scale_factor = 0.02`. Monitor `pg_stat_user_tables` weekly and investigate if dead tuple ratios stay above 15% for more than 24 hours.

## Vector & Full-Text Indexing

The `document_chunks` table maintains two primary search indexes:
- A GIN index (`idx_chunks_search_vector`) on the stored generated `search_vector` column computed via `to_tsvector('english', content)`.
- An HNSW index (`idx_chunks_embedding_hnsw`) using `vector_cosine_ops` on the 384-dim `embedding` column.

Never mix embedding models inside `document_chunks`. Changing the embedding model requires creating a shadow column or re-embedding every document during a scheduled maintenance window. For `pgvector` v0.8.0+, iterative index scans (`hnsw.iterative_scan = relaxed_order`) allow heavily RBAC-filtered queries to continue traversing the HNSW graph until the requested top-K rows are satisfied without falling back to post-filtering in application code.

## Backups & Point-in-Time Recovery

Automated WAL archiving ships continuously to encrypted object storage with a 30-day retention window, allowing point-in-time recovery (PITR) to any second within the last month. Full base backups run nightly at 02:00 UTC. Every first Wednesday of the month, the Platform team executes an automated restore drill into an isolated staging VPC and validates row counts, hash checksums, and index integrity. The recovery time objective (RTO) is 30 minutes and the recovery point objective (RPO) is 5 minutes.

## Connection Pooling

Application pods connect through PgBouncer in transaction pooling mode with a maximum pool size of 100 server connections per cluster. Avoid holding long-lived transactions open during external network calls or embedding computation; always compute embeddings in Python workers before opening the database write transaction.
