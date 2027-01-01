from datetime import datetime, timezone
import re
from typing import Any
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApprovalRequest, AuditLog, Ticket
from app.schemas.auth import CurrentUser
from app.schemas.sdui import CitationItem

APPROVER_ROLES = {"engineer", "admin"}

TICKET_INTENT_RE = re.compile(
    r"\b(?:create|open|file|raise|submit|log|make)\s+(?:a\s+|an\s+)?(?:[a-z0-9-]+\s+){0,3}ticket\b",
    re.IGNORECASE,
)

# Questions asking HOW/WHERE/WHEN to file a ticket are procedural knowledge, NOT action requests.
_PROCEDURAL_TICKET_QUESTION_RE = re.compile(
    r"\b(?:how\s+(?:do|can|should)\s+i|how\s+to|where\s+(?:do|can|should)\s+i|when\s+(?:do|should)\s+i|"
    r"explain\s+how\s+to|steps\s+to|process\s+(?:to|for)|procedure\s+(?:to|for))\b",
    re.IGNORECASE,
)

PRIORITY_RE = re.compile(r"\b(critical|high|medium|low)\b", re.IGNORECASE)


def detect_create_ticket_intent(query: str) -> bool:
    """Detect whether a user explicitly asks the assistant to create a ticket right now.

    Procedural questions like "How do I file a ticket?" return False.
    """
    if _PROCEDURAL_TICKET_QUESTION_RE.search(query):
        return False
    return bool(TICKET_INTENT_RE.search(query))


def build_ticket_payload(
    query: str,
    citations: list[CitationItem] | None = None,
) -> dict[str, Any]:
    """Construct a structured, validated ticket proposal payload from the query + citations."""
    priority_match = PRIORITY_RE.search(query)
    priority = priority_match.group(1).lower() if priority_match else "medium"
    if priority not in {"low", "medium", "high", "critical"}:
        priority = "medium"

    cleaned_title = query.strip()
    if len(cleaned_title) > 120:
        cleaned_title = cleaned_title[:117].rstrip() + "…"

    serialized_citations = [
        {
            "chunk_id": c.chunk_id,
            "document_id": c.document_id,
            "title": c.title,
            "source_filename": c.source_filename,
        }
        for c in (citations or [])
    ]

    description = f"Proposed from QueryGate request:\n{query.strip()}"
    if serialized_citations:
        sources = ", ".join(c["source_filename"] for c in serialized_citations)
        description += f"\n\nGrounded sources: {sources}"

    return {
        "title": cleaned_title,
        "description": description,
        "priority": priority,
        "citations": serialized_citations,
    }


def _record_audit(
    session: AsyncSession,
    *,
    workspace_id: str,
    user_id: uuid.UUID,
    action: str,
    resource_id: str,
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            workspace_id=workspace_id,
            user_id=user_id,
            action=action,
            resource_id=resource_id,
            metadata_=metadata or {},
        )
    )


async def propose_create_ticket(
    session: AsyncSession,
    *,
    user: CurrentUser,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
) -> ApprovalRequest:
    """Persist a PENDING create_ticket approval request and audit log. Never creates a ticket."""
    user_uuid = uuid.UUID(user.user_id)
    idem_key = idempotency_key or f"create_ticket:{user.workspace_id}:{uuid.uuid4()}"

    approval = ApprovalRequest(
        workspace_id=user.workspace_id,
        requested_by_user_id=user_uuid,
        tool_name="create_ticket",
        payload=payload,
        status="PENDING",
        idempotency_key=idem_key,
    )
    session.add(approval)
    await session.flush()

    _record_audit(
        session,
        workspace_id=user.workspace_id,
        user_id=user_uuid,
        action="APPROVAL_PROPOSED",
        resource_id=str(approval.id),
        metadata={
            "tool_name": approval.tool_name,
            "idempotency_key": approval.idempotency_key,
            "priority": payload.get("priority", "medium"),
        },
    )
    await session.commit()
    await session.refresh(approval)
    return approval


async def _verify_approver_access(
    session: AsyncSession,
    approval: ApprovalRequest | None,
    user: CurrentUser,
    attempted_action: str,
) -> None:
    if approval is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found",
        )

    user_uuid = uuid.UUID(user.user_id)
    if approval.workspace_id != user.workspace_id:
        _record_audit(
            session,
            workspace_id=user.workspace_id,
            user_id=user_uuid,
            action="APPROVAL_DENIED_RBAC",
            resource_id=str(approval.id),
            metadata={"reason": "workspace_mismatch", "attempted_action": attempted_action},
        )
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-workspace approval access is forbidden",
        )

    if not set(user.roles).intersection(APPROVER_ROLES):
        _record_audit(
            session,
            workspace_id=user.workspace_id,
            user_id=user_uuid,
            action="APPROVAL_DENIED_RBAC",
            resource_id=str(approval.id),
            metadata={
                "reason": "insufficient_role",
                "user_roles": user.roles,
                "attempted_action": attempted_action,
            },
        )
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only engineer or admin roles may approve or reject actions",
        )


