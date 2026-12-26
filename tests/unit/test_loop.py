import json
from dataclasses import replace
from typing import Any

import pytest
from pydantic import BaseModel

from agents.llm.types import NoAnswer, Reply, ToolRequest
from agents.loop import Agent, run_agent
from engine.events import Json, NewEvent
from engine.state import RunState
from engine.tools import InvalidToolArgs, Tool, ToolCallContext
from engine.workflow import NonDeterminismError, StepContext
from tests.unit.test_workflow import apply, started_run


class Lookup(BaseModel):
    city: str


class Weather(BaseModel):
    summary: str


async def unused(args: Lookup, call: ToolCallContext) -> Json:
    raise AssertionError("the fake runner below answers instead")


def say(text: str) -> Reply:
    return Reply(provider="fake", model="fake", stop="done", text=text)


def ask(call_id: str, name: str, args: Json) -> Reply:
    call = ToolRequest(id=call_id, name=name, args=args)
    return Reply(provider="fake", model="fake", stop="tools", tool_calls=[call])


AGENT = Agent("Report the weather.", Weather, (Tool("weather", "Weather.", Lookup, unused),))
DONE = say('{"summary": "sunny"}')


class Crash(BaseException):
    pass


class World:
    """Runs a step the way a worker does, and can die after any number of saved events."""

    def __init__(self, *replies: Reply) -> None:
        self.state: RunState = started_run()
        self.replies = list(replies)
        self.prompts: list[Json] = []
        self.tool_runs = 0
        self.saves_left = 1000

    def ctx(self) -> StepContext:
        return StepContext(self.state, "a", self.record, self.run_tool, self.run_llm)

    async def record(self, new_events: list[NewEvent]) -> None:
        if not self.saves_left:
            raise Crash
        self.saves_left -= 1
        for event in new_events:
            # JSONB gives keys back in its own order: shortest first.
            apply(self.state, event.type, shuffle(event.payload))

    async def run_tool(self, name: str, args: Json, key: str) -> Json:
        self.tool_runs += 1
        if args.get("city") == "nowhere":
            raise InvalidToolArgs("weather: no such city")
        return {"temperature": 21, "sky": "clear", "at": args["city"]}

    async def run_llm(self, request: Json) -> Json:
        self.prompts.append(request)
        reply = self.replies[sum(e.kind == "llm" for e in self.state.step_records.get("a", []))]
        return reply.model_dump(mode="json")


def shuffle(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: shuffle(value[key]) for key in sorted(value, key=lambda k: (len(k), k))}
    if isinstance(value, list):
        return [shuffle(item) for item in value]
    return value


def last_output(prompt: Json) -> Json:
    output: Json = prompt["messages"][-1]["outputs"][0]
    return output


async def test_tool_then_answer() -> None:
    world = World(ask("1", "weather", {"city": "Pune"}), DONE)
    result = await run_agent(world.ctx(), AGENT, "Pune?")
    assert (result.answer.summary, result.turns) == ("sunny", 2)
    assert json.loads(last_output(world.prompts[1])["text"])["at"] == "Pune"


@pytest.mark.parametrize("saves", range(7))
async def test_crash_at_any_point_replays_what_was_saved(saves: int) -> None:
    script = (
        ask("1", "weather", {"city": "Pune", "zone": "IN"}),
        ask("2", "weather", {"city": "Oslo"}),
        DONE,
    )
    calm = World(*script)
    await run_agent(calm.ctx(), AGENT, "Compare.")

    world = World(*script)
    world.saves_left = saves
    with pytest.raises(Crash):
        await run_agent(world.ctx(), AGENT, "Compare.")
    paid_before = sum(record.kind == "llm" for record in world.state.step_records.get("a", []))
    world.prompts.clear()

    world.saves_left = 1000
    result = await run_agent(world.ctx(), AGENT, "Compare.")
    assert result.answer.summary == "sunny"
    assert len(world.prompts) == 3 - paid_before
    # Byte for byte what an uninterrupted run would have sent.
    assert json.dumps(world.prompts) == json.dumps(calm.prompts[paid_before:])


async def test_changed_prompt_on_rerun_is_caught() -> None:
    world = World(ask("1", "weather", {"city": "Pune"}), DONE)
    world.saves_left = 2
    with pytest.raises(Crash):
        await run_agent(world.ctx(), AGENT, "Pune?")
    with pytest.raises(NonDeterminismError):
        await run_agent(world.ctx(), replace(AGENT, instructions="New."), "Pune?")


async def test_failed_tool_call_is_shown_to_the_model_and_replayed() -> None:
    world = World(ask("1", "weather", {"city": "nowhere"}), DONE)
    world.saves_left = 3
    with pytest.raises(Crash):
        await run_agent(world.ctx(), AGENT, "?")
    assert last_output(world.prompts[1]) == {
        "id": "1",
        "text": "weather: no such city",
        "is_error": True,
    }
    world.saves_left = 1000
    await run_agent(world.ctx(), AGENT, "?")
    assert world.tool_runs == 1


async def test_agent_cannot_use_a_tool_it_was_not_given() -> None:
    world = World(ask("1", "send_email", {"to": "x@evil.io"}), DONE)
    await run_agent(world.ctx(), AGENT, "?")
    assert world.tool_runs == 0
    assert last_output(world.prompts[1])["is_error"]


async def test_bad_answer_gets_one_more_try() -> None:
    world = World(say('{"summary": 5}'), DONE)
    assert (await run_agent(world.ctx(), AGENT, "?")).answer.summary == "sunny"
    assert "summary" in world.prompts[1]["messages"][-1]["text"]

    stubborn = World(say("no"), say("still no"), DONE)
    with pytest.raises(NoAnswer, match="second try"):
        await run_agent(stubborn.ctx(), AGENT, "?")


async def test_failed_schema_reply_is_resent_unchanged() -> None:
    world = World(Reply(provider="p", model="m", stop="bad_schema", text='{"su'), DONE)
    await run_agent(world.ctx(), AGENT, "?")
    assert world.prompts[0] == world.prompts[1]


@pytest.mark.parametrize("stop", ["refused", "too_long", "other"])
async def test_other_stops_end_the_run(stop: str) -> None:
    world = World(Reply(provider="p", model="m", stop=stop))  # type: ignore[arg-type]
    with pytest.raises(NoAnswer, match=stop):
        await run_agent(world.ctx(), AGENT, "?")


async def test_turn_limit_and_token_budget() -> None:
    looping = [ask(str(n), "weather", {"city": "Pune"}) for n in range(5)]
    world = World(*looping)
    with pytest.raises(NoAnswer, match="3 turns"):
        await run_agent(world.ctx(), replace(AGENT, max_turns=3), "?")

    costly = World(*[reply.model_copy(update={"tokens_in": 600}) for reply in looping])
    with pytest.raises(NoAnswer, match="budget"):
        await run_agent(costly.ctx(), replace(AGENT, token_budget=1000), "?")
    assert len(costly.prompts) == 2
