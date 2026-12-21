from engine.retries import RetryPolicy
from engine.workflow import StepContext, StepResult, Workflow

ticket_intake = Workflow("ticket_intake")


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
    tier = ctx.outputs["lookup"]["customer"]["tier"]
    queue = "priority" if tier == "gold" else "standard"
    assignment = await ctx.call_tool("assign_queue", {"queue": queue})
    return StepResult({"reference": ctx.outputs["receive"]["reference"], **assignment})
