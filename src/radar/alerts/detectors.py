"""Six detectors, plain statistics in SQL. None of them knows the seeded stories.

Every window is relative to the data's own dates (last closed month, as-of date).
Each alert carries the SQL that produced its numbers, with values written in.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

import duckdb
import pandas as pd

from radar import formatting as fmt
from radar.alerts.model import Alert, FactRow
from radar.generate.names import COUNTRY_NAMES
from radar.metrics.queries import Query, add_months, read_dates

MS = "Maintenance & spares"
INVESTMENT = ("New plant", "Expansion", "Funding")

# Thresholds. One place to tune; tests run them across several seeds.
RUN_RATE_MIN_BASE = 1_000_000  # orders in the same months last year
RUN_RATE_MIN_DROP = 0.35
RUN_RATE_MAX_HALF = 0.75  # each 3-month half must be at least 25% below last year
RUN_RATE_MAX_P = 0.05  # the order COUNT must be this unlikely under the normal rate ...
RUN_RATE_MAX_COUNT_RATIO = 0.5  # ... and at least halved (counts vary more than Poisson)
RUN_RATE_CHILD_SHARE = 0.7  # a sub-segment explaining this much of a drop replaces it
RUN_RATE_MAX_VS_PRIOR = 0.75  # and orders must be this far below the previous six months
PVM_MIN_PRICE = 0.05  # price up at least this much ...
PVM_MIN_PRICE_VS_LINE = 0.04  # ... and this much more than the line's median country
PVM_MAX_UNITS = -0.12
SILENT_MIN_BASE = 150_000  # spares in the same three quarters last year
SILENT_MAX_YOY = -0.25
SILENT_VS_PEERS = -0.20
WHITE_SPACE_MIN_SIGNALS = 2
AUTOMATION_SHARE = 0.10  # share of a capital investment spent on automation
SHORTFALL_TOTAL_RANGE = (-0.05, 0.10)
SHORTFALL_MIN_ORDER_SHARE = 0.05
SHORTFALL_MAX_EXCL = -0.05
SHORTFALL_MAX_REPEAT_YOY = -0.20
DRIFT_MIN_RATIO, DRIFT_MIN_DAYS, DRIFT_MIN_WIN_DROP = 1.5, 2.0, 0.05


@dataclass(frozen=True)
class Windows:
    as_of: date
    last_closed: date

    def months(self, n: int) -> tuple[date, date]:
        return add_months(self.last_closed, -(n - 1)), self.last_closed

    @staticmethod
    def ly(start: date, end: date) -> tuple[date, date]:
        return add_months(start, -12), add_months(end, -12)


def _df(con: duckdb.DuckDBPyConnection, q: Query) -> pd.DataFrame:
    return q.run(con)


def _label(**parts: str) -> str:
    out = []
    for k, v in parts.items():
        out.append(COUNTRY_NAMES.get(v, v).removeprefix("the ") if k == "country" else v)
    return ", ".join(out)


def _period(start: date, end: date) -> str:
    return f"{start:%b %Y} to {end:%b %Y}"


# ---------------------------------------------------------------- 1. run rate
def _run_rate_query(keys: list[str], w: Windows) -> Query:
    cs, ce = w.months(6)
    ls, _ = Windows.ly(cs, ce)
    on_c = " AND ".join(f"c.{k} = g.{k}" for k in keys)
    on_l = " AND ".join(f"l.{k} = g.{k}" for k in keys)
    cols = ", ".join(keys)
    sql = f"""
WITH m AS (
    SELECT {cols}, month, sum(value) AS v, count(*) AS n FROM v_orders
    WHERE month BETWEEN ? AND ? GROUP BY ALL
),
k AS (SELECT DISTINCT {cols} FROM m),
mo AS (SELECT CAST(range AS DATE) AS month
       FROM range(CAST(? AS DATE), CAST(? AS DATE) + INTERVAL 1 MONTH, INTERVAL 1 MONTH)),
