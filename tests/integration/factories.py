import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from engine.db import Run, Workflow


async def create_run(session: AsyncSession, tenant_id: str = "t1") -> Run:
    workflow = Workflow(tenant_id=tenant_id, name=f"wf-{uuid.uuid4()}", version=1, definition={})
    session.add(workflow)
    await session.flush()
    run = Run(tenant_id=tenant_id, workflow_id=workflow.id, input={})
    session.add(run)
    await session.flush()
    return run
