"""Load a validated CSV folder into a new DuckDB file."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from radar.db import prune_old, set_current
from radar.ingest.contract import CONTRACT_VERSION, TABLES, Table
from radar.ingest.validate import ValidationReport, lit, q, stg, typed_select, validate
from radar.metrics import VIEWS_SQL


class ValidationFailedError(Exception):
    def __init__(self, report: ValidationReport):
        self.report = report
        super().__init__(report.summary())


@dataclass(frozen=True)
class LoadResult:
    db_path: Path
    report: ValidationReport
    meta: dict[str, str]
    post_load: object = None  # whatever the post_load step returned


def _create_table(con: duckdb.DuckDBPyConnection, table: Table) -> None:
    cols = ", ".join(
        f"{q(c.name)} {c.type}{'' if c.nullable else ' NOT NULL'}" for c in table.columns
    )
    pk = ", ".join(q(k) for k in table.primary_key)
    con.execute(f"CREATE TABLE {q(table.name)} ({cols}, PRIMARY KEY ({pk}))")
    order = ", ".join(q(k) for k in table.primary_key)
    con.execute(f"INSERT INTO {q(table.name)} {typed_select(table)} ORDER BY {order}")
    con.execute(f"DROP TABLE {stg(table)}")
    con.execute(f"COMMENT ON TABLE {q(table.name)} IS {lit(table.description)}")
    for c in table.columns:
        con.execute(f"COMMENT ON COLUMN {q(table.name)}.{q(c.name)} IS {lit(c.description)}")


def _write_meta(
    con: duckdb.DuckDBPyConnection, csv_dir: Path, report: ValidationReport
) -> dict[str, str]:
    row = con.execute("SELECT max(date) FROM orders").fetchone()
    as_of = row[0].isoformat() if row and row[0] else ""
    meta = {
        "contract_version": CONTRACT_VERSION,
        "loaded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_dir": str(csv_dir.resolve()),
        "as_of": as_of,
        "row_counts": json.dumps(report.row_counts),
        "warnings": str(len(report.warnings)),
    }
    con.execute("CREATE TABLE _meta (key VARCHAR PRIMARY KEY, value VARCHAR)")
    con.executemany("INSERT INTO _meta VALUES (?, ?)", list(meta.items()))
    return meta


def load_csv_dir(
    csv_dir: Path,
    db_dir: Path,
    keep: int = 3,
    post_load: Callable[[duckdb.DuckDBPyConnection], object] | None = None,
) -> LoadResult:
    """Validate `csv_dir` and load it into a fresh database, then make it current.

    Raises ValidationFailedError (with the full report) if any check fails; the
    current database is left untouched in that case. `post_load` runs on the new
    database before it becomes current (alerts are built there).
    """
    db_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    db_path = db_dir / f"radar_{stamp}.duckdb"

    con = duckdb.connect(str(db_path))
    try:
        report = validate(con, csv_dir)
        if not report.ok:
            raise ValidationFailedError(report)
        for table in TABLES:
            _create_table(con, table)
        con.execute(VIEWS_SQL.read_text(encoding="utf-8"))
        extra = post_load(con) if post_load else None
        meta = _write_meta(con, csv_dir, report)
        con.execute("CHECKPOINT")
    except BaseException:
        con.close()
        db_path.unlink(missing_ok=True)
        db_path.with_name(db_path.name + ".wal").unlink(missing_ok=True)
        raise
    con.close()

    set_current(db_dir, db_path)
    prune_old(db_dir, keep=keep)
    return LoadResult(db_path=db_path, report=report, meta=meta, post_load=extra)
