from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

ApprovalStatus = Literal["PENDING", "APPROVED", "REJECTED", "EXECUTED", "FAILED"]
TicketPriority = Literal["low", "medium", "high", "critical"]


class ProposeTicketRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1, max_length=4000)
    priority: TicketPriority = "medium"
    citations: list[dict[str, Any]] = Field(default_factory=list)


class ApprovalRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: str
    requested_by_user_id: uuid.UUID
    tool_name: str
    payload: dict[str, Any]
    status: ApprovalStatus
    idempotency_key: str
    decided_by_user_id: uuid.UUID | None = None
    decided_at: datetime | None = None
    created_at: datetime


class TicketOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: str
    approval_request_id: uuid.UUID
    title: str
    description: str
    priority: str
    created_by_user_id: uuid.UUID
    created_at: datetime


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    workspace_id: str
    user_id: uuid.UUID
    action: str
    resource_id: str
    metadata: dict[str, Any] = Field(validation_alias="metadata_")
    created_at: datetime


class ApprovalDecisionResponse(BaseModel):
    approval: ApprovalRequestOut
    ticket: TicketOut | None = None
    idempotent_replay: bool = False
    message: str
