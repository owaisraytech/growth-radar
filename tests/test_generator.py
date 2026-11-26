"""The generator: valid output, same seed -> same bytes, and every story visible in the data.

These check the data, not the detectors. They use plain SQL so a failing story is
easy to inspect by hand.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import pytest
import yaml

from radar.db import connect_read_only
from radar.generate.generator import ANSWER_KEY_FILE, generate
from radar.generate.names import is_blocked
from radar.generate.spec import StoriesSpec, load_dataset_spec, load_stories
from radar.ingest.contract import TABLES
from radar.ingest.load import load_csv_dir

from conftest import ROOT, Generated

CONFIG = ROOT / "config"


@dataclass
class Dataset:
    con: duckdb.DuckDBPyConnection
    key: dict[str, Any]
    csv_dir: Path

    def story(self, story_id: str) -> dict[str, Any]:
        return next(s for s in self.key["stories"] if s["id"] == story_id)

    def one(self, sql: str, params: list[object] | None = None) -> Any:
        row = self.con.execute(sql, params or []).fetchone()
        assert row is not None
        return row[0]


def _build(tmp: Path, stories: StoriesSpec, **dataset_changes: Any) -> Dataset:
    ds = load_dataset_spec(CONFIG / "dataset.yaml").model_copy(update=dataset_changes)
    result = generate(ds, stories, tmp / "csv")
    loaded = load_csv_dir(tmp / "csv", tmp / "db")
    assert loaded.report.issues == [], [i.as_text() for i in loaded.report.issues]
    con = connect_read_only(loaded.db_path)
    return Dataset(con, result.answer_key, tmp / "csv")


@pytest.fixture(scope="module")
def data(generated: Generated) -> Iterator[Dataset]:
    con = connect_read_only(generated.db_path)
    yield Dataset(con, generated.key, generated.csv_dir)
    con.close()


def test_output_is_valid_and_sized_for_the_demo(data: Dataset):
    counts = {t.name: data.one(f"SELECT count(*) FROM {t.name}") for t in TABLES}
    assert 380 <= counts["customers"] <= 450
    assert 40_000 <= counts["orders"] <= 150_000
    assert counts["plan"] == 12 * 5 * (36 + 2)  # 36 closed months plus Nov and Dec plan
    assert data.one("SELECT max(date) FROM orders").isoformat() == "2026-11-20"
    assert data.one("SELECT max(month) FROM sales").isoformat() == "2026-10-01"
    assert (data.csv_dir / ANSWER_KEY_FILE).is_file()


def test_names_are_fictional_unique_and_ids_do_not_reveal_stories(data: Dataset):
    names = [r[0] for r in data.con.execute("SELECT name FROM customers").fetchall()]
    assert len(names) == len(set(names))
    assert not [n for n in names if is_blocked(n)]
    story_ids = {data.story("S3")["keys"]["customer_id"], data.story("S4")["keys"]["customer_id"]}
    numbers = sorted(int(c[1:]) for c in story_ids)
    assert numbers[0] < 400  # story customers are shuffled in, not appended at the end


def test_seasonality_august_dip(data: Dataset):
    by_month = dict(
        data.con.execute(
            "SELECT month(date), sum(value) FROM orders WHERE year(date) IN (2024, 2025) GROUP BY 1"
        ).fetchall()
    )
    average = sum(by_month.values()) / 12
    assert by_month[8] < 0.85 * average
    assert by_month[12] > average


def test_s1_ireland_greenfield_drop_with_us_plant_signals(data: Dataset):
    seg = "country = 'IE' AND industry = 'Life sciences' AND order_type = 'Greenfield project'"
    window = "month(date) BETWEEN 5 AND 10"
    now = data.one(f"SELECT sum(value) FROM orders WHERE {seg} AND {window} AND year(date) = 2026")
    before = data.one(
        f"SELECT sum(value) FROM orders WHERE {seg} AND {window} AND year(date) = 2025"
    )
    assert now < 0.5 * before
    ids = data.story("S1")["customer_ids"]
    rows = data.con.execute(
        "SELECT type, headline FROM signals WHERE list_contains(?, customer_id)", [ids]
    ).fetchall()
    assert len(rows) == 3 and all(t == "New plant" for t, _ in rows)
    assert all(
        any(p in h for p in ("North Carolina", "Indiana", "Texas", "Ohio", "Massachusetts"))
        for _, h in rows
    )


def test_s2_price_up_volume_down_margin_up_share_leaking(data: Dataset):
    def stats(countries: str, year: int) -> tuple[float, float, float]:
        row = data.con.execute(f"""
            SELECT avg(net_price), sum(units), sum(value - units * unit_cost) / sum(value)
            FROM orders
            WHERE product_line = 'Valves & actuators' AND order_type = 'Maintenance & spares'
              AND country {countries} AND month(date) BETWEEN 3 AND 10 AND year(date) = {year}
        """).fetchone()
        assert row is not None
        return row

    p25, u25, m25 = stats("IN ('DE','FR','IT')", 2025)
    p26, u26, m26 = stats("IN ('DE','FR','IT')", 2026)
    c25, _, _ = stats("NOT IN ('DE','FR','IT')", 2025)
    c26, _, _ = stats("NOT IN ('DE','FR','IT')", 2026)
    assert p26 / p25 - 1 > 0.07 and (p26 / p25) - (c26 / c25) > 0.05  # price up vs control
    assert u26 / u25 - 1 < -0.15  # units down
    assert m26 > m25 + 0.02  # margin looks fine (better, even)

    def quotes(year: int) -> tuple[float, float]:
        row = data.con.execute(f"""
            SELECT avg(CASE outcome WHEN 'Won' THEN 1.0 WHEN 'Lost' THEN 0.0 END),
                   avg(CASE WHEN outcome = 'Lost' THEN (loss_reason = 'Price')::INT END)
            FROM quotes
            WHERE product_line = 'Valves & actuators' AND country IN ('DE','FR','IT')
              AND month(date) BETWEEN 3 AND 10 AND year(date) = {year}
        """).fetchone()
        assert row is not None
        return row

    win25, _ = quotes(2025)
    win26, price_share26 = quotes(2026)
    assert win26 < win25 - 0.07  # share of quoted business won is leaking
    assert price_share26 > 0.5


def test_s3_silent_decline_three_quarters_no_lost_quote(data: Dataset):
    cid = data.story("S3")["keys"]["customer_id"]
    assert data.one("SELECT installed_base FROM customers WHERE customer_id = ?", [cid]) == "Large"
    q = dict(
        data.con.execute(
            "SELECT date_trunc('quarter', date)::DATE, sum(value) FROM orders "
            "WHERE customer_id = ? AND order_type = 'Maintenance & spares' GROUP BY 1",
            [cid],
        ).fetchall()
    )
    keys = sorted(q)
    current = [k for k in keys if k.year == 2026][:3]
    assert len(current) == 3
    assert q[current[0]] > q[current[1]] > q[current[2]]  # falls three quarters in a row
    yoy = [q[k] / q[k.replace(year=2025)] for k in current]
    assert all(r < 0.9 for r in yoy)  # below the same quarter last year, every time
    assert yoy[2] < 0.6  # and well below by the third quarter
    lost = data.one(
        "SELECT count(*) FROM quotes WHERE customer_id = ? AND outcome = 'Lost' "
        "AND date >= DATE '2026-01-01'",
        [cid],
    )
    assert lost == 0


def test_s4_white_space_customer(data: Dataset):
    cid = data.story("S4")["keys"]["customer_id"]
    assert data.one("SELECT installed_base FROM customers WHERE customer_id = ?", [cid]) == "None"
    assert data.one("SELECT count(*) FROM quotes WHERE customer_id = ?", [cid]) == 0
    invest = data.one(
        "SELECT count(*) FROM signals WHERE customer_id = ? "
        "AND type IN ('Expansion', 'Funding', 'New plant')",
        [cid],
    )
    assert invest >= 2
    last12 = data.one(
        "SELECT sum(value) FROM orders WHERE customer_id = ? AND date > DATE '2025-11-20'", [cid]
    )
    prior12 = data.one(
        "SELECT sum(value) FROM orders WHERE customer_id = ? "
        "AND date > DATE '2024-11-20' AND date <= DATE '2025-11-20'",
        [cid],
    )
    assert last12 > 1.5 * prior12


def test_s5_on_plan_only_because_of_one_big_order(data: Dataset):
    s5 = data.story("S5")
    months = s5["invoice_months"]
    window = f"month BETWEEN DATE '{months[0]}' AND DATE '{months[-1]}'"
    sales = data.one(f"SELECT sum(sales) FROM v_sales_vs_plan WHERE country = 'ES' AND {window}")
    plan = data.one(f"SELECT sum(plan) FROM v_sales_vs_plan WHERE country = 'ES' AND {window}")
    big = s5["big_order_value"]
    invoiced_big = big * 4 / 4  # invoiced evenly over the four visible months
    assert abs(sales / plan - 1) < 0.05  # on plan in total
    assert (sales - invoiced_big) / plan - 1 < -0.08  # well below plan without it
    largest = data.one(
        "SELECT order_id FROM orders WHERE country = 'ES' AND date >= ? "
        "ORDER BY value DESC LIMIT 1",
        [months[0]],
    )
    assert largest == s5["big_order_id"]
    ms_now = data.one(
        "SELECT sum(value) FROM orders WHERE country = 'ES' AND order_type = 'Maintenance & spares'"
        " AND date BETWEEN DATE '2026-04-01' AND DATE '2026-10-31'"
    )
    ms_before = data.one(
        "SELECT sum(value) FROM orders WHERE country = 'ES' AND order_type = 'Maintenance & spares'"
        " AND date BETWEEN DATE '2025-04-01' AND DATE '2025-10-31'"
    )
    assert ms_now < 0.8 * ms_before  # repeat business falling


def test_s6_follow_up_drift_and_win_rate(data: Dataset):
    def stats(start: str, end: str) -> tuple[float, float]:
        row = data.con.execute(f"""
            SELECT median(days_to_follow_up),
                   avg(CASE outcome WHEN 'Won' THEN 1.0 WHEN 'Lost' THEN 0.0 END)
            FROM quotes WHERE country = 'PL' AND date BETWEEN DATE '{start}' AND DATE '{end}'
        """).fetchone()
        assert row is not None
        return row

    fu_before, win_before = stats("2026-01-01", "2026-03-31")
    fu_after, win_after = stats("2026-08-01", "2026-10-31")
    assert fu_before <= 5 and fu_after >= 8
    assert win_after < 0.85 * win_before


def test_same_seed_gives_identical_files(tmp_path: Path):
    stories = load_stories(CONFIG / "stories.yaml")
    ds = load_dataset_spec(CONFIG / "dataset.yaml").model_copy(
        update={"customers": 80, "months": 24}
    )

    def digest(out: Path, seed: int) -> dict[str, str]:
        generate(ds.model_copy(update={"seed": seed}), stories, out)
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.iterdir())}

    first = digest(tmp_path / "a", 42)
    assert first == digest(tmp_path / "b", 42)
    other = digest(tmp_path / "c", 7)
    assert other["orders.csv"] != first["orders.csv"]


def test_stories_can_move_to_other_countries(tmp_path: Path):
    """Detectors must not be hard-coded to Ireland or Poland; the generator must allow moving."""
    raw = yaml.safe_load((CONFIG / "stories.yaml").read_text(encoding="utf-8"))
    for story in raw["stories"]:
        if story["id"] == "S1":
            story["country"] = "DE"
        if story["id"] == "S6":
            story["country"] = "SE"
    stories = StoriesSpec.model_validate(raw)
    d = _build(tmp_path, stories, seed=7)
    try:
        assert d.story("S1")["keys"]["country"] == "DE"
        seg = "country = 'DE' AND industry = 'Life sciences' AND order_type = 'Greenfield project'"
        now = d.one(
            f"SELECT sum(value) FROM orders WHERE {seg} AND month(date) BETWEEN 5 AND 10 "
            "AND year(date) = 2026"
        )
        before = d.one(
            f"SELECT sum(value) FROM orders WHERE {seg} AND month(date) BETWEEN 5 AND 10"
            " AND year(date) = 2025"
        )
        assert now < 0.6 * before
        fu = d.one(
            "SELECT median(days_to_follow_up) FROM quotes WHERE country = 'SE' "
            "AND date >= DATE '2026-08-01'"
        )
        assert fu >= 8
    finally:
        d.con.close()


def test_answer_key_matches_story_config(data: Dataset):
    key = json.loads((data.csv_dir / ANSWER_KEY_FILE).read_text(encoding="utf-8"))
    assert [s["id"] for s in key["stories"]] == ["S1", "S2", "S3", "S4", "S5", "S6"]
    assert {s["detector"] for s in key["stories"]} == {
        "run_rate",
        "price_volume_mix",
        "silent_decline",
        "white_space",
        "hidden_shortfall",
        "process_drift",
    }
