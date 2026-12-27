# On-Call Rotation & Incident Escalation Runbook

On-call shifts run weekly from Monday 09:00 PT to the following Monday 09:00 PT. Primary and secondary responders carry PagerDuty access and must acknowledge pages within their severity SLA.

## Severity Levels & SLAs

- **Sev-1 (Critical Outage):** Complete service unavailability, confirmed data loss, or RBAC security breach. Acknowledge within 5 minutes; page the Incident Commander and post updates every 15 minutes in `#incident-bridge`.
- **Sev-2 (Major Degradation):** Core API error rate above 5% or ingestion queue stalled for more than 20 minutes. Acknowledge within 15 minutes; update stakeholders every 30 minutes.
- **Sev-3 (Minor Issue):** Non-critical UI glitch or isolated worker retry spike with automatic recovery. Acknowledge within 2 business hours.

## Escalation Path

If the primary responder does not acknowledge within 5 minutes (Sev-1) or 15 minutes (Sev-2), PagerDuty automatically escalates to the secondary responder, and 10 minutes later to the Engineering Manager on call.

## Handoff Ritual

Every Monday at 09:30 PT, outgoing and incoming responders review open alerts, noisy monitors, and pending follow-up action items from the previous week's incidents.
