import json
from dataclasses import dataclass

from pydantic import BaseModel

from agents.llm.answers import WrongShape, ask_again, read_answer
from agents.llm.types import (
    AssistantMessage,
    Effort,
    Message,
    NoAnswer,
    Reply,
    Request,
    ToolMessage,
    ToolOutput,
    ToolRequest,
    UserMessage,
)
from engine.tools import Tool, ToolError
from engine.workflow import StepContext

MAX_OUTPUT_CHARS = 20_000


@dataclass(frozen=True)
class Agent[Answer: BaseModel]:
    instructions: str
    answer: type[Answer]
    tools: tuple[Tool, ...] = ()
    effort: Effort = "medium"
    max_turns: int = 8
    token_budget: int = 100_000


@dataclass(frozen=True)
class AgentResult[Answer: BaseModel]:
    answer: Answer
    turns: int
    tokens: int
    cost_usd: float | None
    messages: list[Message]


async def run_agent[Answer: BaseModel](
    ctx: StepContext, agent: Agent[Answer], prompt: str
) -> AgentResult[Answer]:
    """Every model and tool call goes through ctx, so a restarted step replays the ones that
    finished and carries on from there. The turn and token limits count replayed calls too."""
    messages: list[Message] = [UserMessage(text=prompt)]
    tokens = 0
    cost: float | None = 0.0
    corrected = False

    for turn in range(1, agent.max_turns + 1):
        if tokens >= agent.token_budget:
            raise NoAnswer(f"used {tokens} tokens, over the budget of {agent.token_budget}")
        request = Request(
            system=agent.instructions,
            messages=messages,
            tools=[tool.schema() for tool in agent.tools],
            output_schema=agent.answer.model_json_schema(),
            effort=agent.effort,
        )
        reply = Reply.model_validate(await ctx.call_llm(request.model_dump(mode="json")))
        tokens += reply.tokens_in + reply.tokens_out
        cost = None if cost is None or reply.cost_usd is None else round(cost + reply.cost_usd, 6)

        if reply.stop == "tools":
            outputs = [await run_tool(ctx, agent, call) for call in reply.tool_calls]
            messages += [AssistantMessage(turn=reply.turn()), ToolMessage(outputs=outputs)]
            continue
        try:
            return AgentResult(read_answer(reply, agent.answer), turn, tokens, cost, messages)
        except WrongShape as error:
            if corrected:
                raise NoAnswer(f"no valid answer after a second try: {error}") from error
            corrected = True
            messages = ask_again(messages, reply, str(error))

    raise NoAnswer(f"no answer after {agent.max_turns} turns")


async def run_tool[Answer: BaseModel](
    ctx: StepContext, agent: Agent[Answer], call: ToolRequest
) -> ToolOutput:
    if call.name not in {tool.name for tool in agent.tools}:
        return ToolOutput(id=call.id, text=f"no tool named {call.name!r}", is_error=True)
    try:
        result = await ctx.call_tool(call.name, call.args)
    except ToolError as error:
        return ToolOutput(id=call.id, text=str(error), is_error=True)
    # Sorted, because a replayed result comes back from Postgres with its keys reordered.
    text = json.dumps(result, sort_keys=True, ensure_ascii=False)
    if len(text) > MAX_OUTPUT_CHARS:
        text = text[:MAX_OUTPUT_CHARS] + " [cut short]"
    return ToolOutput(id=call.id, text=text)
