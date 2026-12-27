# Production DB Credentials & Break-Glass Policy (ADMIN ONLY)

**Classification:** Restricted — `admin` role only. Do not share or copy into public engineering channels.

## Credential Storage & Rotation

The production PostgreSQL superuser password (`pg_master_admin`) is stored exclusively in HashiCorp Vault under `secret/prod/postgres/breakglass`. Credentials rotate automatically every 30 days via a Vault dynamic rotation job. Application services never use superuser credentials; they authenticate using the least-privilege `querygate_app` role restricted to DML operations.

## Break-Glass Access Protocol

Break-glass access requires simultaneous approval from two `admin` engineers in `#sec-breakglass` and a valid Sev-1 incident ticket ID. Temporary credentials expire automatically after 45 minutes and cannot be renewed without a fresh dual approval. Every SQL statement executed during a break-glass session is streamed to the immutable WORM audit bucket `s3://qg-audit-worm-prod/db-breakglass/`.

## Emergency Kill Switch

If unauthorized database access is suspected, any on-call `admin` may invoke `vault lease revoke -prefix database/creds/breakglass` to terminate all active emergency sessions immediately and rotate the `querygate_app` connection secret.
