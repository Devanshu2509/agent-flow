import asyncio

import httpx2
import pytest

from agents.tools import http_get
from agents.tools.http_get import MAX_BYTES, MAX_CHARS, check_url, fetch
from engine.tools import ToolError

HOSTS = ["Status.example.com"]
PAGE = "https://status.example.com/"


def replying(text: str = "", kind: str = "text/plain", status: int = 200) -> httpx2.MockTransport:
    return httpx2.MockTransport(
        lambda _: httpx2.Response(status, content=text.encode(), headers={"content-type": kind})
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://status.example.com/",
        "https://evil.example.com/",
        "https://status.example.com.evil.io/",
        "https://status.example.com@evil.io/",
        "https://user:pw@status.example.com/",
        "https://status.example.com:8443/",
        "https://169.254.169.254/latest/meta-data",
        "https://localhost/",
        "https://evil.io\\@status.example.com/",
        "https://evil.io#@status.example.com/",
        "file:///etc/passwd",
        "//status.example.com/",
        "nonsense",
        "",
    ],
)
def test_addresses_off_the_list_are_refused(url: str) -> None:
    with pytest.raises(ToolError):
        check_url(url, HOSTS)


def test_refusal_names_the_allowed_sites() -> None:
    with pytest.raises(ToolError, match=r"Allowed sites: status\.example\.com"):
        check_url("https://evil.io/", HOSTS)
    with pytest.raises(ToolError, match="Allowed sites: none"):
        check_url(PAGE, [])


async def test_reads_an_allowed_page() -> None:
    assert await fetch("https://STATUS.example.com/", HOSTS, replying("all\0 good")) == {
        "status": 200,
        "text": "all good",
        "cut_short": False,
    }


async def test_error_pages_are_shown_to_the_model() -> None:
    page = await fetch(PAGE, HOSTS, replying("not here", status=404))
    assert (page["status"], page["text"]) == (404, "not here")


async def test_html_becomes_readable_text() -> None:
    html = (
        "<html><head><title>Status</title><style>p {}</style><script>steal()</script></head>"
        "<body><h1>All   good</h1><p>Since <b>9&nbsp;am</b> &amp; on.</p></body></html>"
    )
    page = await fetch(PAGE, HOSTS, replying(html, "text/html; charset=utf-8"))
    assert page["text"].split("\n") == ["Status", "All good", "Since", "9 am", "& on."]


async def test_redirects_are_not_followed() -> None:
    seen = []

    def bounce(request: httpx2.Request) -> httpx2.Response:
        seen.append(str(request.url))
        return httpx2.Response(302, headers={"location": "http://169.254.169.254/"})

    with pytest.raises(ToolError, match="redirects"):
        await fetch(PAGE, HOSTS, httpx2.MockTransport(bounce))
    assert seen == [PAGE]


async def test_download_stops_at_the_limit() -> None:
    sent = 0

    class Endless(httpx2.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[no-untyped-def]
            nonlocal sent
            while True:
                sent += 10_000
                yield b"x" * 10_000

    endless = httpx2.MockTransport(
        lambda _: httpx2.Response(200, stream=Endless(), headers={"content-type": "text/plain"})
    )
    page = await fetch(PAGE, HOSTS, endless)
    assert (len(page["text"]), page["cut_short"]) == (MAX_CHARS, True)
    assert sent <= MAX_BYTES + 20_000


async def test_binary_files_are_refused() -> None:
    with pytest.raises(ToolError, match="image/png"):
        await fetch(PAGE, HOSTS, replying("x", "image/png"))


async def test_slow_and_broken_sites_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    async def hang(request: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(30)
        return httpx2.Response(200)

    def broken(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route")

    monkeypatch.setattr(http_get, "TIMEOUT_SECONDS", 0.05)
    with pytest.raises(ToolError, match="TimeoutError"):
        await fetch(PAGE, HOSTS, httpx2.MockTransport(hang))
    with pytest.raises(ToolError, match="ConnectError"):
        await fetch(PAGE, HOSTS, httpx2.MockTransport(broken))
