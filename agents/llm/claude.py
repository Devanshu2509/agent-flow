import json
from typing import Any, cast

import anthropic
from anthropic.types.beta import BetaMessage

from agents.llm.types import (
    AssistantMessage,
    Message,
    ModelRejected,
    ModelUnavailable,
    Reply,
    Request,
    Stop,
    ToolMessage,
    ToolRequest,
    Usage,
)
from engine.events import Json

PROVIDER = "anthropic"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
RETRYABLE = frozenset({402, 408, 409, 429})

STOPS: dict[str | None, Stop] = {
    "end_turn": "done",
    "stop_sequence": "done",
    "tool_use": "tools",
    "max_tokens": "too_long",
    "model_context_window_exceeded": "too_long",
    "refusal": "refused",
    "schema_enforcement_failed": "bad_schema",
}


class Claude:
    def __init__(self, name: str, client: anthropic.AsyncAnthropic) -> None:
        self.name = name
        self.client = client

    async def complete(self, request: Request) -> Reply:
        output_config: Json = {"effort": request.effort}
        if request.output_schema:
            schema = anthropic.transform_schema(request.output_schema)
            output_config["format"] = {"type": "json_schema", "schema": schema}
        params: Json = {
            "system": request.system,
            "messages": [to_wire(message) for message in request.messages],
            "output_config": output_config,
        }
        if request.tools:
            params["tools"] = [
                {
                    "name": tool["name"],
                    "description": tool["description"],
                    "input_schema": tool["inputSchema"],
                }
                for tool in request.tools
            ]
        try:
            message = await self.client.beta.messages.create(
                model=self.name,
                max_tokens=request.max_tokens,
                cache_control={"type": "ephemeral"},
                fallbacks="default",
                betas=[FALLBACK_BETA],
                **params,
            )
        except anthropic.APIStatusError as error:
            if error.status_code in RETRYABLE or error.status_code >= 500:
                raise ModelUnavailable(f"{self.name}: {error.message}") from error
            raise ModelRejected(f"{self.name}: {error.message}") from error
        except anthropic.APIError as error:
            raise ModelUnavailable(f"{self.name}: {error.message}") from error
        except anthropic.AnthropicError as error:
            raise ModelRejected(f"{self.name}: {error}") from error
        except TypeError as error:
            # What the SDK raises when it finds no credentials at all.
            if "authentication" not in str(error):
                raise
            raise ModelRejected(f"{self.name}: no API key or sign-in found") from error
        return from_wire(message)


def to_wire(message: Message) -> Json:
    if isinstance(message, AssistantMessage):
        turn = message.turn
        if turn.provider == PROVIDER:
            return {"role": "assistant", "content": json.loads(turn.raw)}
        blocks: list[Json] = [{"type": "text", "text": turn.text}] if turn.text else []
        blocks += [
            {
                "type": "tool_use",
                "id": call.id,
                "name": call.name,
                "input": json.loads(json.dumps(call.args, sort_keys=True)),
            }
            for call in turn.tool_calls
        ]
        return {"role": "assistant", "content": blocks}
    if isinstance(message, ToolMessage):
        return {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": output.id,
                    "content": output.text,
                    "is_error": output.is_error,
                }
                for output in message.outputs
            ],
        }
    return {"role": "user", "content": message.text}


def from_wire(message: BetaMessage) -> Reply:
    stop = STOPS.get(message.stop_reason, "other")
    texts = [block.text for block in message.content if block.type == "text"]
    calls = [
        ToolRequest(id=block.id, name=block.name, args=cast(Json, block.input))
        for block in message.content
        if block.type == "tool_use"
    ]
    return Reply(
        provider=PROVIDER,
        model=message.model,
        stop=stop,
        text=texts[-1] if texts else "",
        # Calls in a reply that stopped for any other reason can be cut short.
        tool_calls=calls if stop == "tools" else [],
        raw=json.dumps(message.to_dict(mode="json")["content"]),
        usage=usage_of(message),
    )


def usage_of(message: BetaMessage) -> list[Usage]:
    # When a fallback model stepped in, each attempt is billed at its own model's price.
    attempts: list[Any] = [
        entry
        for entry in message.usage.iterations or []
        if entry.type in ("message", "fallback_message")
    ]
    return [
        Usage(
            model=getattr(entry, "model", None) or message.model,
            input=entry.input_tokens,
            cache_read=entry.cache_read_input_tokens or 0,
            cache_write=entry.cache_creation_input_tokens or 0,
            output=entry.output_tokens,
        )
        for entry in attempts or [message.usage]
    ]
