import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.rag.embed import Embedder
from engine.db import Chunk, Document

CHUNK_CHARS = 800


@dataclass(frozen=True)
class Match:
    title: str
    text: str
    score: float


def split(content: str, limit: int = CHUNK_CHARS) -> list[str]:
    """Packs whole paragraphs together up to the limit. Only a longer paragraph gets cut."""
    chunks: list[str] = []
    current = ""
    for paragraph in filter(None, (part.strip() for part in content.split("\n\n"))):
        if current and len(current) + len(paragraph) + 2 > limit:
            chunks.append(current)
            current = ""
        current = f"{current}\n\n{paragraph}" if current else paragraph
        while len(current) > limit:
            cut = current.rfind(" ", 1, limit)
            cut = cut if cut > 0 else limit
            chunks.append(current[:cut])
            current = current[cut:].strip()
    if current:
        chunks.append(current)
    return chunks


async def add_document(
    session: AsyncSession, embedder: Embedder, tenant_id: str, title: str, content: str
) -> uuid.UUID:
    """Adding a title the tenant already has replaces the old version."""
    pieces = split(content)
    vectors = await embedder.embed([f"{title}\n\n{piece}" for piece in pieces]) if pieces else []
    # Two uploads of one title at the same time would each miss the other and leave both.
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"{tenant_id}/{title}", 0)))
    )
    await session.execute(
        delete(Document).where(Document.tenant_id == tenant_id, Document.title == title)
    )
    document = Document(tenant_id=tenant_id, title=title, content=content)
    session.add(document)
    await session.flush()
    session.add_all(
        Chunk(
            document_id=document.id,
            chunk_index=index,
            content=piece,
            embedding=vector,
            metadata_={"embedder": embedder.name},
        )
        for index, (piece, vector) in enumerate(zip(pieces, vectors, strict=True))
    )
    await session.flush()
    return document.id


async def search(
    session: AsyncSession, embedder: Embedder, tenant_id: str, query: str, limit: int
) -> list[Match]:
    [vector] = await embedder.embed([query])
    # Measures every chunk the tenant has. The vector index would look for neighbours first and
    # filter by tenant after, which can miss a small tenant's chunks altogether.
    mine = (
        select(
            Document.title,
            Chunk.content,
            Chunk.embedding.cosine_distance(vector).label("distance"),
        )
        .join(Document, Document.id == Chunk.document_id)
        .where(
            Document.tenant_id == tenant_id,
            # Vectors from different embedders can't be compared.
            Chunk.metadata_["embedder"].astext == embedder.name,
        )
        .cte("mine")
        .prefix_with("MATERIALIZED")
    )
    rows = await session.execute(select(mine).order_by(mine.c.distance).limit(limit))
    return [Match(title, content, round(1 - far, 3)) for title, content, far in rows]
