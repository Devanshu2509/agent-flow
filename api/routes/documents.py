import uuid
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import AfterValidator, BaseModel, StringConstraints

from agents.rag.embed import default_embedder
from agents.rag.store import add_document
from api.auth import Tenant
from api.fields import storable

router = APIRouter(prefix="/documents", tags=["documents"])


def filled(max_length: int) -> StringConstraints:
    return StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length)


class DocumentIn(BaseModel):
    title: Annotated[str, filled(300), AfterValidator(storable)]
    content: Annotated[str, filled(100_000), AfterValidator(storable)]


class DocumentOut(BaseModel):
    id: uuid.UUID
    title: str


@router.post("", status_code=201)
async def upload(request: Request, tenant: Tenant, body: DocumentIn) -> DocumentOut:
    """Adds an article for `search_docs`. An article with the same title is replaced."""
    async with request.app.state.sessions() as session, session.begin():
        document_id = await add_document(
            session, default_embedder(), tenant, body.title, body.content
        )
    return DocumentOut(id=document_id, title=body.title)
