"""Query builders for the live view and the Rows page.

Each builder returns a `Query`: the SQL with `?` parameters, the parameter values,
and `display()`, which inlines the values so an engineer can copy the exact query
into any DuckDB client and get the same numbers.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

import duckdb
import pandas as pd

FILTER_COLUMNS = ("country", "product_line", "industry", "order_type", "customer_id")
PLAN_COLUMNS = ("country", "product_line")

Dimension = Literal["country", "product_line", "industry", "order_type", "customer"]
DIMENSIONS: dict[str, str] = {
    "country": "Country",
    "product_line": "Product line",
    "industry": "Industry",
    "order_type": "Order type",
    "customer": "Customer",
}


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def _literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, date):
        return f"DATE '{value.isoformat()}'"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


@dataclass(frozen=True)
class Query:
    sql: str
    params: tuple[object, ...] = ()

    def run(self, con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
        return con.execute(self.sql, list(self.params)).df()

    def display(self) -> str:
        """The SQL with parameter values written in, ready to paste and run."""
        values = iter(self.params)
        return re.sub(r"\?", lambda _: _literal(next(values)), self.sql).strip()


@dataclass(frozen=True)
class Filters:
    country: tuple[str, ...] = ()
    product_line: tuple[str, ...] = ()
    industry: tuple[str, ...] = ()
    order_type: tuple[str, ...] = ()
    customer_id: tuple[str, ...] = ()

    def where(self, columns: Collection[str] = FILTER_COLUMNS) -> tuple[str, list[object]]:
        """AND-joined conditions for the filters that apply to `columns`."""
        parts: list[str] = []
        params: list[object] = []
        for col in FILTER_COLUMNS:
            values: tuple[str, ...] = getattr(self, col)
            if values and col in columns:
                parts.append(f"{col} IN ({', '.join('?' * len(values))})")
                params.extend(values)
        return (" AND ".join(parts) or "TRUE"), params

    @property
    def plan_comparable(self) -> bool:
        """Plan exists only by country and product line."""
        return not (self.industry or self.order_type or self.customer_id)

    @property
    def active(self) -> dict[str, tuple[str, ...]]:
        return {c: getattr(self, c) for c in FILTER_COLUMNS if getattr(self, c)}


@dataclass(frozen=True)
class Period:
    key: str
    label: str
    start: date  # first month, inclusive
    end: date  # last month, inclusive

    @property
    def ly_start(self) -> date:
        return add_months(self.start, -12)

    @property
    def ly_end(self) -> date:
        return add_months(self.end, -12)


def periods(last_closed: date) -> dict[str, Period]:
    """Reporting periods, all built from closed months so sales and plan are complete."""
    return {
        "last_3m": Period(
            "last_3m", "Last 3 closed months", add_months(last_closed, -2), last_closed
        ),
        "ytd": Period(
            "ytd", f"Year to date {last_closed.year}", date(last_closed.year, 1, 1), last_closed
        ),
        "last_12m": Period(
            "last_12m", "Last 12 closed months", add_months(last_closed, -11), last_closed
        ),
        "last_month": Period("last_month", "Last closed month", last_closed, last_closed),
    }


@dataclass(frozen=True)
class Dates:
    as_of: date
    last_closed_month: date
    first_month: date


def dates_query() -> Query:
    return Query("SELECT as_of, last_closed_month, first_month FROM v_dates")


def read_dates(con: duckdb.DuckDBPyConnection) -> Dates:
    row = con.execute(dates_query().sql).fetchone()
    if row is None:
        raise ValueError("v_dates returned no row")
    return Dates(*row)


def kpi_query(f: Filters, p: Period) -> Query:
    where, fp = f.where()
    plan_where, pp = f.where(PLAN_COLUMNS)
    params: list[object] = [
        p.start,
        p.end,
        *fp,
        p.ly_start,
        p.ly_end,
        *fp,
        p.start,
        p.end,
        *fp,
        p.ly_start,
        p.ly_end,
        *fp,
    ]
    plan_sql = "NULL"
    if f.plan_comparable:
        plan_sql = (
            f"(SELECT sum(plan_value) FROM plan WHERE month BETWEEN ? AND ? AND {plan_where})"
        )
        params += [p.start, p.end, *pp]
    sql = f"""
WITH k AS (
    SELECT
        (SELECT sum(value) FROM v_orders
          WHERE month BETWEEN ? AND ? AND {where})          AS orders,
        (SELECT sum(value) FROM v_orders
          WHERE month BETWEEN ? AND ? AND {where})          AS orders_last_year,
        (SELECT sum(invoiced_value) FROM v_sales
          WHERE month BETWEEN ? AND ? AND {where})          AS sales,
        (SELECT sum(invoiced_value) FROM v_sales
          WHERE month BETWEEN ? AND ? AND {where})          AS sales_last_year,
        {plan_sql}                                          AS plan
)
SELECT
    orders,
    orders_last_year,
    orders / nullif(orders_last_year, 0) - 1  AS orders_yoy,
    sales,
    sales_last_year,
    sales / nullif(sales_last_year, 0) - 1    AS sales_yoy,
    plan,
    sales - plan                              AS variance,
    (sales - plan) / nullif(plan, 0)          AS variance_pct
