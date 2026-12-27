# Engineering Roles, Access Levels & Daily Workflow Guide

This guide explains what each role in the Engineering workspace (`ws_eng`) can access inside QueryGate, how workspace isolation works, and what your typical daily workflow looks like.

## Role & Access Matrix (`ws_eng`)

- **Public Employee (`public_employee`):**
  - Can read general engineering onboarding guides, Git/PR standards, and this roles guide.
  - Cannot view production deployment runbooks, API rate-limit internals, on-call escalation sheets, PostgreSQL maintenance guides, or incident postmortems.
  - Cannot confirm or reject ticket approval cards, upload new documents, or view raw workspace query logs.
- **Engineer (`engineer`):**
  - Has all `public_employee` access plus production deployment runbooks, API gateway policies, on-call escalation procedures, PostgreSQL maintenance guides, and non-restricted incident postmortems.
  - Can confirm or reject `create_ticket` approval requests inside `ws_eng` and view their own tickets and audit entries.
  - Cannot view `admin`-only documents (break-glass DB credentials, restricted security postmortems, KMS/HSM ceremonies), upload documents, or access raw query telemetry across other users.
- **Admin (`admin`):**
  - Has full document read access inside `ws_eng`, including restricted security and credential policies.
  - Can upload and index new documents (`POST /documents/ingest`, up to 1 MB) with explicit role restrictions.
  - Can view workspace-wide tickets, audit logs, and detailed query logs inside the **Ops & Audit** drawer.

## Workspace Isolation

Every account belongs strictly to one workspace (`ws_eng` or `ws_ops`). You can never read documents, confirm approvals, view tickets, or hit cached answers from another workspace—even if you know a document or approval ID.

## Typical Daily Workflow

1. **Morning check-in (09:30 PT):** Review `#eng-standup`, open pull requests assigned to you, and any overnight PagerDuty or staging alerts in `#eng-deploys`.
2. **Feature & bug work:** Create a short-lived branch (`feat/...` or `fix/...`), keep PRs under 400 lines, and run `pytest` locally before requesting review.
3. **Code reviews:** Respond to standard PR reviews within 24 hours and Sev-1/Sev-2 hotfix PRs within 2 hours.
4. **Incident & rollback follow-through:** During active incidents, post updates in `#incident-bridge` (Sev-1: every 15 minutes) and document every production rollback in `#eng-deploys` with a link to the follow-up ticket.
5. **Using QueryGate safely:** Ask questions grounded in your authorized docs, use *"What documents can I access?"* to check your current permissions, and ask QueryGate to create a ticket when a follow-up action requires team approval. Do not paste real secrets or personal customer data into shared demo environments.

## Requesting Additional Access

Submit an IT access ticket with manager approval and business justification if you need `engineer` or `admin` permissions. Temporary break-glass production database access is reserved strictly for dual-approved Sev-1 incidents.
