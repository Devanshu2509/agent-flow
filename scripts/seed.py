import argparse
import asyncio
from pathlib import Path

from agents.rag.embed import default_embedder
from agents.rag.store import add_document
from engine.config import get_settings
from engine.connections import SessionFactory, create_db_engine, create_session_factory

ARTICLES = Path(__file__).parent / "support_docs"


async def seed(sessions: SessionFactory, tenant_id: str) -> int:
    paths = sorted(ARTICLES.glob("*.md"))
    async with sessions() as session, session.begin():
        for path in paths:
            heading, _, content = path.read_text(encoding="utf-8").partition("\n")
            title = heading.removeprefix("# ").strip()
            await add_document(session, default_embedder(), tenant_id, title, content.strip())
    return len(paths)


async def run(tenant_id: str) -> None:
    db = create_db_engine(get_settings())
    try:
        count = await seed(create_session_factory(db), tenant_id)
        print(f"added {count} help articles for tenant {tenant_id}")
    finally:
        await db.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the sample help articles")
    parser.add_argument("--tenant", default="default")
    asyncio.run(run(parser.parse_args().tenant))


if __name__ == "__main__":
    main()
