import json
from collections.abc import Callable
from typing import Any, Literal

import anthropic
import httpx2
import openai
import pytest
from openai.lib._pydantic import to_strict_json_schema
from pydantic import BaseModel

from agents.llm.claude import Claude
from agents.llm.gateway import Gateway, configured_models
from agents.llm.gpt import GPT, strict_schema
from agents.llm.prices import cost_of
from agents.llm.types import (
    AssistantMessage,
    ModelRejected,
    ModelUnavailable,
    NoAnswer,
    Reply,
    Request,
    ToolMessage,
    ToolOutput,
    ToolRequest,
    Turn,
    Usage,
    UserMessage,
)
from engine.config import Settings
from engine.events import Json

Handler = Callable[[httpx2.Request], httpx2.Response]

SEARCH: Json = {
    "name": "search",
    "description": "Search.",
    "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
}


class Answer(BaseModel):
    text: str
    mood: Literal["good", "bad"] = "good"


ASK = Request(
    system="Be brief.",
    messages=[UserMessage(text="hi")],
    tools=[SEARCH],
    output_schema=Answer.model_json_schema(),
)


class Server:
    def __init__(self, *replies: tuple[int, Json]) -> None:
        self.replies = list(replies)
        self.seen: list[Json] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.seen.append(json.loads(request.content))
        status, body = self.replies.pop(0)
        return httpx2.Response(status, json=body)


def claude(handler: Handler) -> Claude:
    http = anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))
    client = anthropic.AsyncAnthropic(api_key="test", http_client=http, max_retries=0)
    return Claude("claude-opus-5-6", client)


def gpt(handler: Handler) -> GPT:
    http = openai.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))
    return GPT("gpt-6.2-sol", openai.AsyncOpenAI(api_key="test", http_client=http, max_retries=0))


def claude_body(content: list[Json], stop: str, **usage: Any) -> Json:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": content,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 50, **usage},
    }


def gpt_body(output: list[Json], status: str = "completed", reason: str | None = None) -> Json:
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 1,
        "model": "gpt-6.2-sol",
        "status": status,
        "incomplete_details": {"reason": reason} if reason else None,
        "output": output,
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": {
            "input_tokens": 100,
            "input_tokens_details": {"cached_tokens": 40, "cache_write_tokens": 10},
            "output_tokens": 50,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 150,
        },
    }


THINKING: Json = {"type": "thinking", "thinking": "", "signature": "sig=="}
TOOL_USE: Json = {
    "type": "tool_use",
    "id": "toolu_1",
    "name": "search",
    "input": {"query": "refund", "k": 2},
}


async def test_claude_blocks_go_back_exactly_as_they_came() -> None:
    server = Server(
        (200, claude_body([THINKING, TOOL_USE], "tool_use")),
        (200, claude_body([{"type": "text", "text": "ok"}], "end_turn")),
    )
    model = claude(server)

    first = await model.complete(ASK)
    assert first.stop == "tools"
    assert first.tool_calls == [
        ToolRequest(id="toolu_1", name="search", args={"query": "refund", "k": 2})
    ]
    follow_up = ASK.model_copy(
        update={
            "messages": [
                *ASK.messages,
                AssistantMessage(turn=first.turn()),
                ToolMessage(outputs=[ToolOutput(id="toolu_1", text="no", is_error=True)]),
            ]
        }
    )
    second = await model.complete(follow_up)

    assert (second.stop, second.text) == ("done", "ok")
    opening, echoed, results = server.seen[1]["messages"]
    assert opening == {"role": "user", "content": "hi"}
    assert echoed["content"] == [THINKING, TOOL_USE]
    assert list(echoed["content"][1]["input"]) == ["query", "k"]
    assert results["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "no", "is_error": True}
    ]
    assert server.seen[0]["output_config"]["format"]["type"] == "json_schema"
    assert server.seen[0]["fallbacks"] == "default"


@pytest.mark.parametrize(
    ("reason", "stop"),
    [
        ("refusal", "refused"),
        ("max_tokens", "too_long"),
        ("schema_enforcement_failed", "bad_schema"),
        ("pause_turn", "other"),
    ],
)
async def test_claude_calls_are_dropped_unless_it_stopped_to_use_tools(
    reason: str, stop: str
) -> None:
    reply = await claude(Server((200, claude_body([TOOL_USE], reason)))).complete(ASK)
    assert (reply.stop, reply.tool_calls) == (stop, [])


async def test_claude_fallback_attempts_are_priced_separately() -> None:
    attempts = [
        {
            "type": "message",
            "model": "claude-opus-5-6",
            "input_tokens": 1_000_000,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
        {
            "type": "fallback_message",
            "model": "claude-opus-4-8",
            "input_tokens": 1_000_000,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
    ]
    body = claude_body([{"type": "text", "text": "ok"}], "end_turn", iterations=attempts)
    reply = await Gateway([claude(Server((200, body)))]).complete("t1", ASK)
    assert reply.cost_usd == 9.0


async def test_gpt_round_trip() -> None:
    reasoning: Json = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "x"}
    call: Json = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "search",
        "arguments": '{"q": "refund"}',
        "status": "completed",
    }
    server = Server((200, gpt_body([reasoning, call])), (200, gpt_body([])))
    model = gpt(server)
    first = await model.complete(ASK)
    assert (first.stop, first.tool_calls[0].args) == ("tools", {"q": "refund"})
    assert first.usage == [
        Usage(model="gpt-6.2-sol", input=50, cache_read=40, cache_write=10, output=50)
    ]

    outputs = ToolMessage(outputs=[ToolOutput(id="call_1", text="found")])
    await model.complete(
        ASK.model_copy(
            update={"messages": [*ASK.messages, AssistantMessage(turn=first.turn()), outputs]}
        )
    )
    assert server.seen[1]["input"] == [
        {"role": "user", "content": "hi"},
        reasoning,
        call,
        {"type": "function_call_output", "call_id": "call_1", "output": "found"},
    ]
    assert server.seen[1]["store"] is False


