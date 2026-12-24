import asyncio
import random

from pydantic import BaseModel

from engine.db import Ticket
from engine.events import Json
from engine.tools import Tool, ToolCallContext


class TicketInput(BaseModel):
    title: str
    queue: str


async def open_ticket(ticket: TicketInput, call: ToolCallContext) -> Json:
    opened = Ticket(
        run_id=call.info.run_id,
        idempotency_key=call.info.idempotency_key,
        title=ticket.title,
        queue=ticket.queue,
    )
    call.session.add(opened)
    await call.session.flush()
    await asyncio.sleep(random.uniform(0.1, 0.6))
    return {"ticket_id": str(opened.id), "queue": ticket.queue}


create_ticket = Tool(
    name="create_ticket",
    description="Open a support ticket in a queue.",
    input=TicketInput,
    fn=open_ticket,
    side_effect=True,
)