FROM k
"""
    return Query(sql, tuple(params))


def monthly_query(f: Filters, start: date, end: date) -> Query:
    """Orders, invoiced sales, sales a year earlier and plan by month."""
    where, fp = f.where()
    plan_where, pp = f.where(PLAN_COLUMNS)
    params: list[object] = [start, end, *fp, *fp]
    plan_cte = "p AS (SELECT NULL::DATE AS month, NULL::DOUBLE AS plan WHERE FALSE)"
    if f.plan_comparable:
        plan_cte = (
            "p AS (SELECT month, sum(plan_value) AS plan FROM plan "
            f"WHERE {plan_where} GROUP BY month)"
        )
        params += pp
    sql = f"""
WITH months AS (
    SELECT CAST(range AS DATE) AS month
    FROM range(CAST(? AS DATE), CAST(? AS DATE) + INTERVAL 1 MONTH, INTERVAL 1 MONTH)
),
o AS (SELECT month, sum(value) AS orders FROM v_orders WHERE {where} GROUP BY month),
s AS (SELECT month, sum(invoiced_value) AS sales FROM v_sales WHERE {where} GROUP BY month),
{plan_cte}
SELECT
    m.month,
    coalesce(o.orders, 0) AS orders,
    s.sales,
    s_ly.sales            AS sales_last_year,
    p.plan
FROM months m
LEFT JOIN o USING (month)
LEFT JOIN s USING (month)
LEFT JOIN s AS s_ly ON s_ly.month = CAST(m.month - INTERVAL 12 MONTH AS DATE)
LEFT JOIN p USING (month)
ORDER BY m.month
"""
    return Query(sql, tuple(params))


def breakdown_query(f: Filters, p: Period, dim: Dimension) -> Query:
    """One row per value of `dim` for the period, with last year and plan where it exists."""
    keys = "customer_id, customer_name" if dim == "customer" else dim
    where, fp = f.where()
    with_plan = f.plan_comparable and dim in PLAN_COLUMNS
    params: list[object] = [
        p.start,
        p.end,
        *fp,
        p.ly_start,
        p.ly_end,
        *fp,
        p.start,
        p.end,
        *fp,
        p.ly_start,
        p.ly_end,
        *fp,
    ]
    plan_cte, plan_join, plan_expr = "", "", "NULL::DOUBLE"
    if with_plan:
        plan_where, pp = f.where(PLAN_COLUMNS)
        plan_cte = (
            f",\npl AS (SELECT {keys}, sum(plan_value) AS plan FROM plan "
            f"WHERE month BETWEEN ? AND ? AND {plan_where} GROUP BY ALL)"
        )
        plan_join = f"LEFT JOIN pl USING ({keys})"
        plan_expr = "pl.plan"
        params += [p.start, p.end, *pp]
    sql = f"""
WITH o AS (SELECT {keys}, sum(value) AS orders FROM v_orders
           WHERE month BETWEEN ? AND ? AND {where} GROUP BY ALL),
o_ly AS (SELECT {keys}, sum(value) AS orders_last_year FROM v_orders
           WHERE month BETWEEN ? AND ? AND {where} GROUP BY ALL),
s AS (SELECT {keys}, sum(invoiced_value) AS sales FROM v_sales
           WHERE month BETWEEN ? AND ? AND {where} GROUP BY ALL),
s_ly AS (SELECT {keys}, sum(invoiced_value) AS sales_last_year FROM v_sales
           WHERE month BETWEEN ? AND ? AND {where} GROUP BY ALL){plan_cte},
k AS (
    SELECT {keys} FROM o UNION SELECT {keys} FROM o_ly
    UNION SELECT {keys} FROM s UNION SELECT {keys} FROM s_ly
)
SELECT
    {keys},
    coalesce(o.orders, 0)          AS orders,
    coalesce(o_ly.orders_last_year, 0) AS orders_last_year,
    coalesce(s.sales, 0)           AS sales,
    coalesce(s_ly.sales_last_year, 0) AS sales_last_year,
    coalesce(s.sales, 0) / nullif(s_ly.sales_last_year, 0) - 1 AS sales_yoy,
    {plan_expr} AS plan,
    coalesce(s.sales, 0) - {plan_expr} AS variance,
    (coalesce(s.sales, 0) - {plan_expr}) / nullif({plan_expr}, 0) AS variance_pct
