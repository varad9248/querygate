# API Gateway & Rate Limiting Policy

All external traffic enters through the QueryGate API Gateway, which enforces TLS 1.3, JWT validation, request size caps, and token-bucket rate limits.

## Standard Rate Limits

- Authenticated `public_employee` tokens: 60 requests per minute per user, burst of 15.
- Authenticated `engineer` tokens: 120 requests per minute per user, burst of 30.
- Document ingestion endpoint (`POST /documents/ingest`): 10 uploads per minute per workspace, maximum file size 10 MB.
- Unauthenticated `/health` probes: 300 requests per minute per source IP.

## Response Headers & Backoff

When a client exceeds its quota, the gateway returns HTTP `429 Too Many Requests` with `Retry-After` (in seconds), `X-RateLimit-Limit`, and `X-RateLimit-Remaining` headers. Clients must implement exponential backoff with jitter starting at 500 ms and capped at 30 seconds.

## Exemption Requests

Load tests against staging or partner webhook integrations requiring elevated limits must file a ticket in the Platform team queue at least 3 business days in advance specifying target RPS and test window.
