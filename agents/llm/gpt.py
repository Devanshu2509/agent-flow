import json
from typing import Any

import openai
from openai.types.responses import Response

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

PROVIDER = "openai"
RETRYABLE = frozenset({402, 408, 409, 429})


class GPT:
    def __init__(self, name: str, client: openai.AsyncOpenAI) -> None:
        self.name = name
        self.client = client

    async def complete(self, request: Request) -> Reply:
        params: Json = {
            "input": [item for message in request.messages for item in to_wire(message)],
            "reasoning": {"effort": request.effort},
        }
        if request.tools:
            params["tools"] = [
                {
                    "type": "function",
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool["inputSchema"],
                    "strict": False,
                }
                for tool in request.tools
            ]
        if request.output_schema:
            params["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "answer",
                    "schema": strict_schema(request.output_schema),
                    "strict": True,
                }
            }
        try:
            response = await self.client.responses.create(
                model=self.name,
                instructions=request.system,
                max_output_tokens=request.max_tokens,
                store=False,
                include=["reasoning.encrypted_content"],
                **params,
            )
        except openai.APIStatusError as error:
            if error.status_code in RETRYABLE or error.status_code >= 500:
                raise ModelUnavailable(f"{self.name}: {error.message}") from error
            raise ModelRejected(f"{self.name}: {error.message}") from error
        except openai.APIError as error:
            raise ModelUnavailable(f"{self.name}: {error.message}") from error
        return from_wire(response)


def to_wire(message: Message) -> list[Json]:
    if isinstance(message, AssistantMessage):
        turn = message.turn
        if turn.provider == PROVIDER:
            items: list[Json] = json.loads(turn.raw)
            return items
        said: list[Json] = [{"role": "assistant", "content": turn.text}] if turn.text else []
        return said + [
            {
                "type": "function_call",
                "call_id": call.id,
                "name": call.name,
                "arguments": json.dumps(call.args, sort_keys=True),
            }
            for call in turn.tool_calls
        ]
    if isinstance(message, ToolMessage):
        return [
            {
                "type": "function_call_output",
                "call_id": output.id,
                "output": f"Error: {output.text}" if output.is_error else output.text,
            }
            for output in message.outputs
        ]
    return [{"role": "user", "content": message.text}]


def from_wire(response: Response) -> Reply:
    if response.status == "failed":
        reason = response.error.message if response.error else "no reason given"
        raise ModelUnavailable(f"{response.model} failed: {reason}")
    calls = [
        ToolRequest(id=item.call_id, name=item.name, args=parse_args(item.arguments))
        for item in response.output
        if item.type == "function_call" and response.status == "completed"
    ]
    usage = []
    if response.usage:
        cached = response.usage.input_tokens_details.cached_tokens
        written = response.usage.input_tokens_details.cache_write_tokens
        usage.append(
            Usage(
                model=response.model,
                input=response.usage.input_tokens - cached - written,
                cache_read=cached,
                cache_write=written,
                output=response.usage.output_tokens,
            )
        )
    return Reply(
        provider=PROVIDER,
        model=response.model,
        stop=stop_of(response, bool(calls)),
        text=response.output_text,
        tool_calls=calls,
        raw=json.dumps([item.to_dict(mode="json") for item in response.output]),
        usage=usage,
    )


def stop_of(response: Response, has_calls: bool) -> Stop:
    refused = any(
        part.type == "refusal"
        for item in response.output
        if item.type == "message"
        for part in item.content
    )
    reason = response.incomplete_details.reason if response.incomplete_details else None
    if refused or reason == "content_filter":
        return "refused"
    if reason == "max_output_tokens":
        return "too_long"
    if response.status != "completed":
        return "other"
    return "tools" if has_calls else "done"


def parse_args(arguments: str) -> Json:
    try:
        args = json.loads(arguments)
    except ValueError as error:
        raise ModelUnavailable("the model sent tool arguments that aren't JSON") from error
    if not isinstance(args, dict):
        raise ModelUnavailable("the model sent tool arguments that aren't an object")
    return args


def strict_schema(schema: Any) -> Any:
    """OpenAI's strict mode wants every field required and no extra ones."""
    if isinstance(schema, list):
        return [strict_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    strict = {key: strict_schema(value) for key, value in schema.items() if key != "default"}
    if strict.get("type") == "object" and "properties" in schema:
        # A property may itself be called "default".
        strict["properties"] = {
            name: strict_schema(value) for name, value in schema["properties"].items()
        }
        strict["required"] = list(schema["properties"])
        strict["additionalProperties"] = False
    return strict
