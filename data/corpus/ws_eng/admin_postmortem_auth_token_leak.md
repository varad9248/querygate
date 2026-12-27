# Restricted Postmortem: Auth Token Signing Key Rotation (ADMIN ONLY)

**Classification:** Restricted — `admin` role only. Internal security incident record SEC-2025-041.

## Incident Summary

On 2025-11-04, an automated secret scanner detected a staging JWT HMAC signing key (`staging-jwt-2025q3`) accidentally committed to a private diagnostic script. Production signing keys were not exposed, and zero unauthorized production tokens were minted. However, because the staging key shared a derivation prefix with legacy dev tooling, the Security team executed a precautionary dual-environment key rotation.

## Root Cause & Blast Radius

A legacy onboarding script bypassed the `.gitignore` template by writing `.env.backup` inside the repository root. Pre-commit hooks only scanned `.env` and `*.pem` files at the time. During the 12-hour window before rotation completed, 43 staging user sessions were invalidated and re-authenticated.

## Corrective Controls

1. Replaced the shared HMAC prefix with independent cryptographically random 512-bit keys per environment (`JWT_SECRET_DEV`, `JWT_SECRET_STAGE`, `JWT_SECRET_PROD`).
2. Expanded secret-scanning rules to block `.env.*` backups across all branches via CI and push protection.
3. Mandated quarterly key rotation rehearsals owned by the Security Admin group.
