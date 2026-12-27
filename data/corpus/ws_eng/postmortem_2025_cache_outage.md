# Incident Postmortem: 2025-09 Redis Cache Outage

**Date:** 2025-09-18 | **Severity:** Sev-2 | **Duration:** 47 minutes | **Author:** Platform Reliability Team

## Summary

On September 18, 2025 at 14:12 UTC, the production Redis cluster used for the asynchronous document ingestion queue experienced sustained memory exhaustion (`OOM command not allowed`). New document uploads returned HTTP 500 or timed out while existing read traffic continued serving normally. No customer data was lost.

## Root Cause

A batch re-ingestion job submitted 18,000 large markdown payloads inline inside Redis queue messages instead of storing temporary blobs or streaming chunks. Combined with a missing TTL on completed job status hashes (`querygate:ingest:job:*`), Redis hit its 4 GB `maxmemory` cap with `noeviction` policy enabled.

## Remediation & Follow-Up Actions

1. Added a mandatory 24-hour TTL (`JOB_TTL_SECONDS = 86400`) on every Redis job status hash.
2. Configured CloudWatch/Prometheus alerts when Redis memory usage exceeds 70% (warning) or 85% (page).
3. Enforced a 10 MB upload cap at the API Gateway and batch rate limits of 10 uploads per minute per workspace.
4. Scheduled weekly chaos tests confirming ingestion workers recover cleanly after simulated Redis restarts.