g AS (SELECT * FROM k CROSS JOIN mo),
prior AS (
    SELECT {cols}, sum(v) AS orders_prior_6m, sum(n) AS count_prior_6m
    FROM m WHERE month BETWEEN ? AND ? GROUP BY ALL
),
agg AS (
    SELECT {", ".join(f"g.{k}" for k in keys)},
           sum(coalesce(c.v, 0)) AS orders_now,
           sum(coalesce(l.v, 0)) AS orders_last_year,
           sum(coalesce(c.n, 0)) AS count_now,
           sum(coalesce(l.n, 0)) AS count_last_year,
           sum(coalesce(c.v, 0)) FILTER (WHERE g.month < ?) AS now_first_half,
           sum(coalesce(l.v, 0)) FILTER (WHERE g.month < ?) AS last_year_first_half,
           sum(coalesce(c.v, 0)) FILTER (WHERE g.month >= ?) AS now_second_half,
           sum(coalesce(l.v, 0)) FILTER (WHERE g.month >= ?) AS last_year_second_half
    FROM g
    LEFT JOIN m c ON c.month = g.month AND {on_c}
    LEFT JOIN m l ON l.month = CAST(g.month - INTERVAL 12 MONTH AS DATE) AND {on_l}
    GROUP BY ALL
)
SELECT agg.*, coalesce(prior.orders_prior_6m, 0) AS orders_prior_6m,
       coalesce(prior.count_prior_6m, 0) AS count_prior_6m
FROM agg LEFT JOIN prior USING ({cols})
WHERE orders_last_year >= ?
  AND orders_now <= orders_last_year * (1 - ?)
  AND orders_now <= coalesce(prior.orders_prior_6m, 0) * ?
  AND now_first_half <= last_year_first_half * ?
  AND now_second_half <= last_year_second_half * ?
ORDER BY orders_last_year - orders_now DESC
"""
    ps, pe = add_months(cs, -6), add_months(cs, -1)
    half = add_months(cs, 3)
    params = (
        ls,
        ce,
        cs,
        ce,
        ps,
        pe,
        half,
        half,
        half,
        half,
        RUN_RATE_MIN_BASE,
        RUN_RATE_MIN_DROP,
        RUN_RATE_MAX_VS_PRIOR,
        RUN_RATE_MAX_HALF,
        RUN_RATE_MAX_HALF,
    )
    return Query(sql, params)


def poisson_cdf(k: int, mu: float) -> float:
    """P(X <= k) for X ~ Poisson(mu), in log space so large counts are safe."""
    if mu <= 0:
        return 1.0
    log_terms = [i * math.log(mu) - mu - math.lgamma(i + 1) for i in range(int(k) + 1)]
    top = max(log_terms)
    return min(1.0, math.exp(top) * sum(math.exp(t - top) for t in log_terms))


def _unusual_count(df: pd.DataFrame) -> pd.DataFrame:
    """Keep segments whose order count fell further than normal variation allows."""
    if df.empty:
        return df
    normal = (df.count_last_year + df.count_prior_6m) / 2
    p = [poisson_cdf(int(k), float(mu)) for k, mu in zip(df.count_now, normal, strict=True)]
    df = df.assign(p_value=p, count_ratio=df.count_now / normal.where(normal > 0))
    keep = (df.p_value < RUN_RATE_MAX_P) & (df.count_ratio <= RUN_RATE_MAX_COUNT_RATIO)
    return pd.DataFrame(df[keep])


def _segment_signals(
    con: duckdb.DuckDBPyConnection, seg: dict[str, str], since: date
) -> pd.DataFrame:
    where = " AND ".join(f"c.{k} = ?" for k in seg if k in ("country", "industry"))
    where = where or "TRUE"
    params = [v for k, v in seg.items() if k in ("country", "industry")]
    q = Query(
        f"""
