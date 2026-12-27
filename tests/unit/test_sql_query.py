import time

import pytest

from agents.tools.sql_query import MAX_ROWS, query
from engine.tools import ToolError

COUNTING = (
    "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n{limit}) SELECT {what} FROM n"
)


def test_reads_the_shop() -> None:
    result = query(
        "SELECT c.plan, count(*) AS paid FROM orders o JOIN customers c ON c.id = o.customer_id"
        " WHERE o.status = 'paid' GROUP BY c.plan ORDER BY c.plan"
    )
    assert result == {
        "columns": ["plan", "paid"],
        "rows": [["pro", "2"], ["team", "2"]],
        "more_rows": False,
    }


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "UPDATE orders SET amount_cents = 0",
        "DROP TABLE orders",
        "INSERT INTO orders (id) VALUES (9)",
        "WITH gone AS (SELECT 1) DELETE FROM orders",
        "CREATE TEMP TABLE t (x)",
        "ATTACH DATABASE 'other.db' AS other",
        "VACUUM INTO 'copy.db'",
        "PRAGMA table_info(orders)",
        "SELECT * FROM pragma_database_list",
        "SELECT load_extension('x')",
        "SELECT randomblob(10)",
        "SELECT 1; SELECT 2",
        "SELECT nope FROM orders",
        "BEGIN",
        "-- nothing here",
        "SELECT '\0'",
    ],
)
def test_anything_but_one_read_is_refused(sql: str) -> None:
    with pytest.raises(ToolError):
        query(sql)


def test_one_call_cannot_affect_the_next() -> None:
    with pytest.raises(ToolError):
        query("DELETE FROM orders")
    assert query("SELECT count(*) FROM orders")["rows"] == [["6"]]


def test_runaway_query_is_stopped() -> None:
    started = time.monotonic()
    with pytest.raises(ToolError, match="interrupted"):
        query(COUNTING.format(limit="", what="count(*)"))
    assert time.monotonic() - started < 5


def test_rows_are_capped() -> None:
    result = query(COUNTING.format(limit=" LIMIT 500", what="i"))
    assert (len(result["rows"]), result["more_rows"]) == (MAX_ROWS, True)


@pytest.mark.parametrize(
    "what",
    [
        ", ".join(["i"] * 40),
        "(SELECT group_concat(a.item) FROM orders a, orders b, orders c, orders d)",
        ", ".join(["(SELECT group_concat(a.item) FROM orders a, orders b)"] * 20),
    ],
)
def test_huge_results_are_refused(what: str) -> None:
    with pytest.raises(ToolError):
        query(COUNTING.format(limit=" LIMIT 50", what=what))
