"""Check a folder of CSVs against the data contract.

All checks run inside DuckDB on a staging copy of each file, read as text. That
way a bad value is reported (with examples) instead of crashing the load.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import duckdb

from radar.ingest.contract import BUSINESS_UNIT_BY_PRODUCT_LINE, TABLES, Column, Table

Severity = Literal["error", "warning"]

# Tables that may legitimately be empty in an export.
_MAY_BE_EMPTY = {"signals"}


@dataclass(frozen=True)
class Issue:
    severity: Severity
    table: str
    column: str | None
    check: str
    message: str
    rows: int = 0
    examples: tuple[str, ...] = ()

    def as_text(self) -> str:
        where = f"{self.table}.{self.column}" if self.column else self.table
        ex = f" e.g. {', '.join(self.examples)}" if self.examples else ""
        rows = f" ({self.rows:,} rows)" if self.rows else ""
        return f"[{self.severity}] {where}: {self.message}{rows}{ex}"


@dataclass
class ValidationReport:
    csv_dir: Path
    issues: list[Issue] = field(default_factory=list)
    row_counts: dict[str, int] = field(default_factory=dict)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def add(self, issue: Issue) -> None:
        self.issues.append(issue)

    def summary(self) -> str:
        status = "OK" if self.ok else "FAILED"
        return (
            f"Validation {status}: {len(self.errors)} errors, {len(self.warnings)} warnings, "
            f"{sum(self.row_counts.values()):,} rows in {len(self.row_counts)} tables"
        )


def q(identifier: str) -> str:
    """Quote a SQL identifier."""
    return '"' + identifier.replace('"', '""') + '"'


def lit(value: str) -> str:
    """Quote a SQL string literal (only for values from our own contract)."""
    return "'" + value.replace("'", "''") + "'"


def stg(table: Table | str) -> str:
    name = table if isinstance(table, str) else table.name
    return q(f"stg_{name}")


def stage_table(con: duckdb.DuckDBPyConnection, table: Table, csv_dir: Path) -> list[Issue]:
    """Create stg_<table> with the contract's columns as trimmed text (blank -> NULL).

    Returns blocking issues (missing file or columns). Extra columns give a warning.
    """
    path = csv_dir / table.file_name
    if not path.is_file():
        return [Issue("error", table.name, None, "file", f"missing file {table.file_name}")]

    raw = q(f"raw_{table.name}")
    try:
        con.execute(
            f"CREATE OR REPLACE TEMP TABLE {raw} AS "
            "SELECT * FROM read_csv(?, all_varchar = true, header = true)",
            [str(path)],
        )
    except duckdb.Error as exc:
        first_line = str(exc).splitlines()[0]
        return [Issue("error", table.name, None, "file", f"cannot read CSV: {first_line}")]

    actual = [r[0] for r in con.execute(f"DESCRIBE {raw}").fetchall()]
    by_norm = {a.strip().lower(): a for a in actual}
    issues: list[Issue] = []
    missing = [c for c in table.column_names if c not in by_norm]
    if missing:
        issues.append(
            Issue("error", table.name, None, "columns", f"missing columns: {', '.join(missing)}")
        )
        return issues
    extra = [a for a in actual if a.strip().lower() not in table.column_names]
    if extra:
        issues.append(
            Issue("warning", table.name, None, "columns", f"extra columns ignored: {extra}")
        )

    select = ", ".join(f"NULLIF(trim({q(by_norm[c])}), '') AS {q(c)}" for c in table.column_names)
    con.execute(f"CREATE OR REPLACE TEMP TABLE {stg(table)} AS SELECT {select} FROM {raw}")
    con.execute(f"DROP TABLE {raw}")
    return issues


def typed_select(table: Table) -> str:
    """SELECT that casts stg_<table> to the contract's types."""
    cols = ", ".join(
        q(c.name) if c.type == "VARCHAR" else f"TRY_CAST({q(c.name)} AS {c.type}) AS {q(c.name)}"
        for c in table.columns
    )
    return f"SELECT {cols} FROM {stg(table)}"


