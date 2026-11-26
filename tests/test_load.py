from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from radar.db import connect_read_only, current_db_path, read_meta
from radar.ingest.load import ValidationFailedError, load_csv_dir

from conftest import edit_csv, set_value


def test_load_creates_typed_tables_and_meta(mini_dir: Path, tmp_path: Path):
    db_dir = tmp_path / "db"
    result = load_csv_dir(mini_dir, db_dir)

    assert current_db_path(db_dir) == result.db_path
    meta = read_meta(result.db_path)
    assert meta["as_of"] == "2026-11-20"
    assert json.loads(meta["row_counts"])["orders"] == 4

    con = connect_read_only(result.db_path)
    try:
        types = dict(
            con.execute("SELECT column_name, column_type FROM (DESCRIBE orders)").fetchall()
        )
        assert types["date"] == "DATE"
        assert types["value"] == "DOUBLE"
        assert types["units"] == "INTEGER"
        row = con.execute("SELECT sum(value) FROM orders").fetchone()
        assert row is not None and row[0] == pytest.approx(302_500)
        # blank days_to_follow_up loads as NULL, not 0
        open_quote = con.execute(
            "SELECT days_to_follow_up FROM quotes WHERE quote_id = 'Q000003'"
        ).fetchone()
        assert open_quote == (None,)
        comment = con.execute(
            "SELECT comment FROM duckdb_columns() WHERE table_name = 'orders' "
            "AND column_name = 'unit_cost'"
        ).fetchone()
        assert comment is not None and "cost" in comment[0]
    finally:
        con.close()


def test_failed_validation_keeps_current_database(mini_dir: Path, tmp_path: Path):
    db_dir = tmp_path / "db"
    first = load_csv_dir(mini_dir, db_dir)
    edit_csv(mini_dir / "orders.csv", set_value("date", "not-a-date"))

    with pytest.raises(ValidationFailedError) as err:
        load_csv_dir(mini_dir, db_dir)

    assert not err.value.report.ok
    assert current_db_path(db_dir) == first.db_path
    assert sorted(p.name for p in db_dir.glob("radar_*")) == [first.db_path.name]


def test_reload_switches_pointer_and_prunes(mini_dir: Path, tmp_path: Path):
    db_dir = tmp_path / "db"
    paths = [load_csv_dir(mini_dir, db_dir, keep=2).db_path for _ in range(4)]
    assert current_db_path(db_dir) == paths[-1]
    assert sorted(db_dir.glob("radar_*.duckdb")) == sorted(paths[-2:])


def test_read_only_connection_cannot_read_files(mini_dir: Path, tmp_path: Path):
    result = load_csv_dir(mini_dir, tmp_path / "db")
    con = connect_read_only(result.db_path)
    try:
        with pytest.raises(duckdb.Error):
            con.execute(f"SELECT * FROM read_csv('{(mini_dir / 'orders.csv').as_posix()}')")
        with pytest.raises(duckdb.Error):
            con.execute("DELETE FROM orders")
    finally:
        con.close()
