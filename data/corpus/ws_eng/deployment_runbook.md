# Production Deployment Runbook

Production deployments execute continuously after merges to `main`, gated by automated canary health checks. Manual deploys are reserved for approved rollback or emergency hotfix scenarios.

## Standard Release Steps

1. Confirm the CI pipeline on `main` is green and all retrieval regression tests passed.
2. Trigger the `deploy-prod` workflow, which rolls out 10% canary traffic for 10 minutes.
3. Monitor HTTP 5xx error rate (must stay below 0.5%) and p95 API latency (must stay below 450 ms).
4. If metrics remain healthy, promote automatically to 50% and then 100% traffic.

## Change Freeze Windows

No non-critical production deployments are permitted on Fridays after 14:00 PT or during scheduled peak-traffic events. Exceptions require written sign-off from the VP of Engineering and the active Incident Commander.

## Rollback Procedure

To roll back a faulty release, run `kubectl rollout undo deployment/querygate-api -n prod` or trigger the `rollback-prod` workflow with the previous immutable image SHA. Verify `/health` returns `200 OK` and database connections stabilize within 5 minutes. Document every rollback in `#eng-deploys` with a link to the follow-up bug ticket.