async def test_gpt_running_out_of_room_is_not_an_answer() -> None:
    body = gpt_body([], "incomplete", "max_output_tokens")
    assert (await gpt(Server((200, body))).complete(ASK)).stop == "too_long"


@pytest.mark.parametrize("status", [429, 500, 529])
async def test_busy_model_falls_back_to_the_next(status: int) -> None:
    busy = Server((status, {"error": {"type": "overloaded_error", "message": "busy"}}))
    said = {
        "type": "message",
        "id": "m1",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": "hello", "annotations": []}],
    }
    backup = Server((200, gpt_body([said])))
    reply = await Gateway([claude(busy), gpt(backup)]).complete("t1", ASK)
    assert (reply.provider, reply.text) == ("openai", "hello")
    assert reply.cost_usd == pytest.approx((50 * 2 + 40 * 0.1 + 10 * 2.5 + 50 * 10) / 1e6, abs=1e-6)


async def test_rejected_request_does_not_fall_back() -> None:
    bad = Server((400, {"error": {"type": "invalid_request_error", "message": "bad field"}}))
    backup = Server()
    with pytest.raises(ModelRejected, match="bad field"):
        await Gateway([claude(bad), gpt(backup)]).complete("t1", ASK)
    assert backup.seen == []


async def test_missing_credentials_are_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    async def unsigned(**_: object) -> None:
        raise TypeError("Could not resolve authentication method.")

    model = claude(Server())
    monkeypatch.setattr(model.client.beta.messages, "create", unsigned)
    with pytest.raises(ModelRejected, match="no API key"):
        await model.complete(ASK)


async def test_every_model_down_is_worth_retrying_later() -> None:
    def unplugged(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no network")

    with pytest.raises(ModelUnavailable):
        await Gateway([claude(unplugged), gpt(unplugged)]).complete("t1", ASK)


async def test_a_turn_from_the_other_provider_is_rebuilt() -> None:
    turn = Turn(
        provider="openai",
        text="Looking.",
        tool_calls=[ToolRequest(id="call_1", name="search", args={"q": "x"})],
        raw='[{"type": "reasoning"}]',
    )
    server = Server((200, claude_body([], "end_turn")))
    await claude(server).complete(
        ASK.model_copy(update={"messages": [*ASK.messages, AssistantMessage(turn=turn)]})
    )
    assert server.seen[0]["messages"][1]["content"] == [
        {"type": "text", "text": "Looking."},
        {"type": "tool_use", "id": "call_1", "name": "search", "input": {"q": "x"}},
    ]


def test_strict_schema_matches_the_sdk() -> None:
    ours = strict_schema(Answer.model_json_schema())
    theirs = to_strict_json_schema(Answer)
    assert ours["required"] == theirs["required"] == ["text", "mood"]
    assert ours["additionalProperties"] is theirs["additionalProperties"] is False


def test_unknown_model_has_unknown_cost() -> None:
    assert cost_of([Usage(model="mystery", input=5)]) is None


def test_openai_is_only_used_with_a_key() -> None:
    without = Settings.model_validate({"OPENAI_API_KEY": None})
    with_key = Settings.model_validate({"OPENAI_API_KEY": "test"})
    assert [model.name for model in configured_models(without)] == ["claude-opus-5-6"]
    assert [model.name for model in configured_models(with_key)] == [
        "claude-opus-5-6",
        "gpt-6.2-sol",
    ]


def test_reply_survives_json() -> None:
    reply = Reply(provider="openai", model="gpt-6.2-sol", stop="done", text="hi")
    assert Reply.model_validate_json(reply.model_dump_json()) == reply


def text_reply(text: str, stop: str = "end_turn") -> tuple[int, Json]:
    return 200, claude_body([{"type": "text", "text": text}], stop)


GOOD = text_reply('{"text": "hello", "mood": "bad"}')


async def test_answer_comes_back_in_the_asked_shape() -> None:
    server = Server(GOOD)
    result = await Gateway([claude(server)]).answer("t1", ASK, Answer)
    assert result.answer == Answer(text="hello", mood="bad")
    assert server.seen[0]["output_config"]["format"]["schema"]["required"] == ["text"]


async def test_wrong_answer_gets_one_more_try_with_the_reason() -> None:
    server = Server(text_reply('{"text": "hello", "mood": "odd"}'), GOOD)
    result = await Gateway([claude(server)]).answer("t1", ASK, Answer)
    assert result.answer.mood == "bad"
    assert [reply.cost_usd for reply in result.replies] == [0.0014, 0.0014]
    _, wrong, correction = server.seen[1]["messages"]
    assert wrong["role"] == "assistant"
    assert "mood" in correction["content"]

    stubborn = Server(text_reply("no"), text_reply("still no"), GOOD)
    with pytest.raises(NoAnswer, match="second try"):
        await Gateway([claude(stubborn)]).answer("t1", ASK, Answer)
    assert len(stubborn.seen) == 2


async def test_failed_schema_reply_is_dropped_and_resent() -> None:
    server = Server(text_reply('{"te', "schema_enforcement_failed"), GOOD)
    await Gateway([claude(server)]).answer("t1", ASK, Answer)
    assert server.seen[0] == server.seen[1]


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
async def test_early_stop_is_not_an_answer(reason: str) -> None:
    server = Server(text_reply('{"text": "hello"}', reason))
    with pytest.raises(NoAnswer, match="stopped early"):
        await Gateway([claude(server)]).answer("t1", ASK, Answer)
