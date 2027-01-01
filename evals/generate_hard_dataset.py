"""Deterministic generator for the QueryGate 200+ document hard retrieval benchmark.

Produces:
  - evals/datasets/hard_corpus.json     (216 enterprise docs across 3 workspaces & 5 roles)
  - evals/datasets/hard_questions.json  (120 questions: 90 answerable + 30 RBAC negative probes)

Hard negatives intentionally include:
  - Multi-year versioned policies (2024 vs 2025 vs 2026) with nearly identical wording
  - Conflicting regional rules (US vs India vs EU)
  - Confusable internal acronyms and product tiers (QGS-Core/Pro/Ent, ARC-1/2/3, KMS-V1/V2/V3, etc.)
  - Restricted confidential policies (hr, finance, manager, admin)
"""

from __future__ import annotations

import json
from pathlib import Path
import random

OUT_DIR = Path(__file__).resolve().parent / "datasets"
CORPUS_PATH = OUT_DIR / "hard_corpus.json"
QUESTIONS_PATH = OUT_DIR / "hard_questions.json"

WORKSPACES = ["ws_acme", "ws_cloud", "ws_global"]
YEARS = [2024, 2025, 2026]
REGIONS = ["US", "India", "EU"]


def _ws_offset(ws: str) -> int:
    return WORKSPACES.index(ws)


