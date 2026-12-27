# Engineering Onboarding Guide

Welcome to the QueryGate Engineering team. During your first week, complete all environment setup steps and verify access to source control, staging dashboards, and internal documentation.

## Day 1 Access Checklist

Submit an IT access ticket before noon on Day 1 to request membership in the `engineering-all` group. Once approved, you receive read access to the monorepo, staging logs, and the `#eng-help` Slack channel. Hardware security keys (YubiKey 5C) are mandatory for SSO and SSH certificate issuance.

## Local Development Environment

Install Python 3.12 via `uv`, Docker Desktop, and Node.js 20 LTS. Clone the primary repository and run `docker compose up -d` to launch local PostgreSQL (with `pgvector` 0.8.0+) and Redis instances. Copy `.env.example` to `.env` and never commit secrets or personal API keys to Git.

## First Pull Request Goal

Every new engineer pairs with an onboarding buddy during Week 1 to ship a small, well-tested pull request—typically a documentation improvement, lint fix, or unit test addition. Before opening your PR, run `pytest` locally and confirm all checks pass.

## Architecture Overview Sessions

Live walkthroughs covering ingestion pipelines, permission-aware SQL retrieval, and incident response happen every Tuesday at 10:00 AM PT. Recordings are archived in the internal Engineering Wiki under `onboarding/recordings`.
