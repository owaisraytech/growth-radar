"""SQL guard for the chat. The model's SQL runs only if it is one read-only SELECT over the
radar's tables and views.

This is the second line of defence: the app's connection is already read-only with external
file access disabled (`radar.db.connect_read_only`).
"""

from __future__ import annotations

import threading

import duckdb
import pandas as pd
import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

ALLOWED_TABLES = frozenset(
    {
        "v_orders",
        "v_sales",
        "v_quotes",
        "v_signals",
        "v_sales_vs_plan",
        "v_dates",
        "customers",
        "plan",
    }
)
_FORBIDDEN_NODES: tuple[type, ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Copy,
    exp.Set,
    exp.Use,
    exp.Transaction,
    exp.Attach,
    exp.Detach,
    exp.Pragma,
)
# Functions that read files, the environment or settings. External access is off anyway.
_FORBIDDEN_FUNC_PREFIXES = (
    "read_",
    "parquet_",
    "sniff_",
    "glob",
    "getenv",
    "current_setting",
    "duckdb_",
    "pragma_",
    "query",
    "iceberg_",
    "delta_",
    "sqlite_",
)
_TODAY = (exp.CurrentDate, exp.CurrentTimestamp, exp.CurrentTime)
_TODAY_NAMES = (
    "now",
    "today",
    "get_current_time",
    "get_current_timestamp",
    "transaction_timestamp",
)

MAX_ROWS = 500
TIMEOUT_S = 15.0


class SqlRejectedError(ValueError):
    """The SQL breaks a guard rule. The message is shown to the model on retry."""


def _func_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    return node.sql_name().lower()


def check_sql(sql: str) -> str:
    """Return the cleaned SQL, or raise SqlRejectedError with the reason."""
    text = sql.strip().rstrip(";").strip()
    if not text:
        raise SqlRejectedError("empty query")
    try:
        statements = [s for s in sqlglot.parse(text, dialect="duckdb") if s is not None]
    except ParseError as e:
        raise SqlRejectedError(f"not valid DuckDB SQL: {str(e).splitlines()[0]}") from None
    if len(statements) != 1:
        raise SqlRejectedError("exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise SqlRejectedError("only SELECT queries are allowed")
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise SqlRejectedError(f"{node.key.upper()} is not allowed; only SELECT")
        if isinstance(node, _TODAY):
            raise SqlRejectedError(
                "do not use today's date; use (SELECT as_of FROM v_dates) for 'now'"
            )
        if isinstance(node, exp.Func):
            name = _func_name(node)
            if name in _TODAY_NAMES:
                raise SqlRejectedError(
                    "do not use today's date; use (SELECT as_of FROM v_dates) for 'now'"
                )
            if name.startswith(_FORBIDDEN_FUNC_PREFIXES):
                raise SqlRejectedError(f"function {name} is not allowed")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise SqlRejectedError("table functions are not allowed in FROM")
        if table.args.get("db") or table.args.get("catalog"):
            raise SqlRejectedError("use table names without a schema or database prefix")
        name = table.name.lower()
        if name not in ALLOWED_TABLES and name not in ctes:
            allowed = ", ".join(sorted(ALLOWED_TABLES))
            raise SqlRejectedError(f"table {name} is not available; use only: {allowed}")
    return text


def run_sql(
    con: duckdb.DuckDBPyConnection, sql: str, max_rows: int = MAX_ROWS, timeout_s: float = TIMEOUT_S
) -> tuple[pd.DataFrame, bool]:
    """Run checked SQL on its own cursor with a row cap and a time limit.

    Returns the rows and whether they were cut at `max_rows`.
    """
    cursor = con.cursor()
    timer = threading.Timer(timeout_s, cursor.interrupt)
    timer.start()
    try:
        df = cursor.execute(f"SELECT * FROM (\n{sql}\n) AS answer LIMIT {max_rows + 1}").df()
    except duckdb.InterruptException:
        raise SqlRejectedError(f"query took longer than {timeout_s:.0f} s") from None
    finally:
        timer.cancel()
        cursor.close()
    return df.head(max_rows), len(df) > max_rows