SELECT g.signal_id, g.date, g.customer_id, c.name AS customer_name, g.type, g.headline
FROM signals g JOIN customers c USING (customer_id)
WHERE {where} AND g.type = 'New plant' AND g.date >= ?
ORDER BY g.date""",
        (*params, since),
    )
    return _df(con, q)


def run_rate(con: duckdb.DuckDBPyConnection, w: Windows) -> list[Alert]:
    cs, ce = w.months(6)
    parents_q = _run_rate_query(["country", "order_type"], w)
    children_q = _run_rate_query(["country", "industry", "order_type"], w)
    parents = _unusual_count(_df(con, parents_q))
    children = _unusual_count(_df(con, children_q))

    chosen: list[tuple[dict[str, str], pd.Series, Query]] = []
    used_children: set[tuple[str, str, str]] = set()
    for _, p in parents.iterrows():
        gap = p.orders_last_year - p.orders_now
        kids = children[(children.country == p.country) & (children.order_type == p.order_type)]
        top = kids.assign(gap=kids.orders_last_year - kids.orders_now).sort_values("gap").tail(1)
        if not top.empty and top.gap.iloc[0] >= RUN_RATE_CHILD_SHARE * gap:
            c = top.iloc[0]
            seg = {"country": c.country, "industry": c.industry, "order_type": c.order_type}
            chosen.append((seg, c, children_q))
        else:
            chosen.append(({"country": p.country, "order_type": p.order_type}, p, parents_q))
        used_children |= {(k.country, k.industry, k.order_type) for _, k in kids.iterrows()}
    for _, c in children.iterrows():
        if (c.country, c.industry, c.order_type) not in used_children:
            seg = {"country": c.country, "industry": c.industry, "order_type": c.order_type}
            chosen.append((seg, c, children_q))

    alerts = []
    for seg, r, q in chosen:
        gap = float(r.orders_last_year - r.orders_now)
        change = float(r.orders_now / r.orders_last_year - 1)
        sig = _segment_signals(con, seg, add_months(cs, -3))
        facts = [
            FactRow("Segment", _label(**seg)),
            FactRow("Period", _period(cs, ce)),
            FactRow("Orders in the period", fmt.eur(r.orders_now), float(r.orders_now)),
            FactRow(
                "Orders in the same months last year",
                fmt.eur(r.orders_last_year),
                float(r.orders_last_year),
            ),
            FactRow("Change vs last year", fmt.pct(change), change),
            FactRow(
                "First three months vs last year",
                fmt.pct(r.now_first_half / r.last_year_first_half - 1),
            ),
            FactRow(
                "Last three months vs last year",
                fmt.pct(r.now_second_half / r.last_year_second_half - 1),
            ),
            FactRow(
                "Number of orders, now vs last year",
                f"{int(r.count_now)} vs {int(r.count_last_year)}",
            ),
            FactRow(
                "Orders in the six months before",
                fmt.eur(r.orders_prior_6m),
                float(r.orders_prior_6m),
            ),
            FactRow("Orders at risk per year", fmt.eur(gap * 2), gap * 2),
        ]
        if not sig.empty:
            names = sorted(set(sig.customer_name))
            facts.append(
                FactRow(
                    "Customers in the segment announcing new plants",
                    f"{len(names)} customers ({', '.join(names)})",
                    len(names),
                )
            )
            facts.append(FactRow("Where", "; ".join(sig.headline)))
        alerts.append(
            Alert(
                detector="run_rate",
                segment=seg,
                segment_label=_label(**seg),
                eur_at_stake=gap * 2,
                confidence=min(1.0, 0.5 + 0.5 * -change / 0.8),
                basis={"now": float(r.orders_now), "last_year": float(r.orders_last_year)},
                period_start=cs,
                period_end=ce,
                facts=facts,
                evidence_sql=[q.display()],
                rows_table="orders",
                rows_filters={k: [v] for k, v in seg.items()},
                signal_ids=list(sig.signal_id),
            )
        )
    return alerts


# ---------------------------------------------------------------- 2. price / volume
def price_volume_mix(con: duckdb.DuckDBPyConnection, w: Windows) -> list[Alert]:
    cs, ce = w.months(6)
    ls, le = Windows.ly(cs, ce)
    q = Query(
        """
