import hashlib
import math
import string
from functools import lru_cache
from typing import TYPE_CHECKING, Protocol

from agents.llm.types import ModelRejected, ModelUnavailable
from engine.config import get_settings
from engine.db.models import EMBEDDING_DIMENSIONS

if TYPE_CHECKING:
    from openai import AsyncOpenAI

RETRYABLE = frozenset({402, 408, 409, 429})
BATCH = 100
COMMON = """
    and are but can did does for from had has have how into its not our please that the their them
    then there they this was what when where which who why will with would you your
"""


class Embedder(Protocol):
    name: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


def words(text: str) -> list[str]:
    # Split on spaces, because the regex \w leaves out the vowel signs in Hindi and others.
    common = set(COMMON.split())
    stripped = (word.strip(string.punctuation + "।“”") for word in text.lower().split())
    return [word.removesuffix("s") for word in stripped if len(word) > 2 and word not in common]


class WordHash:
    """Matches on shared words, not meaning. Free, and good enough to try things without a key."""

    name = "word-hash"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self.vector(text) for text in texts]

    def vector(self, text: str) -> list[float]:
        counts = [0.0] * EMBEDDING_DIMENSIONS
        for word in words(text):
            digest = hashlib.sha256(word.encode()).digest()
            counts[int.from_bytes(digest[:4]) % EMBEDDING_DIMENSIONS] += 1
        length = math.sqrt(sum(count * count for count in counts))
        if not length:
            # Cosine distance to a zero vector is undefined.
            return [1 / math.sqrt(EMBEDDING_DIMENSIONS)] * EMBEDDING_DIMENSIONS
        return [count / length for count in counts]


class OpenAIEmbedder:
    name = "text-embedding-3-small"

    def __init__(self, client: "AsyncOpenAI") -> None:
        self.client = client

    async def embed(self, texts: list[str]) -> list[list[float]]:
        import openai

        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH):
            try:
                response = await self.client.embeddings.create(
                    model=self.name, input=texts[start : start + BATCH]
                )
            except openai.APIStatusError as error:
                if error.status_code in RETRYABLE or error.status_code >= 500:
                    raise ModelUnavailable(f"{self.name}: {error.message}") from error
                raise ModelRejected(f"{self.name}: {error.message}") from error
            except openai.APIError as error:
                raise ModelUnavailable(f"{self.name}: {error.message}") from error
            ordered = sorted(response.data, key=lambda item: item.index)
            vectors += [item.embedding for item in ordered]
        return vectors


@lru_cache
def default_embedder() -> Embedder:
    settings = get_settings()
    if settings.embeddings == "words":
        return WordHash()
    if not settings.openai_api_key:
        raise ModelRejected("AGENTFLOW_EMBEDDINGS=openai needs OPENAI_API_KEY")

    # Takes seconds to import, so only when it's used.
    from openai import AsyncOpenAI

    return OpenAIEmbedder(AsyncOpenAI(api_key=settings.openai_api_key.get_secret_value()))
