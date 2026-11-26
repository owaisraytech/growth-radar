"""Metrics layer: exact numbers on the hand-made sample, and internal consistency on the
full generated dataset (every breakdown adds up to the headline KPIs)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import duckdb
import pytest

from radar.db import connect_read_only
from radar.ingest.load import load_csv_dir
from radar.metrics.queries import (
    DIMENSIONS,
    Filters,
    Period,
    breakdown_query,
    kpi_query,
    monthly_query,
    periods,
    read_dates,
    rows_query,
    rows_summary_query,
)

from conftest import FIXTURES, Generated

OCT, NOV = date(2026, 10, 1), date(2026, 11, 1)
OCT_NOV = Period("t", "Oct-Nov 2026", OCT, NOV)


@pytest.fixture(scope="module")
def mini(tmp_path_factory: pytest.TempPathFactory) -> Iterator[duckdb.DuckDBPyConnection]:
    result = load_csv_dir(FIXTURES / "mini", tmp_path_factory.mktemp("mini") / "db")
    con = connect_read_only(result.db_path)
    yield con
    con.close()


@pytest.fixture(scope="module")
def full(generated: Generated) -> Iterator[duckdb.DuckDBPyConnection]:
    con = connect_read_only(generated.db_path)
    yield con
    con.close()


def test_dates_come_from_the_data(mini: duckdb.DuckDBPyConnection):
    d = read_dates(mini)
    assert (d.as_of, d.last_closed_month) == (date(2026, 11, 20), NOV)


def test_periods_use_closed_months():
    p = periods(date(2026, 10, 1))
    assert (p["last_3m"].start, p["last_3m"].end) == (date(2026, 8, 1), date(2026, 10, 1))
    assert p["ytd"].start == date(2026, 1, 1)
    assert p["last_12m"].ly_start == date(2024, 11, 1)


def test_kpis_exact_on_sample(mini: duckdb.DuckDBPyConnection):
    k = kpi_query(Filters(), OCT_NOV).run(mini).iloc[0]
    assert k.orders == pytest.approx(302_500)
    assert k.sales == pytest.approx(266_500)
    assert k.plan == pytest.approx(245_000)
    assert k.variance == pytest.approx(21_500)
    assert k.variance_pct == pytest.approx(21_500 / 245_000)

    ie = kpi_query(Filters(country=("IE",)), OCT_NOV).run(mini).iloc[0]
    assert (ie.orders, ie.sales, ie.plan) == pytest.approx((286_000, 250_000, 225_000))


def test_plan_is_blank_when_filters_go_below_its_grain(mini: duckdb.DuckDBPyConnection):
    f = Filters(industry=("Life sciences",))
    assert not f.plan_comparable
    k = kpi_query(f, OCT_NOV).run(mini).iloc[0]
    assert k.sales == pytest.approx(250_000)
    assert k.plan is None or k.plan != k.plan  # NULL


def test_monthly_series(mini: duckdb.DuckDBPyConnection):
    m = monthly_query(Filters(), OCT, NOV).run(mini)
    assert list(m["orders"]) == pytest.approx([262_000, 40_500])
    assert list(m["plan"]) == pytest.approx([125_000, 120_000])


def test_displayed_sql_is_runnable_and_gives_the_same_answer(mini: duckdb.DuckDBPyConnection):
    q = kpi_query(Filters(country=("IE", "BE"), product_line=("Valves & actuators",)), OCT_NOV)
    shown = q.display()
    assert "?" not in shown
    assert "'IE'" in shown and "DATE '2026-10-01'" in shown
    assert mini.execute(shown).df().equals(q.run(mini))


def test_filter_values_are_parameters_not_sql(mini: duckdb.DuckDBPyConnection):
    evil = "IE' OR 1=1 --"
    q = rows_query("orders", Filters(country=(evil,)), None, None)
    assert q.run(mini).empty
    assert "'IE'' OR 1=1 --'" in q.display()


def test_rows_and_summary_agree(mini: duckdb.DuckDBPyConnection):
    f = Filters(country=("IE",))
    rows = rows_query("orders", f, OCT, NOV).run(mini)
    summary = rows_summary_query("orders", f, OCT, NOV).run(mini).iloc[0]
    assert len(rows) == summary["rows"] == 2
    assert rows["value"].sum() == pytest.approx(summary["total"]) == pytest.approx(286_000)
    signals = rows_query("signals", Filters(industry=("Specialty chemicals",)), None, None)
    assert list(signals.run(mini)["signal_id"]) == ["G000002"]


@pytest.mark.parametrize("dim", list(DIMENSIONS))
def test_breakdowns_add_up_to_kpis_on_full_data(full: duckdb.DuckDBPyConnection, dim: str):
    d = read_dates(full)
    p = periods(d.last_closed_month)["last_12m"]
    for f in (Filters(), Filters(country=("DE", "ES")), Filters(industry=("Chemicals",))):
        k = kpi_query(f, p).run(full).iloc[0]
        b = breakdown_query(f, p, dim).run(full)  # type: ignore[arg-type]
        assert b["orders"].sum() == pytest.approx(k.orders)
        assert b["sales"].sum() == pytest.approx(k.sales)
        assert b["sales_last_year"].sum() == pytest.approx(k.sales_last_year)
        if f.plan_comparable and dim in ("country", "product_line"):
            assert b["plan"].sum() == pytest.approx(k.plan)


def test_monthly_adds_up_to_kpis_on_full_data(full: duckdb.DuckDBPyConnection):
    d = read_dates(full)
    p = periods(d.last_closed_month)["ytd"]
    k = kpi_query(Filters(), p).run(full).iloc[0]
    m = monthly_query(Filters(), p.start, p.end).run(full)
    assert m["orders"].sum() == pytest.approx(k.orders)
    assert m["sales"].sum() == pytest.approx(k.sales)
    assert m["plan"].sum() == pytest.approx(k.plan)


def test_refresh_is_fast(generated: Generated, tmp_path: Path):
    """A regenerated CSV set must refresh the app well inside the 5-minute target."""
    import time

    started = time.perf_counter()
    load_csv_dir(generated.csv_dir, tmp_path / "db")
    assert time.perf_counter() - started < 60