WITH b AS (
    SELECT product_line, country,
           CASE WHEN month BETWEEN ? AND ? THEN 'now' ELSE 'last_year' END AS p,
           units, value, units * unit_cost AS cost
    FROM v_orders
    WHERE order_type = 'Maintenance & spares'
      AND (month BETWEEN ? AND ? OR month BETWEEN ? AND ?)
)
SELECT product_line, country,
       sum(units) FILTER (WHERE p = 'now')        AS units_now,
       sum(units) FILTER (WHERE p = 'last_year')  AS units_last_year,
       -- price like for like: revenue per euro of standard cost (ignores mix and inflation)
       sum(value) FILTER (WHERE p = 'now')
         / sum(cost) FILTER (WHERE p = 'now')        AS price_index_now,
       sum(value) FILTER (WHERE p = 'last_year')
         / sum(cost) FILTER (WHERE p = 'last_year')  AS price_index_last_year,
       sum(value) FILTER (WHERE p = 'now') / sum(units) FILTER (WHERE p = 'now') AS price_now,
       1 - sum(cost) FILTER (WHERE p = 'now') / sum(value) FILTER (WHERE p = 'now') AS margin_now,
       1 - sum(cost) FILTER (WHERE p = 'last_year')
         / sum(value) FILTER (WHERE p = 'last_year')                             AS margin_last_year
FROM b GROUP BY ALL
""",
        (cs, ce, cs, ce, ls, le),
    )
    df = _df(con, q).dropna()
    df["price_chg"] = df.price_index_now / df.price_index_last_year - 1
    df["units_chg"] = df.units_now / df.units_last_year - 1
    df["line_median"] = df.groupby("product_line").price_chg.transform("median")
    hit = df[
        (df.price_chg >= PVM_MIN_PRICE)
        & (df.price_chg - df.line_median >= PVM_MIN_PRICE_VS_LINE)
        & (df.units_chg <= PVM_MAX_UNITS)
    ]
    alerts = []
    for line, g in hit.groupby("product_line"):
        countries = sorted(g.country)
        lost_units = float((g.units_last_year - g.units_now).sum())
        at_stake = lost_units * float((g.price_now * g.units_now).sum() / g.units_now.sum()) * 2
        price = float((g.price_chg * g.units_now).sum() / g.units_now.sum())
        units = float(g.units_now.sum() / g.units_last_year.sum() - 1)
        m_now = float((g.margin_now * g.units_now).sum() / g.units_now.sum())
        m_ly = float((g.margin_last_year * g.units_last_year).sum() / g.units_last_year.sum())
        others = df[(df.product_line == line) & ~df.country.isin(countries)]
        qq = Query(
            f"""
SELECT CASE WHEN month BETWEEN ? AND ? THEN 'now' ELSE 'last_year' END AS period,
       avg(CASE outcome WHEN 'Won' THEN 1.0 WHEN 'Lost' THEN 0.0 END)            AS win_rate,
       avg(CASE WHEN outcome = 'Lost' THEN (loss_reason = 'Price')::INT END)
         AS price_share_of_losses
FROM v_quotes
WHERE product_line = ? AND country IN ({", ".join("?" * len(countries))})
  AND (month BETWEEN ? AND ? OR month BETWEEN ? AND ?)
