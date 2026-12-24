import asyncio
import random

from pydantic import BaseModel

from engine.db import SentEmail
from engine.events import Json
from engine.tools import Tool, ToolCallContext


class EmailInput(BaseModel):
    to: str
    subject: str
    body: str


async def deliver(email: EmailInput, call: ToolCallContext) -> Json:
    sent = SentEmail(
        run_id=call.info.run_id,
        idempotency_key=call.info.idempotency_key,
        recipient=email.to,
        subject=email.subject,
        body=email.body,
    )
    call.session.add(sent)
    await call.session.flush()
    await asyncio.sleep(random.uniform(0.1, 0.6))
    return {"email_id": str(sent.id), "to": email.to}


send_email = Tool(
    name="send_email",
    description="Send an email to a customer.",
    input=EmailInput,
    fn=deliver,
    side_effect=True,
)
