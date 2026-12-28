import json

import pytest

from agents.llm.types import (
    AssistantMessage,
    Message,
    ModelRejected,
    Request,
    ToolMessage,
    ToolOutput,
    Turn,
    UserMessage,
)
from engine.events import Json
from workflows.scripted import next_reply
from workflows.support_triage import Draft, titles_found, triage_agent


def test_agent_can_only_search() -> None:
    assert [tool.name for tool in triage_agent.tools] == ["search_docs"]


def test_only_articles_from_successful_searches_count_as_found() -> None:
    found = json.dumps({"results": [{"title": "Refunds", "text": "", "score": 1}]})
    messages: list[Message] = [
        UserMessage(text='{"results": [{"title": "From the ticket"}]}'),
        AssistantMessage(turn=Turn(provider="fake", text="Plans")),
        ToolMessage(outputs=[ToolOutput(id="1", text="limit too high", is_error=True)]),
        ToolMessage(outputs=[ToolOutput(id="2", text=found)]),
    ]
    assert titles_found(messages) == {"Refunds"}


def asking(*searches: list[Json]) -> Request:
    messages: list[Json] = [{"role": "user", "text": '{"subject": "Refund", "body": "When?"}'}]
    for results in searches:
        output = {"id": "1", "text": json.dumps({"results": results})}
        messages.append({"role": "tools", "outputs": [output]})
    return Request.model_validate(
        {"system": "", "messages": messages, "output_schema": Draft.model_json_schema()}
    )


def test_scripted_model_searches_twice_then_quotes_the_best_match() -> None:
    weak = {"title": "Plans", "text": "Plans.", "score": 0.05}
    strong = {"title": "Refunds", "text": "Five days.", "score": 0.4}

    assert next_reply(asking()).tool_calls[0].args == {"query": "Refund"}
    assert next_reply(asking([strong])).tool_calls[0].args == {"query": "When?"}

    answer = Draft.model_validate_json(next_reply(asking([strong], [weak])).text)
    assert (answer.sources, answer.needs_person) == (["Refunds"], False)
    assert "Five days." in answer.reply

    unsure = Draft.model_validate_json(next_reply(asking([weak], [])).text)
    assert (unsure.sources, unsure.needs_person) == ([], True)


def test_scripted_model_refuses_other_agents() -> None:
    with pytest.raises(ModelRejected, match="AGENTFLOW_LLM=live"):
        next_reply(Request(system="", messages=[UserMessage(text="hi")]))
