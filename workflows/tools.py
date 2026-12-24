import asyncio
import random

from pydantic import BaseModel

from engine.events import Json
from engine.tools import Tool, ToolCallContext

TIERS = ("gold", "silver", "bronze")


class CustomerInput(BaseModel):
    email: str


async def find_customer(customer: CustomerInput, call: ToolCallContext) -> Json:
    await asyncio.sleep(random.uniform(0.2, 1.0))
    if random.random() < 0.15:
        raise ConnectionError("crm timed out")
    tier = TIERS[sum(map(ord, customer.email)) % len(TIERS)]
    return {"email": customer.email, "tier": tier}


lookup_customer = Tool(
    name="lookup_customer",
    description="Look up a customer by email address.",
    input=CustomerInput,
    fn=find_customer,
)
