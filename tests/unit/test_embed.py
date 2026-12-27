import json

import httpx2
import openai
import pytest

from agents.llm.types import ModelRejected, ModelUnavailable
from agents.rag.embed import BATCH, OpenAIEmbedder, WordHash, words
from agents.rag.store import split


def test_split_packs_whole_paragraphs() -> None:
    assert split("One.\n\nTwo.\n\nThree is longer.", 12) == ["One.\n\nTwo.", "Three is", "longer."]
    assert split("  \n\n ") == []


def test_split_cuts_long_paragraphs_and_loses_nothing() -> None:
    text = "One two.\n\nThree four.\n\n" + "word " * 100
    chunks = split(text, 60)
    assert all(len(chunk) <= 60 for chunk in chunks)
    assert " ".join(chunks).split() == text.split()
    assert "".join(split("x" * 200, 60)) == "x" * 200


def closeness(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_words_are_kept_whole() -> None:
    assert words('When do "refunds" arrive, please?') == ["refund", "arrive"]
    assert words("रिफंड कब मिलेगा?") == ["रिफंड", "मिलेगा"]


async def test_word_hash_prefers_shared_words() -> None:
    question, near, far, empty = await WordHash().embed(
        ["refund a plan", "How refunds work for plans", "Reset your password", "?!"]
    )
    assert closeness(question, near) > closeness(question, far)
    assert closeness(empty, empty) == pytest.approx(1)


def embedder(handler: httpx2.MockTransport) -> OpenAIEmbedder:
    http = openai.DefaultAsyncHttpxClient(transport=handler)
    return OpenAIEmbedder(openai.AsyncOpenAI(api_key="test", http_client=http, max_retries=0))


async def test_openai_vectors_keep_their_order_across_batches() -> None:
    sizes = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        texts = json.loads(request.content)["input"]
        sizes.append(len(texts))
        data = [
            {"object": "embedding", "index": index, "embedding": [float(text)]}
            for index, text in enumerate(texts)
        ]
        usage = {"prompt_tokens": 1, "total_tokens": 1}
        body = {"object": "list", "model": "m", "data": data[::-1], "usage": usage}
        return httpx2.Response(200, json=body)

    texts = [str(number) for number in range(BATCH + 5)]
    vectors = await embedder(httpx2.MockTransport(answer)).embed(texts)
    assert vectors == [[float(text)] for text in texts]
    assert sizes == [BATCH, 5]


@pytest.mark.parametrize(
    ("status", "expected"), [(401, ModelRejected), (429, ModelUnavailable), (503, ModelUnavailable)]
)
async def test_openai_failures_say_whether_to_retry(status: int, expected: type[Exception]) -> None:
    refuse = httpx2.MockTransport(
        lambda _: httpx2.Response(status, json={"error": {"message": "no"}})
    )
    with pytest.raises(expected):
        await embedder(refuse).embed(["hi"])
