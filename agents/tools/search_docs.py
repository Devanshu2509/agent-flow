from pydantic import BaseModel, Field

from agents.rag.embed import default_embedder
from agents.rag.store import search
from engine.events import Json
from engine.tools import Tool, ToolCallContext


class SearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=1000, description="What to look for.")
    limit: int = Field(3, ge=1, le=8, description="How many passages to return.")


async def find_passages(wanted: SearchInput, call: ToolCallContext) -> Json:
    matches = await search(
        call.session, default_embedder(), call.info.tenant_id, wanted.query, wanted.limit
    )
    return {
        "results": [
            {"title": match.title, "text": match.text, "score": match.score} for match in matches
        ]
    }


search_docs = Tool(
    name="search_docs",
    description="Search the company's help articles. Returns the closest passages.",
    input=SearchInput,
    fn=find_passages,
)
