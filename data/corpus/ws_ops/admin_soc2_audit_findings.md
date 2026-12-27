# SOC 2 Type II Internal Audit Remediation Log (ADMIN ONLY)

**Classification:** Restricted — `admin` role only. External auditor reference: AUD-2026-019.

## Open High-Priority Findings

- **F-2026-04 (Access Reviews):** Quarterly RBAC role-membership reviews for `admin` accounts lacked timestamped CSV exports for Q3 2025. Remediation owner: Security Ops. Due date: 2026-02-15.
- **F-2026-07 (Log Retention):** Staging worker logs were retained for 45 days instead of the policy-mandated 90 days. Remediation completed in staging cluster `stg-usw2-01` pending auditor re-test.

## Passed Controls

CC6.1 (Logical Access), CC7.2 (System Monitoring), and CC8.1 (Change Management) passed initial sample testing with zero exceptions. Annual penetration test report from Sentinel Labs showed zero critical or high exploitable vulnerabilities.
