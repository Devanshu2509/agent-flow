import asyncio
from collections.abc import Collection
from html.parser import HTMLParser

import httpx2
from pydantic import BaseModel, Field

from engine.config import get_settings
from engine.events import Json
from engine.tools import Tool, ToolCallContext, ToolError

MAX_BYTES = 500_000
MAX_CHARS = 15_000
TIMEOUT_SECONDS = 10.0
TEXT_TYPES = ("text/", "application/json", "application/xml")


class UrlInput(BaseModel):
    url: str = Field(max_length=2000, description="An https address on an allowed site.")


class PageText(HTMLParser):
    hidden = frozenset({"script", "style", "noscript", "template", "svg"})

    def __init__(self) -> None:
        super().__init__()
        self.skipping = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.skipping += tag in self.hidden

    def handle_endtag(self, tag: str) -> None:
        if self.skipping:
            self.skipping -= tag in self.hidden

    def handle_data(self, data: str) -> None:
        if not self.skipping and data.strip():
            self.parts.append(" ".join(data.split()))


def readable(html: str) -> str:
    page = PageText()
    page.feed(html)
    page.close()
    return "\n".join(page.parts)


def check_url(raw: str, allowed_hosts: Collection[str]) -> httpx2.URL:
    try:
        url = httpx2.URL(raw)
    except (httpx2.InvalidURL, ValueError) as error:
        raise ToolError(f"not a valid address: {error}") from error
    if url.scheme != "https" or url.port not in (None, 443) or url.userinfo:
        raise ToolError("only plain https addresses are allowed")
    allowed = sorted(host.lower() for host in allowed_hosts)
    if url.host not in allowed:
        raise ToolError(
            f"{url.host or 'that address'} is not allowed. Allowed sites:"
            f" {', '.join(allowed) or 'none'}"
        )
    return url


async def fetch(
    raw: str, allowed_hosts: Collection[str], transport: httpx2.AsyncBaseTransport | None = None
) -> Json:
    url = check_url(raw, allowed_hosts)
    try:
        async with (
            asyncio.timeout(TIMEOUT_SECONDS),
            httpx2.AsyncClient(
                follow_redirects=False, trust_env=False, transport=transport
            ) as client,
            client.stream("GET", url) as response,
        ):
            # Following it could lead off the allowed list, so the model has to ask again.
            if response.is_redirect:
                raise ToolError(f"it redirects to {response.headers.get('location')}")
            kind = response.headers.get("content-type", "").lower()
            if not kind.startswith(TEXT_TYPES):
                raise ToolError(f"can't read content of type {kind or 'unknown'}")
            body = b""
            async for part in response.aiter_bytes():
                body += part
                if len(body) > MAX_BYTES:
                    break
            encoding = response.encoding or "utf-8"
    except (httpx2.HTTPError, TimeoutError) as error:
        raise ToolError(f"couldn't fetch it: {type(error).__name__}") from error

    # Postgres can't store NUL characters.
    text = body[:MAX_BYTES].decode(encoding, errors="replace").replace("\0", "")
    if kind.startswith("text/html"):
        text = readable(text)
    return {
        "status": response.status_code,
        "text": text[:MAX_CHARS],
        "cut_short": len(body) > MAX_BYTES or len(text) > MAX_CHARS,
    }


async def get_page(page: UrlInput, call: ToolCallContext) -> Json:
    return await fetch(page.url, get_settings().http_allowed_hosts)


http_get = Tool(
    name="http_get",
    description="Read a web page or JSON document from an allowed site.",
    input=UrlInput,
    fn=get_page,
)