GROUP BY 1 ORDER BY 1
""",
            (cs, ce, line, *countries, cs, ce, ls, le),
        )
        quotes = _df(con, qq).set_index("period")
        facts = [
            FactRow("Product line", str(line)),
            FactRow("Countries", ", ".join(_label(country=c) for c in countries), len(countries)),
            FactRow("Period", _period(cs, ce)),
            FactRow("Price vs last year, like for like", fmt.pct(price), price),
            FactRow(
                "Same line in other countries",
                fmt.pct(float(others.price_chg.median())) if not others.empty else "n/a",
            ),
            FactRow("Units vs last year", fmt.pct(units), units),
            FactRow("Margin now", fmt.pct(m_now, signed=False), m_now),
            FactRow("Margin last year", fmt.pct(m_ly, signed=False), m_ly),
            FactRow("Revenue lost with the units, per year", fmt.eur(at_stake), at_stake),
        ]
        if {"now", "last_year"} <= set(quotes.index):
            facts += [
                FactRow("Quote win rate now", fmt.pct(quotes.win_rate["now"], signed=False)),
                FactRow(
                    "Quote win rate last year", fmt.pct(quotes.win_rate["last_year"], signed=False)
                ),
                FactRow(
                    "Lost quotes citing price, now",
                    fmt.pct(quotes.price_share_of_losses["now"], signed=False),
                ),
                FactRow(
                    "Lost quotes citing price, last year",
                    fmt.pct(quotes.price_share_of_losses["last_year"], signed=False),
                ),
            ]
        alerts.append(
            Alert(
                detector="price_volume_mix",
                segment={"product_line": line, "countries": countries},
                segment_label=f"{line} in {', '.join(_label(country=c) for c in countries)}",
                eur_at_stake=at_stake,
                confidence=min(1.0, 0.6 + 0.15 * len(countries)),
                period_start=cs,
                period_end=ce,
                facts=facts,
                evidence_sql=[q.display(), qq.display()],
                rows_table="orders",
                rows_filters={
                    "product_line": [str(line)],
                    "country": countries,
                    "order_type": [MS],
                },
            )
        )
    return alerts


# ---------------------------------------------------------------- 3. silent decline
def _last_quarters(last_closed: date, n: int) -> list[date]:
    end = add_months(last_closed, -((last_closed.month) % 3))  # last month of a full quarter
    last_q = add_months(end, -2)
    return [add_months(last_q, -3 * k) for k in reversed(range(n))]


def silent_decline(con: duckdb.DuckDBPyConnection, w: Windows) -> list[Alert]:
    quarters = _last_quarters(w.last_closed, 3)
    start, end = quarters[0], add_months(quarters[-1], 2)
    ls, le = Windows.ly(start, end)
    q = Query(
        """
SELECT o.customer_id, c.name, c.country, c.industry, c.installed_base,
       CAST(date_trunc('quarter', o.month) AS DATE) AS quarter, sum(o.value) AS spares
FROM v_orders o JOIN customers c USING (customer_id)
WHERE o.order_type = 'Maintenance & spares'
  AND (o.month BETWEEN ? AND ? OR o.month BETWEEN ? AND ?)
GROUP BY ALL
""",
        (start, end, ls, le),
    )
    df = _df(con, q)
    df["quarter"] = pd.to_datetime(df["quarter"]).dt.date
    piv = df.pivot_table(
        index=["customer_id", "name", "country", "industry", "installed_base"],
        columns="quarter",
        values="spares",
        aggfunc="sum",
        fill_value=0.0,
    )
    ly_q = [add_months(qs, -12) for qs in quarters]
    if any(qs not in piv.columns for qs in quarters + ly_q):
        return []
    records = piv.reset_index().to_dict("records")
    totals: dict[str, list[float]] = {}
    for r in records:
        r["now"] = sum(float(r[qs]) for qs in quarters)
        r["ly"] = sum(float(r[lq]) for lq in ly_q)
        t = totals.setdefault(r["country"], [0.0, 0.0])
        t[0] += r["now"]
        t[1] += r["ly"]
    lost_q = Query(
        "SELECT customer_id, count(*) AS lost FROM quotes "
        "WHERE outcome = 'Lost' AND date BETWEEN ? AND ? GROUP BY ALL",
        (start, add_months(end, 1) - timedelta(days=1)),
    )
    lost = dict(con.execute(lost_q.sql, list(lost_q.params)).fetchall())
    alerts = []
    for r in records:
        cid, name, country, base = r["customer_id"], r["name"], r["country"], r["installed_base"]
        if r["ly"] < SILENT_MIN_BASE:
            continue
        c_now, c_ly = totals[country]
        peers = (c_now - r["now"]) / (c_ly - r["ly"]) - 1 if c_ly > r["ly"] else 0.0
        ratios = [
            float(r[qs]) / float(r[lq]) if r[lq] else 1.0
            for qs, lq in zip(quarters, ly_q, strict=True)
        ]
        yoy = r["now"] / r["ly"] - 1
        falling = all(x < 0.9 for x in ratios) and ratios[0] > ratios[1] > ratios[2]
        if not (falling and yoy <= SILENT_MAX_YOY and yoy - peers <= SILENT_VS_PEERS):
            continue
        if lost.get(cid, 0) > 0:
            continue  # not silent: the customer told us
        gap = (r["ly"] - r["now"]) * 4 / 3
        by_quarter = ", ".join(
            f"{qs:%b %Y} {fmt.pct(x - 1)}" for qs, x in zip(quarters, ratios, strict=True)
        )
        facts = [
            FactRow("Customer", f"{name} ({cid})"),
            FactRow("Country and industry", _label(country=country, industry=r["industry"])),
            FactRow("Installed base", str(base)),
            FactRow("Spares by quarter vs a year earlier", by_quarter),
            FactRow("Spares over the three quarters", fmt.eur(r["now"]), r["now"]),
            FactRow("Same quarters last year", fmt.eur(r["ly"]), r["ly"]),
            FactRow("Change vs last year", fmt.pct(yoy), yoy),
            FactRow("Other customers in the country", fmt.pct(peers)),
            FactRow("Lost quotes on record", "none", 0),
            FactRow("Spares at risk per year", fmt.eur(gap), gap),
        ]
        alerts.append(
            Alert(
                detector="silent_decline",
                segment={"customer_id": cid},
                segment_label=f"{name}, {_label(country=country)}",
                eur_at_stake=gap,
                confidence=0.9,
                period_start=start,
                period_end=end,
                facts=facts,
                evidence_sql=[q.display(), lost_q.display()],
                rows_table="orders",
                rows_filters={"customer_id": [cid], "order_type": [MS]},
            )
        )
    return alerts


# ---------------------------------------------------------------- 4. white space
def white_space(con: duckdb.DuckDBPyConnection, w: Windows) -> list[Alert]:
    since = w.as_of - timedelta(days=365)
    q = Query(
        f"""
