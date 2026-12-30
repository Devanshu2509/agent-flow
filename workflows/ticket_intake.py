from pydantic import BaseModel, Field

from engine.retries import RetryPolicy
from engine.workflow import StepContext, StepResult, Workflow


class NewRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320, description="Who sent the request.")


ticket_intake = Workflow("ticket_intake", version=2, input=NewRequest)


@ticket_intake.step("receive")
async def receive(ctx: StepContext) -> StepResult:
    reference = await ctx.uuid()
    received_at = await ctx.now()
    return StepResult(
        {"reference": str(reference), "received_at": received_at.isoformat()},
        next_step="lookup",
    )


@ticket_intake.step("lookup", retry=RetryPolicy(max_attempts=6, base_seconds=0.5, max_seconds=4))
async def lookup(ctx: StepContext) -> StepResult:
    customer = await ctx.call_tool("lookup_customer", {"email": ctx.input["email"]})
    return StepResult({"customer": customer}, next_step="route")


@ticket_intake.step("route")
async def route(ctx: StepContext) -> StepResult:
    reference = ctx.outputs["receive"]["reference"]
    tier = ctx.outputs["lookup"]["customer"]["tier"]
    ticket = await ctx.call_tool(
        "create_ticket",
        {
            "title": f"Request {reference} from {ctx.input['email']}",
            "queue": "priority" if tier == "gold" else "standard",
        },
    )
    return StepResult(ticket, next_step="acknowledge")


@ticket_intake.step("acknowledge")
async def acknowledge(ctx: StepContext) -> StepResult:
    reference = ctx.outputs["receive"]["reference"]
    email = await ctx.call_tool(
        "send_email",
        {
            "to": ctx.input["email"],
            "subject": f"We got your request ({reference})",
            "body": "Thanks for getting in touch. We'll reply soon.",
        },
    )
    return StepResult(
        {"reference": reference, **ctx.outputs["route"], "email_id": email["email_id"]}
    )
