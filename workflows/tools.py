import asyncio
import random

from engine.events import Json

TIERS = ("gold", "silver", "bronze")


async def lookup_customer(args: Json, idempotency_key: str) -> Json:
    await asyncio.sleep(random.uniform(0.2, 1.0))
    if random.random() < 0.15:
        raise ConnectionError("crm timed out")
    email = str(args["email"])
    return {"email": email, "tier": TIERS[sum(map(ord, email)) % len(TIERS)]}


async def assign_queue(args: Json, idempotency_key: str) -> Json:
    await asyncio.sleep(random.uniform(0.2, 0.8))
    return {"queue": args["queue"], "assignment_id": idempotency_key[:12]}