WITH s AS (
    SELECT customer_id, count(*) AS signals, sum(est_value) AS signal_value,
           list(signal_id ORDER BY date) AS signal_ids, list(headline ORDER BY date) AS headlines
    FROM signals
    WHERE customer_id IS NOT NULL AND date > ? AND type IN ({", ".join("?" * len(INVESTMENT))})
    GROUP BY ALL
),
q AS (SELECT customer_id, count(*) AS quotes FROM quotes WHERE date > ? GROUP BY ALL),
o AS (
    SELECT customer_id,
           sum(value) FILTER (WHERE date > ?)                         AS spend_12m,
           sum(value) FILTER (WHERE date <= ? AND date > ? - INTERVAL 365 DAY) AS spend_prior_12m
    FROM orders GROUP BY ALL
)
SELECT c.customer_id, c.name, c.country, c.industry, c.installed_base,
       s.signals, s.signal_value, s.signal_ids, s.headlines,
       coalesce(q.quotes, 0) AS quotes_12m, coalesce(o.spend_12m, 0) AS spend_12m,
       coalesce(o.spend_prior_12m, 0) AS spend_prior_12m
FROM s JOIN customers c USING (customer_id)
LEFT JOIN q USING (customer_id) LEFT JOIN o USING (customer_id)
WHERE s.signals >= ? AND coalesce(q.quotes, 0) = 0
ORDER BY s.signal_value DESC
""",
        (since, *INVESTMENT, since, since, since, since, WHITE_SPACE_MIN_SIGNALS),
    )
    win_q = Query(
        "SELECT avg(CASE outcome WHEN 'Won' THEN 1.0 WHEN 'Lost' THEN 0.0 END) AS win_rate "
        "FROM quotes WHERE date > ?",
        (since,),
    )
    df = _df(con, q)
    win = float(_df(con, win_q).win_rate.iloc[0])
    alerts = []
    for _, r in df.iterrows():
        at_stake = float(r.signal_value or 0) * AUTOMATION_SHARE * win
        trend = r.spend_12m / r.spend_prior_12m - 1 if r.spend_prior_12m else None
        facts = [
            FactRow("Customer", f"{r['name']} ({r.customer_id})"),
            FactRow("Country and industry", _label(country=r.country, industry=r.industry)),
            FactRow("Installed base", str(r.installed_base)),
            FactRow("Investment signals in the last year", str(int(r.signals)), int(r.signals)),
            FactRow("Headlines", "; ".join(r.headlines)),
            FactRow("Announced investment", fmt.eur(float(r.signal_value or 0))),
            FactRow("Quotes sent in the last year", "none", 0),
            FactRow("Spend with us, last 12 months", fmt.eur(r.spend_12m), float(r.spend_12m)),
            FactRow(
                "Spend trend vs prior 12 months", fmt.pct(trend) if trend is not None else "new"
            ),
            FactRow("Automation share assumed", fmt.pct(AUTOMATION_SHARE, signed=False)),
            FactRow("Company quote win rate", fmt.pct(win, signed=False), win),
            FactRow("Opportunity per year", fmt.eur(at_stake), at_stake),
        ]
        alerts.append(
            Alert(
                detector="white_space",
                segment={"customer_id": r.customer_id},
                segment_label=f"{r['name']}, {_label(country=r.country)}",
                eur_at_stake=at_stake,
                confidence=0.8,
                period_start=since,
                period_end=w.as_of,
                facts=facts,
                evidence_sql=[q.display(), win_q.display()],
                rows_table="signals",
                rows_filters={"customer_id": [r.customer_id]},
                signal_ids=list(r.signal_ids),
            )
        )
    return alerts


# ---------------------------------------------------------------- 5. hidden shortfall
def hidden_shortfall(con: duckdb.DuckDBPyConnection, w: Windows) -> list[Alert]:
    cs, ce = w.months(4)
    ls, le = Windows.ly(cs, ce)
    q = Query(
        """