def _count_examples(
    con: duckdb.DuckDBPyConnection,
    source: str,
    where: str,
    example_expr: str,
    params: list[object] | None = None,
) -> tuple[int, tuple[str, ...]]:
    params = params or []
    row = con.execute(f"SELECT count(*) FROM {source} WHERE {where}", params).fetchone()
    count = int(row[0]) if row else 0
    if not count:
        return 0, ()
    ex = con.execute(
        f"SELECT DISTINCT CAST({example_expr} AS VARCHAR) AS v FROM {source} "
        f"WHERE {where} ORDER BY v LIMIT 3",
        params,
    ).fetchall()
    return count, tuple(str(r[0]) for r in ex)


def _check_column(
    con: duckdb.DuckDBPyConnection, table: Table, col: Column, report: ValidationReport
) -> None:
    src = stg(table)
    c = q(col.name)

    def check(severity: Severity, name: str, where: str, message: str, params=None) -> None:
        n, ex = _count_examples(con, src, where, c, params)
        if n:
            report.add(Issue(severity, table.name, col.name, name, message, n, ex))

    if not col.nullable:
        n, _ = _count_examples(con, src, f"{c} IS NULL", "NULL")
        if n:
            report.add(Issue("error", table.name, col.name, "nulls", "blank values", n))

    if col.type != "VARCHAR":
        check(
            "error",
            "type",
            f"{c} IS NOT NULL AND TRY_CAST({c} AS {col.type}) IS NULL",
            f"not a valid {col.type}" + (" (use YYYY-MM-DD)" if col.type == "DATE" else ""),
        )
    if col.allowed:
        check(
            "error",
            "allowed",
            f"{c} IS NOT NULL AND NOT list_contains(?, {c})",
            "value not in allowed list",
            [list(col.allowed)],
        )
    if col.min_value is not None:
        check(
            "error",
            "min",
            f"TRY_CAST({c} AS DOUBLE) < ?",
            f"below minimum {col.min_value:g}",
            [col.min_value],
        )
    if col.month_start:
        check(
            "error",
            "month_start",
            f"day(TRY_CAST({c} AS DATE)) <> 1",
            "must be the first day of a month",
        )


def _check_primary_key(con: duckdb.DuckDBPyConnection, table: Table, report: ValidationReport):
    keys = ", ".join(q(k) for k in table.primary_key)
    dupes = f"(SELECT {keys}, count(*) AS n FROM {stg(table)} GROUP BY ALL HAVING n > 1)"
    key_expr = " || ' / ' || ".join(f"CAST({q(k)} AS VARCHAR)" for k in table.primary_key)
    n, ex = _count_examples(con, dupes, "true", key_expr)
    if n:
        msg = f"duplicate primary key ({', '.join(table.primary_key)})"
        report.add(Issue("error", table.name, None, "primary_key", msg, n, ex))


def _check_foreign_keys(
    con: duckdb.DuckDBPyConnection, table: Table, staged: set[str], report: ValidationReport
) -> None:
    for fk in table.foreign_keys:
        if fk.ref_table not in staged:
            continue
        c = q(fk.column)
        where = (
            f"{c} IS NOT NULL AND {c} NOT IN "
            f"(SELECT {q(fk.ref_column)} FROM {stg(fk.ref_table)} WHERE {q(fk.ref_column)} "
            "IS NOT NULL)"
        )
        n, ex = _count_examples(con, stg(table), where, c)
        if n:
            msg = f"not found in {fk.ref_table}.{fk.ref_column}"
            report.add(Issue("error", table.name, fk.column, "foreign_key", msg, n, ex))


