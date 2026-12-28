import asyncio
import json
import random

from agents.llm.types import ModelRejected, Reply, Request, ToolMessage, ToolRequest, UserMessage
from agents.tools.search_docs import search_docs
from engine.events import Json
from workflows.support_triage import Draft

GOOD_MATCH = 0.15


async def scripted_model(tenant_id: str, request: Json) -> Json:
    """Plays the model for support_triage, so trying it out and chaos runs cost nothing."""
    await asyncio.sleep(random.uniform(0.2, 1.0))
    return next_reply(Request.model_validate(request)).model_dump(mode="json")


def next_reply(request: Request) -> Reply:
    """Searches for the subject, then the body, then quotes the best passage."""
    if request.output_schema != Draft.model_json_schema():
        raise ModelRejected("the scripted model only knows support_triage, set AGENTFLOW_LLM=live")
    first = request.messages[0]
    assert isinstance(first, UserMessage)
    ticket = json.loads(first.text)
    searches = [message for message in request.messages if isinstance(message, ToolMessage)]
    if len(searches) < 2:
        wanted = ticket["body"] if searches else ticket["subject"]
        call = ToolRequest(
            id=f"search-{len(searches) + 1}", name=search_docs.name, args={"query": wanted}
        )
        return Reply(
            provider="scripted", model="scripted", stop="tools", tool_calls=[call], cost_usd=0
        )

    results = [
        result
        for search in searches
        if not search.outputs[0].is_error
        for result in json.loads(search.outputs[0].text)["results"]
    ]
    best = max(results, key=lambda result: float(result["score"]), default=None)
    if best and best["score"] < GOOD_MATCH:
        best = None
    answer = Draft(
        category="other",
        priority="normal",
        reply=f'From our help article "{best["title"]}":\n\n{best["text"]}' if best else "",
        sources=[best["title"]] if best else [],
        needs_person=best is None,
    )
    return Reply(
        provider="scripted",
        model="scripted",
        stop="done",
        text=answer.model_dump_json(),
        cost_usd=0,
    )