WITH t AS (
    SELECT country, sum(sales) AS sales, sum(plan) AS plan
    FROM v_sales_vs_plan WHERE month BETWEEN ? AND ? GROUP BY ALL
),
big AS (
    SELECT country, arg_max(order_id, value) AS order_id, max(value) AS order_value,
           arg_max(customer_id, value) AS customer_id, arg_max(product_line, value) AS product_line,
           arg_max(order_type, value) AS order_type, arg_max(customer_name, value) AS customer_name
    FROM v_orders WHERE month BETWEEN CAST(? AS DATE) - INTERVAL 3 MONTH AND ? GROUP BY ALL
),
inv AS (
    SELECT b.country, sum(s.invoiced_value) AS invoiced
    FROM big b JOIN sales s ON s.customer_id = b.customer_id
     AND s.product_line = b.product_line AND s.order_type = b.order_type
    WHERE s.month BETWEEN ? AND ? GROUP BY ALL
),
r AS (
    SELECT country,
           sum(value) FILTER (WHERE month BETWEEN ? AND ?) AS repeat_now,
           sum(value) FILTER (WHERE month BETWEEN ? AND ?) AS repeat_last_year
    FROM v_orders WHERE order_type = 'Maintenance & spares' GROUP BY ALL
)
SELECT t.country, t.sales, t.plan, t.sales / t.plan - 1 AS vs_plan,
       b.order_id, b.order_value, b.customer_name, b.product_line, b.order_type,
       inv.invoiced AS big_order_invoiced,
       (t.sales - inv.invoiced) / t.plan - 1 AS vs_plan_without_it,
       r.repeat_now, r.repeat_last_year, r.repeat_now / r.repeat_last_year - 1 AS repeat_yoy
FROM t JOIN big b USING (country) JOIN inv USING (country) JOIN r USING (country)
""",
        (cs, ce, cs, ce, cs, ce, cs, ce, ls, le),
    )
    df = _df(con, q)
    lo, hi = SHORTFALL_TOTAL_RANGE
    hit = df[
        df.vs_plan.between(lo, hi)
        & (df.big_order_invoiced >= SHORTFALL_MIN_ORDER_SHARE * df.plan)
        & (df.vs_plan_without_it <= SHORTFALL_MAX_EXCL)
        & (df.repeat_yoy <= SHORTFALL_MAX_REPEAT_YOY)
    ]
    alerts = []
    for _, r in hit.iterrows():
        gap = float(r.repeat_last_year - r.repeat_now) * 3
        facts = [
            FactRow("Country", _label(country=r.country)),
            FactRow("Period", _period(cs, ce)),
            FactRow("Sales vs plan", fmt.pct(r.vs_plan), float(r.vs_plan)),
            FactRow("Largest order", f"{r.order_id}, {r.customer_name}, {r.product_line}"),
            FactRow("Largest order value", fmt.eur(r.order_value), float(r.order_value)),
            FactRow("Invoiced from it in the period", fmt.eur(r.big_order_invoiced)),
            FactRow(
                "Sales vs plan without it",
                fmt.pct(r.vs_plan_without_it),
                float(r.vs_plan_without_it),
            ),
            FactRow(
                "Repeat business (spares) vs last year", fmt.pct(r.repeat_yoy), float(r.repeat_yoy)
            ),
            FactRow("Repeat business at risk per year", fmt.eur(gap), gap),
        ]
        alerts.append(
            Alert(
                detector="hidden_shortfall",
                segment={"country": r.country},
                segment_label=_label(country=r.country),
                eur_at_stake=gap,
                confidence=0.9,
                period_start=cs,
                period_end=ce,
                facts=facts,
                evidence_sql=[q.display()],
                rows_table="orders",
                rows_filters={"country": [r.country], "order_type": [MS]},
            )
        )
    return alerts


# ---------------------------------------------------------------- 6. process drift
def process_drift(con: duckdb.DuckDBPyConnection, w: Windows) -> list[Alert]:
    cs, ce = w.months(3)
    ls, le = Windows.ly(cs, ce)
    q = Query(
        """