async def confirm_approval(
    session: AsyncSession,
    *,
    approval_id: uuid.UUID,
    user: CurrentUser,
    provided_idempotency_key: str | None = None,
) -> tuple[ApprovalRequest, Ticket, bool]:
    """Confirm a pending approval and execute create_ticket exactly once.

    Uses SELECT ... FOR UPDATE plus UNIQUE(tickets.approval_request_id) so
    repeated or concurrent confirmations never create duplicate tickets.
    """
    user_uuid = uuid.UUID(user.user_id)

    stmt = (
        select(ApprovalRequest)
        .where(ApprovalRequest.id == approval_id)
        .with_for_update()
    )
    approval = (await session.execute(stmt)).scalar_one_or_none()
    await _verify_approver_access(session, approval, user, attempted_action="confirm")
    assert approval is not None

    if provided_idempotency_key and provided_idempotency_key != approval.idempotency_key:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Provided idempotency_key does not match approval request",
        )

    if approval.status == "REJECTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot confirm an approval request that has already been rejected",
        )

    # Idempotent replay if already executed
    if approval.status == "EXECUTED":
        existing_ticket = (
            await session.execute(
                select(Ticket).where(Ticket.approval_request_id == approval.id)
            )
        ).scalar_one()
        return approval, existing_ticket, True

    now = datetime.now(timezone.utc)
    approval.status = "APPROVED"
    approval.decided_by_user_id = user_uuid
    approval.decided_at = now
    _record_audit(
        session,
        workspace_id=approval.workspace_id,
        user_id=user_uuid,
        action="APPROVAL_CONFIRMED",
        resource_id=str(approval.id),
        metadata={"idempotency_key": approval.idempotency_key},
    )

    try:
        # DB-level unique constraint guarantees exactly-once ticket creation
        insert_ticket_stmt = (
            pg_insert(Ticket)
            .values(
                workspace_id=approval.workspace_id,
                approval_request_id=approval.id,
                title=str(approval.payload.get("title", "Untitled Ticket"))[:200],
                description=str(approval.payload.get("description", "")),
                priority=str(approval.payload.get("priority", "medium")).lower(),
                created_by_user_id=user_uuid,
            )
            .on_conflict_do_nothing(constraint="uq_tickets_approval_request_id")
            .returning(Ticket.id)
        )
        created_ticket_id = (await session.execute(insert_ticket_stmt)).scalar_one_or_none()

        idempotent_replay = created_ticket_id is None
        if idempotent_replay:
            ticket = (
                await session.execute(
                    select(Ticket).where(Ticket.approval_request_id == approval.id)
                )
            ).scalar_one()
        else:
            ticket = (
                await session.execute(select(Ticket).where(Ticket.id == created_ticket_id))
            ).scalar_one()
            _record_audit(
                session,
                workspace_id=approval.workspace_id,
                user_id=user_uuid,
                action="TICKET_CREATED",
                resource_id=str(ticket.id),
                metadata={
                    "approval_request_id": str(approval.id),
                    "priority": ticket.priority,
                    "title": ticket.title,
                },
            )

        approval.status = "EXECUTED"
        await session.commit()
        await session.refresh(approval)
        await session.refresh(ticket)
        return approval, ticket, idempotent_replay
    except Exception as exc:
        await session.rollback()
        # Re-lock and mark FAILED for safe retry
        failed_approval = (
            await session.execute(
                select(ApprovalRequest)
                .where(ApprovalRequest.id == approval_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if failed_approval is not None:
            failed_approval.status = "FAILED"
            _record_audit(
                session,
                workspace_id=failed_approval.workspace_id,
                user_id=user_uuid,
                action="APPROVAL_EXECUTION_FAILED",
                resource_id=str(failed_approval.id),
                metadata={"error": str(exc)},
            )
            await session.commit()
        raise


async def reject_approval(
    session: AsyncSession,
    *,
    approval_id: uuid.UUID,
    user: CurrentUser,
) -> tuple[ApprovalRequest, bool]:
    user_uuid = uuid.UUID(user.user_id)
    stmt = (
        select(ApprovalRequest)
        .where(ApprovalRequest.id == approval_id)
        .with_for_update()
    )
    approval = (await session.execute(stmt)).scalar_one_or_none()
    await _verify_approver_access(session, approval, user, attempted_action="reject")
    assert approval is not None

    if approval.status == "EXECUTED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot reject an approval request that has already been executed",
        )

    if approval.status == "REJECTED":
        return approval, True

    approval.status = "REJECTED"
    approval.decided_by_user_id = user_uuid
    approval.decided_at = datetime.now(timezone.utc)
    _record_audit(
        session,
        workspace_id=approval.workspace_id,
        user_id=user_uuid,
        action="APPROVAL_REJECTED",
        resource_id=str(approval.id),
        metadata={"idempotency_key": approval.idempotency_key},
    )
    await session.commit()
    await session.refresh(approval)
    return approval, False
