import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_rls_db
from app.db.models import ApprovalRequest, AuditLog, Ticket
from app.schemas.approvals import (
    ApprovalDecisionResponse,
    ApprovalRequestOut,
    AuditLogOut,
    ProposeTicketRequest,
    TicketOut,
)
from app.schemas.auth import CurrentUser
from app.services.approvals import (
    confirm_approval,
    propose_create_ticket,
    reject_approval,
)

router = APIRouter(tags=["approvals"])


@router.post("/approvals/propose", response_model=ApprovalRequestOut, status_code=status.HTTP_201_CREATED)
async def propose_ticket_approval(
    payload: ProposeTicketRequest,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_rls_db),
) -> ApprovalRequestOut:
    approval = await propose_create_ticket(
        db,
        user=user,
        payload=payload.model_dump(),
    )
    return ApprovalRequestOut.model_validate(approval)


@router.get("/approvals/{approval_id}", response_model=ApprovalRequestOut)
async def get_approval(
    approval_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_rls_db),
) -> ApprovalRequestOut:
    approval = (
        await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == approval_id))
    ).scalar_one_or_none()
    if approval is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    if approval.workspace_id != user.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-workspace approval access is forbidden",
        )
    return ApprovalRequestOut.model_validate(approval)


@router.post("/approvals/{approval_id}/confirm", response_model=ApprovalDecisionResponse)
async def confirm_approval_endpoint(
    approval_id: uuid.UUID,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_rls_db),
) -> ApprovalDecisionResponse:
    approval, ticket, replay = await confirm_approval(
        db,
        approval_id=approval_id,
        user=user,
        provided_idempotency_key=idempotency_key,
    )
    return ApprovalDecisionResponse(
        approval=ApprovalRequestOut.model_validate(approval),
        ticket=TicketOut.model_validate(ticket),
        idempotent_replay=replay,
        message="Ticket already created (idempotent replay)" if replay else "Approval confirmed and ticket created",
    )


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalDecisionResponse)
async def reject_approval_endpoint(
    approval_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_rls_db),
) -> ApprovalDecisionResponse:
    approval, replay = await reject_approval(db, approval_id=approval_id, user=user)
    return ApprovalDecisionResponse(
        approval=ApprovalRequestOut.model_validate(approval),
        ticket=None,
        idempotent_replay=replay,
        message="Approval already rejected" if replay else "Approval rejected",
    )


@router.get("/tickets", response_model=list[TicketOut])
async def list_tickets(
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_rls_db),
) -> list[TicketOut]:
    stmt = select(Ticket).where(Ticket.workspace_id == user.workspace_id)
    if "admin" not in user.roles:
        stmt = stmt.where(Ticket.created_by_user_id == uuid.UUID(user.user_id))
    rows = (await db.execute(stmt.order_by(Ticket.created_at.desc()))).scalars().all()
    return [TicketOut.model_validate(t) for t in rows]


@router.get("/audit-logs", response_model=list[AuditLogOut])
async def list_audit_logs(
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_rls_db),
) -> list[AuditLogOut]:
    stmt = select(AuditLog).where(AuditLog.workspace_id == user.workspace_id)
    if "admin" not in user.roles:
        stmt = stmt.where(AuditLog.user_id == uuid.UUID(user.user_id))
    rows = (await db.execute(stmt.order_by(AuditLog.created_at.desc()))).scalars().all()
    return [AuditLogOut.model_validate(log) for log in rows]