FROM k
LEFT JOIN o USING ({keys})
LEFT JOIN o_ly USING ({keys})
LEFT JOIN s USING ({keys})
LEFT JOIN s_ly USING ({keys})
{plan_join}
ORDER BY sales DESC, orders DESC
"""
    return Query(sql, tuple(params))


# ---------------------------------------------------------------- Rows page
@dataclass(frozen=True)
class RowSource:
    view: str
    value_column: str | None
    filter_columns: tuple[str, ...]
    order_by: str
    columns: tuple[str, ...] = field(default_factory=tuple)


ROW_SOURCES: dict[str, RowSource] = {
    "orders": RowSource("v_orders", "value", FILTER_COLUMNS, "date, order_id"),
    "sales": RowSource(
        "v_sales", "invoiced_value", FILTER_COLUMNS, "month, customer_id, product_line, order_type"
    ),
    "quotes": RowSource("v_quotes", "value", FILTER_COLUMNS, "date, quote_id"),
    "plan": RowSource("plan", "plan_value", PLAN_COLUMNS, "month, country, product_line"),
    "signals": RowSource(
        "v_signals", "est_value", ("country", "industry", "customer_id"), "date, signal_id"
    ),
}


def rows_query(
    table: str, f: Filters, start: date | None, end: date | None, limit: int | None = None
) -> Query:
    src = ROW_SOURCES[table]
    where, params = f.where(src.filter_columns)
    if start is not None:
        where += " AND month >= ?"
        params.append(start)
    if end is not None:
        where += " AND month <= ?"
        params.append(end)
    sql = f"SELECT *\nFROM {src.view}\nWHERE {where}\nORDER BY {src.order_by}"
    if limit is not None:
        sql += f"\nLIMIT {int(limit)}"
    return Query(sql, tuple(params))


def rows_summary_query(table: str, f: Filters, start: date | None, end: date | None) -> Query:
    src = ROW_SOURCES[table]
    inner = rows_query(table, f, start, end)
    total = f"sum({src.value_column})" if src.value_column else "NULL"
    sql = f"SELECT count(*) AS rows, {total} AS total\nFROM (\n{inner.sql}\n)"
    return Query(sql, inner.params)


# ---------------------------------------------------------------- white space 2x2
INVESTMENT_SIGNALS = ("New plant", "Expansion", "Funding")


def customer_position_query(as_of: date) -> Query:
    """Each customer's installed base, spend trend and investment signals over the last year.

    Quadrants: high base = Large; low base = None or Small. Rising = spend up on the prior
    12 months (a customer new in the last year counts as rising).
    """
    year_ago = as_of - timedelta(days=365)
    two_years_ago = as_of - timedelta(days=730)
    types = ", ".join("?" * len(INVESTMENT_SIGNALS))
    sql = f"""
WITH o AS (
    SELECT customer_id,
           coalesce(sum(value) FILTER (WHERE date > ?), 0)                 AS spend_12m,
           coalesce(sum(value) FILTER (WHERE date <= ? AND date > ?), 0)   AS spend_prior_12m
    FROM orders GROUP BY ALL
),
s AS (
    SELECT customer_id, count(*) AS investment_signals, sum(est_value) AS signal_value
    FROM signals
    WHERE customer_id IS NOT NULL AND date > ? AND type IN ({types})
    GROUP BY ALL
),
q AS (SELECT customer_id, count(*) AS quotes_12m FROM quotes WHERE date > ? GROUP BY ALL),
p AS (
    SELECT c.customer_id, c.name, c.country, c.industry, c.installed_base,
           o.spend_12m, o.spend_prior_12m,
           CASE WHEN o.spend_prior_12m > 0 THEN o.spend_12m / o.spend_prior_12m - 1 END
             AS spend_trend,
           coalesce(s.investment_signals, 0) AS investment_signals, s.signal_value,
           coalesce(q.quotes_12m, 0) AS quotes_12m
    FROM customers c
    JOIN o USING (customer_id)
    LEFT JOIN s USING (customer_id)
    LEFT JOIN q USING (customer_id)
    WHERE o.spend_12m > 0 OR o.spend_prior_12m > 0
)
SELECT *,
       CASE WHEN installed_base = 'Large'
            THEN CASE WHEN coalesce(spend_trend, 1) >= 0 THEN 'Grow' ELSE 'Defend' END
            ELSE CASE WHEN coalesce(spend_trend, 1) >= 0 THEN 'Break in' ELSE 'Visit less' END
       END AS quadrant
FROM p
ORDER BY customer_id
"""
    params = (year_ago, year_ago, two_years_ago, year_ago, *INVESTMENT_SIGNALS, year_ago)
    return Query(sql, params)
