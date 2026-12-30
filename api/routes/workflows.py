from fastapi import APIRouter, Request
from pydantic import BaseModel

from api.auth import Tenant
from engine.events import Json

router = APIRouter(prefix="/workflows", tags=["workflows"])


class WorkflowOut(BaseModel):
    name: str
    version: int
    steps: list[str]
    input_schema: Json | None


@router.get("")
async def list_workflows(request: Request, tenant: Tenant) -> list[WorkflowOut]:
    return [
        WorkflowOut(
            name=workflow.name,
            version=workflow.version,
            steps=list(workflow.steps),
            input_schema=workflow.input.model_json_schema() if workflow.input else None,
        )
        for workflow in request.app.state.registry.workflows.values()
    ]