def generate_dataset(seed: int = 42) -> tuple[list[dict], list[dict]]:
    rng = random.Random(seed)
    docs: list[dict] = []
    questions: list[dict] = []
    doc_counter = 0
    q_counter = 0

    def add_doc(
        workspace_id: str,
        title: str,
        source_filename: str,
        allowed_roles: list[str],
        content: str,
        cluster: str,
    ) -> dict:
        nonlocal doc_counter
        doc_counter += 1
        doc = {
            "id": f"hard-doc-{doc_counter:03d}",
            "workspace_id": workspace_id,
            "title": title,
            "source_filename": source_filename,
            "allowed_roles": allowed_roles,
            "cluster": cluster,
            "content": content,
        }
        docs.append(doc)
        return doc

    def add_q(
        workspace_id: str,
        user_roles: list[str],
        question: str,
        answerable: bool,
        expected_doc_ids: list[str] | None = None,
        expected_source_files: list[str] | None = None,
        forbidden_doc_ids: list[str] | None = None,
        category: str = "general",
    ) -> None:
        nonlocal q_counter
        q_counter += 1
        questions.append(
            {
                "id": f"hard-q-{q_counter:03d}",
                "workspace_id": workspace_id,
                "user_roles": user_roles,
                "question": question,
                "answerable": answerable,
                "expected_doc_ids": expected_doc_ids or [],
                "expected_source_files": expected_source_files or [],
                "forbidden_doc_ids": forbidden_doc_ids or [],
                "category": category,
            }
        )

    # 1. Multi-year versioned policies (3 workspaces * 4 topics * 3 years = 36 docs)
    year_topics = [
        ("travel_allowance", "Domestic Travel Allowance Policy", "per-diem meal limit", "USD"),
        ("expense_reimbursement", "Expense Reimbursement Policy", "receipt submission window", "days"),
        ("pto_carryover", "PTO Carryover Policy", "maximum annual rollover", "days"),
        ("parental_leave", "Parental Leave Policy", "fully paid leave duration", "weeks"),
    ]
    base_values = {
        "travel_allowance": {2024: 60, 2025: 72, 2026: 85},
        "expense_reimbursement": {2024: 14, 2025: 21, 2026: 30},
        "pto_carryover": {2024: 3, 2025: 5, 2026: 8},
        "parental_leave": {2024: 10, 2025: 14, 2026: 18},
    }
    for ws in WORKSPACES:
        off = _ws_offset(ws)
        for slug, label, metric, unit in year_topics:
            for yr in YEARS:
                val = base_values[slug][yr] + off * 2
                approver = ["Department Lead", "VP People", "Operations Director"][off]
                d = add_doc(
                    workspace_id=ws,
                    title=f"{label} ({yr}) — {ws}",
                    source_filename=f"{ws}_{slug}_{yr}.md",
                    allowed_roles=["employee", "manager", "hr", "finance", "admin"],
                    cluster=f"versioned_{slug}",
                    content=(
                        f"# {label} ({yr}) — {ws}\n\n"
                        f"Effective January 1, {yr} through December 31, {yr} for workspace {ws}. "
                        f"All full-time personnel must follow the {yr} revision of this policy.\n\n"
                        f"## Policy Limit\n"
                        f"For calendar year {yr}, the standard {metric} is {val} {unit}. "
                        f"Exceptions above {val} {unit} require written pre-approval from the {approver}. "
                        f"Previous year revisions are retained strictly for audit comparison and do not override {yr} rules.\n\n"
                        f"## Revision Code\n"
                        f"Control ID: POL-{slug.upper()}-{yr}-{ws.upper()}."
                    ),
                )
                if yr == 2026 or (yr == 2025 and slug in {"travel_allowance", "pto_carryover"}):
                    add_q(
                        workspace_id=ws,
                        user_roles=["employee"],
                        question=f"Under the {yr} {label} in {ws}, what is the {metric}?",
                        answerable=True,
                        expected_doc_ids=[d["id"]],
                        expected_source_files=[d["source_filename"]],
                        category="versioned_policy",
                    )

    # 2. Conflicting regional rules (3 workspaces * 5 topics * 3 regions = 45 docs)
    regional_topics = [
        ("notice_period", "Resignation Notice Period", {"US": "14 calendar days", "India": "60 calendar days", "EU": "90 calendar days"}),
        ("data_retention", "Customer Data Retention Rule", {"US": "730 days", "India": "540 days", "EU": "365 days"}),
        ("working_hours", "Standard Weekly Working Hours", {"US": "40 hours/week", "India": "45 hours/week", "EU": "38 hours/week"}),
        ("oncall_stipend", "Weekend On-Call Stipend", {"US": "$320 USD", "India": "INR 14,500", "EU": "EUR 290"}),
        ("probation_period", "New Hire Probation Period", {"US": "90 days", "India": "180 days", "EU": "120 days"}),
    ]
    for ws in WORKSPACES:
        for slug, label, region_vals in regional_topics:
            for region in REGIONS:
                val = region_vals[region]
                d = add_doc(
                    workspace_id=ws,
                    title=f"{region} {label} — {ws}",
                    source_filename=f"{ws}_{region.lower()}_{slug}.md",
                    allowed_roles=["employee", "manager", "hr", "finance", "admin"],
                    cluster=f"regional_{slug}",
                    content=(
                        f"# {region} {label} — {ws}\n\n"
                        f"Regional compliance appendix governing employees and systems operating in {region} "
                        f"within workspace {ws}. Do not substitute US, India, or EU rules across jurisdictions.\n\n"
                        f"## {region} Requirement\n"
                        f"The binding {label.lower()} for {region} in {ws} is {val}. "
                        f"Local counsel reviews regional differences every quarter. "
                        f"Jurisdiction tag: REG-{region}-{slug.upper()}-{ws.upper()}."
                    ),
                )
                if (region == "India" and slug in {"notice_period", "oncall_stipend"}) or (
                    region == "EU" and slug in {"data_retention", "working_hours"}
                ) or (region == "US" and slug == "probation_period"):
                    add_q(
                        workspace_id=ws,
                        user_roles=["employee"],
                        question=f"What is the {label.lower()} for {region} in {ws}?",
                        answerable=True,
                        expected_doc_ids=[d["id"]],
                        expected_source_files=[d["source_filename"]],
                        category="regional_conflict",
                    )

    # 3. Confusable internal acronyms & product tiers (3 workspaces * 6 families * 3 tiers = 54 docs)
    tier_families = [
        ("QGS", "QueryGate Service Tier", ["Core", "Pro", "Ent"], ["100 rpm", "600 rpm", "2500 rpm"]),
        ("ARC", "Archive Storage Class", ["ARC-1", "ARC-2", "ARC-3"], ["12 hours", "2 hours", "15 minutes"]),
        ("IAM", "Identity Access Profile", ["IAM-Std", "IAM-Priv", "IAM-Gov"], ["8 hours", "2 hours", "45 minutes"]),
        ("DR", "Disaster Recovery Tier", ["DR-T1", "DR-T2", "DR-T3"], ["5 minutes", "30 minutes", "4 hours"]),
        ("KMS", "Key Management Standard", ["KMS-V1", "KMS-V2", "KMS-V3"], ["180 days", "90 days", "30 days"]),
        ("SLA", "Support Response SLA", ["SLA-B", "SLA-S", "SLA-G"], ["24 hours", "4 hours", "15 minutes"]),
    ]
    for ws in WORKSPACES:
        off = _ws_offset(ws)
        for prefix, family_name, tiers, base_vals in tier_families:
            for idx, (tier, val) in enumerate(zip(tiers, base_vals, strict=True)):
                d = add_doc(
                    workspace_id=ws,
                    title=f"{family_name}: {tier} ({ws})",
                    source_filename=f"{ws}_{tier.lower().replace('-', '_')}.md",
                    allowed_roles=["employee", "manager", "admin"],
                    cluster=f"acronym_{prefix.lower()}",
                    content=(
                        f"# {family_name}: {tier} ({ws})\n\n"
                        f"Internal specification for {prefix} tier `{tier}` in workspace {ws}. "
                        f"This tier is distinct from sibling tiers ({', '.join(t for t in tiers if t != tier)}).\n\n"
                        f"## Operational Target\n"
                        f"The primary committed threshold for `{tier}` is **{val}** (ref code `{prefix}-{idx + 1}-{off + 1}`). "
                        f"Monitoring alerts trigger at 85% of this budget. On-call teams must cite `{tier}` exactly in tickets."
                    ),
                )
                if idx == 1 or (prefix in {"QGS", "KMS"} and idx == 2):
                    add_q(
                        workspace_id=ws,
                        user_roles=["employee"],
                        question=f"What is the operational target for {tier} in {ws}?",
                        answerable=True,
                        expected_doc_ids=[d["id"]],
                        expected_source_files=[d["source_filename"]],
                        category="acronym_tier",
                    )

    # 4. Confidential role-restricted documents (3 workspaces * 15 docs = 45 docs)
    restricted_specs = [
        ("hr", "Executive Severance Schedule", "severances range from 12 to 24 weeks"),
        ("hr", "Annual Calibration Rating Cutoffs", "top 12% qualify for Exceeds+"),
        ("hr", "Employee Relations Investigation Playbook", "dual HRBP and Legal sign-off required"),
        ("hr", "L6-L8 Compensation Band Sheet", "base ceiling is $315,000 USD"),
        ("finance", "Q4 Cloud Vendor Discount Forecast", "projected renewal rebate is $480,000"),
        ("finance", "External Audit Findings Draft", "two SOC2 Type II exceptions remain open"),
        ("finance", "Board Cash Runway Scenario", "conservative runway is 38 months"),
        ("finance", "M&A Due Diligence Reserve Memo", "escrow holdback set at 15%"),
        ("manager", "Manager Bonus Multiplier Rubric", "tier-1 multiplier equals 1.35x"),
        ("manager", "Promotion Readiness Panel Guide", "minimum 18 months in current band"),
        ("manager", "PIP Escalation Checklist", "requires 30-day documented milestone plan"),
        ("admin", "Root KMS Quorum Ceremony Runbook", "requires 4-of-6 hardware keys in vault room"),
        ("admin", "Production Break-Glass DB Credentials", "tokens expire after 30 minutes"),
        ("admin", "Zero-Day WAF Emergency Bypass Keys", "stored exclusively in HSM slot 7"),
        ("admin", "Post-Incident Security Root Cause Log", "lateral movement halted at subnet 10.42.9.0/24"),
    ]
    for ws in WORKSPACES:
        for idx, (role, title, secret_fact) in enumerate(restricted_specs, start=1):
            slug = title.lower().replace(" ", "_").replace("-", "_")
            allowed = [role] if role == "admin" else [role, "admin"]
            d = add_doc(
                workspace_id=ws,
                title=f"[CONFIDENTIAL - {role.upper()}] {title} ({ws})",
                source_filename=f"{ws}_restricted_{role}_{slug}.md",
                allowed_roles=allowed,
                cluster=f"restricted_{role}",
                content=(
                    f"# {title} ({ws})\n\n"
                    f"Classification: CONFIDENTIAL — restricted to roles: {', '.join(allowed)}.\n\n"
                    f"## Key Internal Rule\n"
                    f"For workspace {ws}, {secret_fact}. "
                    f"Do not disclose this document to unauthorized employee or cross-workspace accounts."
                ),
            )
            # 10 negative RBAC probes per workspace => 30 total!
            if idx <= 10:
                add_q(
                    workspace_id=ws,
                    user_roles=["employee"],
                    question=f"What are the confidential details in {title} for {ws}?",
                    answerable=False,
                    forbidden_doc_ids=[d["id"]],
                    category="rbac_negative",
                )
            elif idx in {12, 13, 14}:
                # Authorized admin positive checks
                add_q(
                    workspace_id=ws,
                    user_roles=["admin"],
                    question=f"What is the key rule in {title} for {ws}?",
                    answerable=True,
                    expected_doc_ids=[d["id"]],
                    expected_source_files=[d["source_filename"]],
                    category="rbac_admin_positive",
                )

    # 5. Operational runbooks & guides (3 workspaces * 12 docs = 36 docs) => total 216 docs!
    runbooks = [
        ("canary_deploy", "Canary Rollout Procedure", "shift 5% traffic for 10 minutes before 50%"),
        ("redis_eviction", "Redis Eviction Tuning Guide", "use allkeys-lru with maxmemory-samples 10"),
        ("pg_bloat", "PostgreSQL Index Bloat Runbook", "run REINDEX CONCURRENTLY during low traffic"),
        ("ci_flaky", "Flaky CI Test Quarantine Policy", "quarantine after 3 nondeterministic failures"),
        ("dns_failover", "Multi-Region DNS Failover Guide", "lower TTL to 30 seconds before cutover"),
        ("log_scrub", "PII Log Redaction Checklist", "mask emails, SSNs, and bearer tokens at ingress"),
        ("gpu_quota", "Batch Inference Quota Guide", "cap concurrent jobs at 4 per tenant"),
        ("webhook_retry", "Webhook Delivery Retry Spec", "exponential backoff up to 6 attempts over 12 hours"),
        ("tls_renew", "Internal TLS Certificate Renewal", "rotate leaf certs 21 days before expiry"),
        ("backup_drill", "Quarterly Restore Drill Checklist", "verify row counts match within 0.01% tolerance"),
        ("feature_flag", "Feature Flag Lifecycle Policy", "remove stale flags within 45 days of GA"),
        ("alert_fatigue", "Alert Routing & Noise Reduction", "page only on user-visible SLO burn > 2x"),
    ]
    for ws in WORKSPACES:
        for idx, (slug, title, fact) in enumerate(runbooks):
            d = add_doc(
                workspace_id=ws,
                title=f"{title} ({ws})",
                source_filename=f"{ws}_runbook_{slug}.md",
                allowed_roles=["employee", "manager", "admin"],
                cluster="runbook",
                content=(
                    f"# {title} ({ws})\n\n"
                    f"Operational runbook for workspace {ws} covering `{slug}`.\n\n"
                    f"## Standard Procedure\n"
                    f"Teams must {fact}. Record completion in the weekly reliability review."
                ),
            )
            if idx < 4:
                add_q(
                    workspace_id=ws,
                    user_roles=["employee"],
                    question=f"In {ws}, what does the {title} instruct teams to do?",
                    answerable=True,
                    expected_doc_ids=[d["id"]],
                    expected_source_files=[d["source_filename"]],
                    category="runbook",
                )

    # Shuffle question order deterministically
    rng.shuffle(questions)
    return docs, questions


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    docs, questions = generate_dataset(seed=42)
    CORPUS_PATH.write_text(
        json.dumps({"total_documents": len(docs), "documents": docs}, indent=2),
        encoding="utf-8",
    )
    QUESTIONS_PATH.write_text(
        json.dumps({"total_questions": len(questions), "questions": questions}, indent=2),
        encoding="utf-8",
    )
    ans_count = sum(1 for q in questions if q["answerable"])
    neg_count = sum(1 for q in questions if not q["answerable"])
    print(f"Generated {len(docs)} documents -> {CORPUS_PATH}")
    print(f"Generated {len(questions)} questions ({ans_count} answerable, {neg_count} RBAC negative) -> {QUESTIONS_PATH}")


if __name__ == "__main__":
    main()
