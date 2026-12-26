import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass

import anthropic
import openai
from pydantic import BaseModel
from redis.asyncio import Redis

from agents.llm.answers import WrongShape, ask_again, read_answer
from agents.llm.claude import Claude
from agents.llm.gpt import GPT
from agents.llm.limits import RateLimiter
from agents.llm.prices import cost_of
from agents.llm.types import (
    Model,
    ModelUnavailable,
    NoAnswer,
    Reply,
    Request,
)
from engine.config import Settings

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 180.0


@dataclass(frozen=True)
class Answered[Answer: BaseModel]:
    answer: Answer
    # Every reply it took to get there, since each one was paid for.
    replies: list[Reply]


class Gateway:
    def __init__(self, models: Sequence[Model], limiter: RateLimiter | None = None) -> None:
        if not models:
            raise ValueError("the gateway needs at least one model")
        self.models = models
        self.limiter = limiter

    async def complete(self, tenant_id: str, request: Request) -> Reply:
        if self.limiter:
            await self.limiter.wait(tenant_id)
        failures = []
        for model in self.models:
            started = time.perf_counter()
            try:
                reply = await model.complete(request)
            except ModelUnavailable as error:
                log.warning("model unavailable: %s", error)
                failures.append(str(error))
                continue
            reply.latency_ms = round((time.perf_counter() - started) * 1000)
            reply.tokens_in = sum(
                used.input + used.cache_read + used.cache_write for used in reply.usage
            )
            reply.tokens_out = sum(used.output for used in reply.usage)
            reply.cost_usd = cost_of(reply.usage)
            return reply
        raise ModelUnavailable("; ".join(failures))

    async def answer[Answer: BaseModel](
        self, tenant_id: str, request: Request, shape: type[Answer]
    ) -> Answered[Answer]:
        """Asks for an answer in the given shape. A wrong one gets a second try with the reason."""
        request = request.model_copy(update={"output_schema": shape.model_json_schema()})
        replies: list[Reply] = []
        problem = ""
        for _ in range(2):
            reply = await self.complete(tenant_id, request)
            replies.append(reply)
            try:
                return Answered(read_answer(reply, shape), replies)
            except WrongShape as error:
                problem = str(error)
            messages = ask_again(request.messages, reply, problem)
            request = request.model_copy(update={"messages": messages})
        raise NoAnswer(f"no valid answer after a second try: {problem}")


def configured_models(settings: Settings) -> list[Model]:
    # Both SDKs already retry 429s, 5xx and timeouts twice with backoff before giving up.
    models: list[Model] = []
    if settings.anthropic_model:
        claude_key = settings.anthropic_api_key
        claude = anthropic.AsyncAnthropic(
            api_key=claude_key.get_secret_value() if claude_key else None,
            timeout=TIMEOUT_SECONDS,
        )
        models.append(Claude(settings.anthropic_model, claude))
    if settings.openai_api_key and settings.openai_model:
        gpt = openai.AsyncOpenAI(
            api_key=settings.openai_api_key.get_secret_value(), timeout=TIMEOUT_SECONDS
        )
        models.append(GPT(settings.openai_model, gpt))
    return models


def build_gateway(settings: Settings, redis: Redis) -> Gateway:
    limiter = RateLimiter(
        redis,
        settings.llm_requests_per_minute,
        settings.llm_burst,
        settings.llm_max_wait_seconds,
    )
    return Gateway(configured_models(settings), limiter)
