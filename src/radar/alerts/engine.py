"""Run the detectors, fold overlapping alerts together, rank by money at stake, store."""

from __future__ import annotations

import json

import duckdb
import pandas as pd

from radar.alerts.detectors import DETECTORS, MS, RUN_RATE_MIN_DROP, windows
from radar.alerts.model import Alert
from radar.metrics.queries import add_months


def _explained_by_customers(
    con: duckdb.DuckDBPyConnection, alert: Alert, customers: list[str], info: pd.DataFrame
) -> bool:
    """True if the segment would no longer count as a drop without these customers."""
    seg = alert.segment
    inside = [
        c
        for c in customers
        if c in info.index
        and all(seg.get(k) in (None, info.loc[c, k]) for k in ("country", "industry"))
    ]
    if not inside or seg.get("order_type") != MS or not alert.basis:
        return False
    ls, le = add_months(alert.period_start, -12), add_months(alert.period_end, -12)
    row = con.execute(
        f"""SELECT coalesce(sum(value) FILTER (WHERE month BETWEEN ? AND ?), 0),
                  coalesce(sum(value) FILTER (WHERE month BETWEEN ? AND ?), 0)
           FROM v_orders
           WHERE order_type = ? AND customer_id IN ({", ".join("?" * len(inside))})""",
        [alert.period_start, alert.period_end, ls, le, MS, *inside],
    ).fetchone()
    now_c, ly_c = row if row else (0.0, 0.0)
    now, ly = alert.basis["now"] - now_c, alert.basis["last_year"] - ly_c
    return ly <= 0 or now / ly - 1 > -RUN_RATE_MIN_DROP


def consolidate(
    con: duckdb.DuckDBPyConnection, alerts: list[Alert], customers: pd.DataFrame
) -> list[Alert]:
    """Drop alerts that are a facet of a better explanation:
    - an "orders falling" alert on spares in a country that has a hidden shortfall
      (the shortfall alert already names the falling repeat business);
    - an "orders falling" alert mostly explained by one customer's silent decline;
    - a country-wide drop in project orders where the quote win rate collapsed
      (the process-drift alert is the cause)."""
    shortfall_countries = {a.segment["country"] for a in alerts if a.detector == "hidden_shortfall"}
    drift_countries = {a.segment["country"] for a in alerts if a.detector == "process_drift"}
    declining = [a.segment["customer_id"] for a in alerts if a.detector == "silent_decline"]
    kept = []
    for a in alerts:
        if a.detector == "run_rate":
            if a.segment.get("order_type") == MS and a.segment["country"] in shortfall_countries:
                continue
            country_wide = "industry" not in a.segment
            if (
                country_wide
                and a.segment.get("order_type") != MS
                and a.segment["country"] in (drift_countries)
            ):
                continue  # projects falling everywhere in a country losing more quotes
            if _explained_by_customers(con, a, declining, customers):
                continue
        kept.append(a)
    return kept


def detect(con: duckdb.DuckDBPyConnection) -> list[Alert]:
    w = windows(con)
    alerts = [a for detector in DETECTORS for a in detector(con, w)]
    customers = con.execute("SELECT customer_id, country, industry FROM customers").df()
    alerts = consolidate(con, alerts, customers.set_index("customer_id"))
    alerts.sort(key=lambda a: a.score, reverse=True)
    for n, a in enumerate(alerts, start=1):
        a.rank = n
        a.alert_id = f"A-{n:03d}"
    return alerts


ALERT_COLUMNS = (
    "alert_id",
    "rank",
    "key",
    "detector",
    "segment",
    "segment_label",
    "eur_at_stake",
    "confidence",
    "score",
    "period_start",
    "period_end",
    "facts",
    "evidence_sql",
    "rows_table",
    "rows_filters",
    "signal_ids",
    "headline",
    "cause",
    "action",
    "explanation",
    "wording_source",
)


def store(con: duckdb.DuckDBPyConnection, alerts: list[Alert]) -> None:
    """Write alerts into the (new, not yet current) database."""
    con.execute("""
        CREATE OR REPLACE TABLE alerts (
            alert_id VARCHAR PRIMARY KEY, rank INTEGER, key VARCHAR, detector VARCHAR,
            segment JSON, segment_label VARCHAR, eur_at_stake DOUBLE, confidence DOUBLE,
            score DOUBLE, period_start DATE, period_end DATE, facts JSON, evidence_sql JSON,
            rows_table VARCHAR, rows_filters JSON, signal_ids JSON, headline VARCHAR,
            cause VARCHAR, action VARCHAR, explanation JSON, wording_source VARCHAR
        )""")
    rows = [tuple(a.to_row()[c] for c in ALERT_COLUMNS) for a in alerts]
    if rows:
        placeholders = ", ".join("?" * len(ALERT_COLUMNS))
        con.executemany(f"INSERT INTO alerts VALUES ({placeholders})", rows)


def load_alerts(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Alerts as stored, JSON columns decoded."""
    df = con.execute("SELECT * FROM alerts ORDER BY rank").df()
    for col in ("segment", "facts", "evidence_sql", "rows_filters", "signal_ids", "explanation"):
        df[col] = df[col].map(json.loads)
    return df
