import pytest
from fastapi.testclient import TestClient

from api.fields import storable
from api.main import create_app
from api.overview import shorten
from tests.unit.test_health import unreachable_settings


def deep(levels: int) -> object:
    value: object = 1
    for _ in range(levels):
        value = [value]
    return value


@pytest.mark.parametrize(
    "value",
    ["a\x00b", "\ud83d", {"a\x00": 1}, {"a": [{"b": "\x00"}]}, float("nan"), [float("inf")]],
)
def test_text_postgres_cannot_store_is_refused(value: object) -> None:
    with pytest.raises(ValueError, match="can't be stored"):
        storable(value)


def test_nesting_too_deep_is_refused() -> None:
    with pytest.raises(ValueError, match="can't be stored"):
        storable(deep(200_000))


def test_ordinary_values_pass() -> None:
    value = {"text": "\\u0000 नमस्ते 🎉", "list": [1, 2.5, None, True]}
    assert storable(value) == value


def test_every_error_has_the_same_shape() -> None:
    settings = unreachable_settings().model_copy(update={"api_keys": {"key": "t1"}})
    known = {"X-API-Key": "key"}
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        answers = [
            client.get("/nothing"),
            client.delete("/runs"),
            client.get("/runs"),
            client.get("/runs?limit=0", headers=known),
            # The database is down, so this one is our fault.
            client.get("/runs", headers=known),
        ]
    assert [(answer.status_code, answer.json()["error"]["code"]) for answer in answers] == [
        (404, "not_found"),
        (405, "method_not_allowed"),
        (401, "unauthorized"),
        (422, "invalid_request"),
        (500, "internal"),
    ]
    for answer in answers:
        assert set(answer.json()["error"]) == {"code", "message", "details"}
    assert "127.0.0.1" not in answers[-1].text


def test_docs_describe_the_whole_api() -> None:
    paths = create_app(unreachable_settings()).openapi()["paths"]
    assert {path for path in paths if path.startswith("/runs")} == {
        "/runs",
        "/runs/search",
        "/runs/summary",
        "/runs/{run_id}",
        "/runs/{run_id}/events",
        "/runs/{run_id}/stream",
        "/runs/{run_id}/cancel",
        "/runs/{run_id}/replay",
    }


def test_lists_cut_long_texts_wherever_they_are() -> None:
    long = "x" * 5000
    cut = shorten({"body": long, "more": [{"text": long}], "n": 1, "short": "hi"})
    assert cut["body"] == cut["more"][0]["text"] == "x" * 300 + "…"
    assert (cut["n"], cut["short"], shorten(None)) == (1, "hi", None)