SELECT country,
       CASE WHEN month BETWEEN ? AND ? THEN 'now' ELSE 'last_year' END AS period,
       median(days_to_follow_up) AS median_follow_up_days,
       avg(CASE outcome WHEN 'Won' THEN 1.0 WHEN 'Lost' THEN 0.0 END) AS win_rate,
       sum(value) FILTER (WHERE outcome IN ('Won', 'Lost')) AS decided_value,
       count(*) AS quotes
FROM v_quotes
WHERE month BETWEEN ? AND ? OR month BETWEEN ? AND ?
GROUP BY ALL
""",
        (cs, ce, cs, ce, ls, le),
    )
    stats: dict[str, dict[str, dict]] = {}
    for r in _df(con, q).to_dict("records"):
        stats.setdefault(str(r["country"]), {})[str(r["period"])] = r
    alerts = []
    for country, periods in sorted(stats.items()):
        now, ly = periods.get("now"), periods.get("last_year")
        if not now or not ly or any(pd.isna(v) for v in (*now.values(), *ly.values())):
            continue
        fu_now, fu_ly = float(now["median_follow_up_days"]), float(ly["median_follow_up_days"])
        win_now, win_ly = float(now["win_rate"]), float(ly["win_rate"])
        slower = fu_now >= DRIFT_MIN_RATIO * fu_ly and fu_now - fu_ly >= DRIFT_MIN_DAYS
        if not (slower and win_now <= win_ly - DRIFT_MIN_WIN_DROP):
            continue
        value = float(now["decided_value"])
        at_stake = (win_ly - win_now) * value * 4
        facts = [
            FactRow("Country", _label(country=country)),
            FactRow("Period", _period(cs, ce)),
            FactRow("Median days to first follow-up now", fmt.days(fu_now), fu_now),
            FactRow("Same months last year", fmt.days(fu_ly), fu_ly),
            FactRow("Quote win rate now", fmt.pct(win_now, signed=False), win_now),
            FactRow("Quote win rate last year", fmt.pct(win_ly, signed=False), win_ly),
            FactRow("Quotes in the period", fmt.count(float(now["quotes"]))),
            FactRow("Value of decided quotes in the period", fmt.eur(value), value),
            FactRow("Wins lost per year at this rate", fmt.eur(at_stake), at_stake),
        ]
        alerts.append(
            Alert(
                detector="process_drift",
                segment={"country": country},
                segment_label=_label(country=country),
                eur_at_stake=at_stake,
                confidence=0.85,
                period_start=cs,
                period_end=ce,
                facts=facts,
                evidence_sql=[q.display()],
                rows_table="quotes",
                rows_filters={"country": [country]},
            )
        )
    return alerts


DETECTORS = (
    run_rate,
    price_volume_mix,
    silent_decline,
    white_space,
    hidden_shortfall,
    process_drift,
)


def windows(con: duckdb.DuckDBPyConnection) -> Windows:
    d = read_dates(con)
    return Windows(as_of=d.as_of, last_closed=d.last_closed_month)
