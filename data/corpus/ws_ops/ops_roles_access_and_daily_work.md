# Operations Roles, Access Levels & Daily Workflow Guide

This guide describes employee roles, data access permissions, and day-to-day operational responsibilities inside the Operations workspace (`ws_ops`).

## Role & Access Matrix (`ws_ops`)

- **Public Employee (`public_employee`):**
  - Can read company-wide policies including PTO and sick leave, travel and expense reimbursement, acceptable use and phishing reporting, and this roles guide.
  - Cannot view confidential compensation bands, SOC 2 audit remediation logs, or vendor enterprise discount agreements.
  - Cannot approve/reject action cards, upload documents, or view raw workspace query logs.
- **Admin (`admin`):**
  - Has full read access to `ws_ops` documents, including restricted Finance, People Ops, and SOC 2 compliance records.
  - Can upload and index new `ws_ops` policy documents with role-based permissions.
  - Can review workspace-wide approvals, tickets, audit trails, and query metrics.

## Workspace Separation

Operations (`ws_ops`) and Engineering (`ws_eng`) workspaces are strictly isolated at the database and cache layers. Operations staff cannot view Engineering runbooks or approvals, and Engineering staff cannot view Operations HR or vendor billing documents.

## Typical Daily Workflow

1. **Inbox & policy triage:** Check the HR and Finance queues for PTO requests (respond within 2 business days), expense reports (reimbursed on the next semi-monthly payroll cycle), and equipment stipend inquiries.
2. **Security & compliance habits:** Report any suspicious email or MFA prompt immediately to `security@querygate.local`, keep full-disk encryption enabled, and use FIDO2 hardware keys or passkeys instead of SMS 2FA.
3. **Expense & vendor approvals:** Direct managers review expenses under $500; Finance Director sign-off is required at or above $500. Submit receipts within 30 calendar days of the transaction date.
4. **Weekly wrap-up:** Verify pending access tickets and policy questions are logged and closed before Friday end-of-day.
5. **Checking your access:** Ask *"What documents can I access?"* in QueryGate anytime to confirm your active workspace, roles, and readable documents.