def _check_cross_table(
    con: duckdb.DuckDBPyConnection, staged: set[str], report: ValidationReport
) -> None:
    # Country and industry must match the customer master.
    if "customers" in staged:
        for name in ("orders", "sales", "quotes"):
            if name not in staged:
                continue
            for col in ("country", "industry"):
                source = f"{stg(name)} t JOIN {stg('customers')} c USING (customer_id)"
                n, ex = _count_examples(
                    con, source, f"t.{col} IS DISTINCT FROM c.{col}", "t.customer_id"
                )
                if n:
                    msg = f"{col} differs from customers.{col} for the same customer_id"
                    report.add(Issue("error", name, col, "matches_customer", msg, n, ex))

    # Business unit is fixed by product line.
    expected_bu = (
        "CASE product_line "
        + " ".join(
            f"WHEN {lit(pl)} THEN {lit(bu)}" for pl, bu in BUSINESS_UNIT_BY_PRODUCT_LINE.items()
        )
        + " END"
    )
    for name in ("orders", "sales"):
        if name not in staged:
            continue
        where = f"product_line IS NOT NULL AND business_unit IS DISTINCT FROM ({expected_bu})"
        n, ex = _count_examples(
            con, stg(name), where, "product_line || ' -> ' || coalesce(business_unit, '')"
        )
        if n:
            msg = "business_unit does not match product_line"
            report.add(Issue("error", name, "business_unit", "matches_product_line", msg, n, ex))

    if "signals" in staged:
        n, ex = _count_examples(
            con, stg("signals"), "customer_id IS NULL AND industry IS NULL", "signal_id"
        )
        if n:
            msg = "needs a customer_id or an industry"
            report.add(Issue("error", "signals", None, "has_subject", msg, n, ex))

    if "orders" in staged:
        v = "TRY_CAST(value AS DOUBLE)"
        u = "TRY_CAST(units AS DOUBLE)"
        np_ = "TRY_CAST(net_price AS DOUBLE)"
        lp = "TRY_CAST(list_price AS DOUBLE)"
        n, ex = _count_examples(
            con,
            stg("orders"),
            f"abs({v} - {u} * {np_}) > 0.01 * greatest(abs({v}), 1)",
            "order_id",
        )
        if n:
            msg = "value is not units x net_price (more than 1% off)"
            report.add(Issue("warning", "orders", "value", "value_math", msg, n, ex))
        n, ex = _count_examples(con, stg("orders"), f"{np_} > {lp}", "order_id")
        if n:
            msg = "net_price is above list_price"
            report.add(Issue("warning", "orders", "net_price", "discount", msg, n, ex))

    if "quotes" in staged:
        n, ex = _count_examples(
            con, stg("quotes"), "outcome = 'Lost' AND loss_reason IS NULL", "quote_id"
        )
        if n:
            msg = "lost quote without a loss_reason"
            report.add(Issue("warning", "quotes", "loss_reason", "loss_reason", msg, n, ex))
        n, ex = _count_examples(
            con, stg("quotes"), "outcome <> 'Lost' AND loss_reason IS NOT NULL", "quote_id"
        )
        if n:
            msg = "loss_reason set on a quote that was not lost"
            report.add(Issue("warning", "quotes", "loss_reason", "loss_reason", msg, n, ex))


def validate(con: duckdb.DuckDBPyConnection, csv_dir: Path) -> ValidationReport:
    """Stage every CSV into `con` and check it. Leaves stg_<table> temp tables behind."""
    report = ValidationReport(csv_dir=csv_dir)
    staged: set[str] = set()
    for table in TABLES:
        issues = stage_table(con, table, csv_dir)
        for issue in issues:
            report.add(issue)
        if any(i.severity == "error" for i in issues):
            continue
        staged.add(table.name)
        row = con.execute(f"SELECT count(*) FROM {stg(table)}").fetchone()
        rows = int(row[0]) if row else 0
        report.row_counts[table.name] = rows
        if rows == 0:
            sev: Severity = "warning" if table.name in _MAY_BE_EMPTY else "error"
            report.add(Issue(sev, table.name, None, "rows", "file has no data rows"))
            continue
        for col in table.columns:
            _check_column(con, table, col, report)
        _check_primary_key(con, table, report)

    for table in TABLES:
        if table.name in staged:
            _check_foreign_keys(con, table, staged, report)
    _check_cross_table(con, staged, report)
    return report


def validate_csv_dir(csv_dir: Path) -> ValidationReport:
    """Validate a CSV folder without loading it anywhere."""
    con = duckdb.connect()
    try:
        return validate(con, csv_dir)
    finally:
        con.close()
