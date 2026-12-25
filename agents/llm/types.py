from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, Field

from engine.events import Json
from engine.retries import PermanentError

Effort = Literal["low", "medium", "high", "xhigh", "max"]
Stop = Literal["done", "tools", "too_long", "refused", "bad_schema", "other"]


class ModelUnavailable(Exception):
    """Rate limited, overloaded or unreachable. Another model, or a later try, may work."""


class ModelRejected(PermanentError):
    """The request or the credentials are wrong, so trying again can't help."""


class NoAnswer(PermanentError):
    """The model replied, but not with something usable."""


class ToolRequest(BaseModel):
    id: str
    name: str
    args: Json


class Turn(BaseModel):
    provider: str
    text: str = ""
    tool_calls: list[ToolRequest] = []
    # The provider's own content blocks as a JSON string. It has to go back exactly as it came,
    # and Postgres reorders the keys of anything stored as real JSONB.
    raw: str = "[]"


class Usage(BaseModel):
    model: str
    input: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0


class Reply(Turn):
    model: str
    stop: Stop
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    latency_ms: int = 0
    usage: list[Usage] = []

    def turn(self) -> Turn:
        return Turn(**self.model_dump(include=set(Turn.model_fields)))


class UserMessage(BaseModel):
    role: Literal["user"] = "user"
    text: str


class AssistantMessage(BaseModel):
    role: Literal["assistant"] = "assistant"
    turn: Turn


class ToolOutput(BaseModel):
    id: str
    text: str
    is_error: bool = False


class ToolMessage(BaseModel):
    role: Literal["tools"] = "tools"
    outputs: list[ToolOutput]


Message = Annotated[UserMessage | AssistantMessage | ToolMessage, Field(discriminator="role")]


class Request(BaseModel):
    system: str
    messages: list[Message]
    tools: list[Json] = []
    output_schema: Json | None = None
    effort: Effort = "medium"
    max_tokens: int = 16_000


class Model(Protocol):
    name: str

    async def complete(self, request: Request) -> Reply: ...
