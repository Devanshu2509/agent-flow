import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from api.auth import Tenant
from api.fields import Text
from engine import approvals
from engine.events import Json

router = APIRouter(prefix="/approvals", tags=["approvals"])

Status = Literal["pending", "approved", "rejected", "expired"]


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    step_id: str
    prompt: str
    context: Json
    status: Status
    decided_by: str | None
    comment: str | None
    created_at: datetime
    expires_at: datetime | None
    decided_at: datetime | None


class DecisionIn(BaseModel):
    decision: approvals.Verdict
    by: Text = Field(min_length=1, max_length=200, description="Who is deciding.")
    comment: Text | None = Field(default=None, max_length=2000)


@router.get("")
async def list_approvals(
    request: Request,
    tenant: Tenant,
    status: Status = "pending",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ApprovalOut]:
    async with request.app.state.sessions() as session:
        found = await approvals.inbox(session, tenant, status, limit)
    return [ApprovalOut.model_validate(approval) for approval in found]


@router.post("/{approval_id}")
async def decide(
    request: Request, tenant: Tenant, approval_id: uuid.UUID, body: DecisionIn
) -> ApprovalOut:
    try:
        async with request.app.state.sessions() as session, session.begin():
            approval = await approvals.decide(
                session, approval_id, tenant, body.decision, body.by, body.comment
            )
            return ApprovalOut.model_validate(approval)
    except approvals.ApprovalNotFound:
        raise HTTPException(404, "no such approval") from None
    except approvals.ApprovalClosed as closed:
        raise HTTPException(409, str(closed)) from None
