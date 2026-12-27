# KMS Master Key & HSM Ceremony Runbook (ADMIN ONLY)

**Classification:** Restricted — `admin` role only.

## Overview

QueryGate encrypts all database backups, Vault unseal shards, and audit logs at rest using envelope encryption anchored to our Hardware Security Module (HSM) cluster (`hsm-prod-usw2-01`).

## Quorum Ceremony Requirements

Rotating or re-wrapping the root KMS master key requires a 3-of-5 quorum of designated Security Admins holding physical smart cards stored in the primary San Francisco and secondary Austin fireproof safes. Ceremonies are recorded on isolated air-gapped video and logged with SHA-256 tamper-evident transcripts.

## Annual Schedule

Routine root-key rotation ceremonies occur annually during the second Tuesday of January at 07:00 PT. Emergency unscheduled rotations can be triggered within 4 hours if any custodian smart card is reported lost or compromised.
