import asyncio
import sqlite3
import time
from pathlib import Path

from pydantic import BaseModel, Field

from engine.events import Json
from engine.tools import Tool, ToolCallContext, ToolError

SHOP = (Path(__file__).parent / "demo_shop.sql").read_text(encoding="utf-8")
MAX_ROWS = 50
MAX_COLUMNS = 30
MAX_VALUE_BYTES = 5_000
MAX_CHARS = 15_000
TIMEOUT_SECONDS = 2.0

READS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_RECURSIVE}
FUNCTIONS = {
    *("abs", "avg", "coalesce", "count", "date", "datetime", "group_concat", "ifnull"),
    *("julianday", "length", "like", "lower", "max", "min", "nullif", "round", "strftime"),
    *("substr", "sum", "total", "trim", "upper"),
}


class QueryInput(BaseModel):
    sql: str = Field(min_length=1, max_length=4000, description="One SQLite SELECT statement.")


def allow(action: int, first: str | None, second: str | None, *_: str | None) -> int:
    reads = action in READS
    calls = action == sqlite3.SQLITE_FUNCTION and (second or "").lower() in FUNCTIONS
    return sqlite3.SQLITE_OK if reads or calls else sqlite3.SQLITE_DENY


def query(sql: str) -> Json:
    """Each call gets its own in-memory copy, so model-written SQL never touches our database."""
    shop = sqlite3.connect(":memory:")
    try:
        shop.executescript(SHOP)
        deadline = time.monotonic() + TIMEOUT_SECONDS
        shop.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
        shop.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, MAX_COLUMNS)
        shop.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
        shop.set_authorizer(allow)
        found = shop.execute(sql)
        rows = found.fetchmany(MAX_ROWS + 1)
    except (sqlite3.Error, sqlite3.Warning, ValueError) as error:
        raise ToolError(f"query failed: {error}") from error
    finally:
        shop.close()

    if found.description is None:
        raise ToolError("query failed: that isn't a SELECT statement")
    values = [[None if value is None else str(value) for value in row] for row in rows[:MAX_ROWS]]
    if sum(len(value or "") for row in values for value in row) > MAX_CHARS:
        raise ToolError("the result is too big, ask for fewer rows or columns")
    return {
        "columns": [column[0] for column in found.description],
        "rows": values,
        "more_rows": len(rows) > MAX_ROWS,
    }


async def ask_shop(wanted: QueryInput, call: ToolCallContext) -> Json:
    return await asyncio.to_thread(query, wanted.sql)


sql_query = Tool(
    name="sql_query",
    description=(
        "Run one read-only SQLite query on the demo shop."
        " Tables: customers(id, email, plan, joined),"
        " orders(id, customer_id, item, amount_cents, status, ordered)."
        f" Returns at most {MAX_ROWS} rows."
    ),
    input=QueryInput,
    fn=ask_shop,
)
