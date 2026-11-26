from typing import cast

import pandas as pd
import streamlit as st
from streamlit.elements.lib.column_types import ColumnConfig

from radar import formatting as fmt
from radar.metrics.queries import (
    DIMENSIONS,
    add_months,
    breakdown_query,
    kpi_query,
    monthly_query,
    periods,
)

from ui.charts import PLOTLY_CONFIG, orders_booked, sales_vs_plan
from ui.data import customer_names, dates, run
from ui.filters import filter_bar, narrowed, rows_link, url_changed, write_url
from ui.layout import delta, show_sql

st.title("Live view")
d = dates()
st.caption(
    f"Data as of **{d.as_of:%d %b %Y}**. Sales and plan run through "
    f"**{d.last_closed_month:%b %Y}**, the last closed month. "
    "Every number below has its SQL one click away."
)

names = customer_names()
fresh = url_changed(widget_keys=("period", "dim"))
f = filter_bar(names, reset=fresh)

options = periods(d.last_closed_month)
url_period = st.query_params.get("period")
url_dim = st.query_params.get("dim")
left, right = st.columns([1, 3])
with left:
    period_key = st.selectbox(
        "Period",
        list(options),
        index=list(options).index(url_period) if url_period in options else 0,
        format_func=lambda k: options[k].label,
        key="period",
    )
p = options[period_key]
with right:
    st.markdown(" ")
    st.caption(
        f"{p.start:%b %Y} to {p.end:%b %Y}, compared with {p.ly_start:%b %Y} to {p.ly_end:%b %Y}."
    )

# ---------------------------------------------------------------- KPIs


def money_column(label: str) -> ColumnConfig:
    """Compact euros for overview tables; exact values are on the Rows page and in the SQL."""
    return st.column_config.NumberColumn(f"{label} (€)", format="compact")


kq = kpi_query(f, p)
k = run(kq).iloc[0]


def money(x: object) -> str:
    return "n/a" if pd.isna(x) else fmt.eur(float(x))  # type: ignore[arg-type]


c1, c2, c3, c4 = st.columns(4)
c1.metric("Orders booked", money(k.orders), delta(k.orders_yoy, "vs last year"))
c2.metric("Invoiced sales", money(k.sales), delta(k.sales_yoy, "vs last year"))
if f.plan_comparable:
    c3.metric("Plan", money(k.plan))
    c4.metric(
        "Variance to plan",
        "n/a" if pd.isna(k.variance) else fmt.eur(float(k.variance), signed=True),
        delta(k.variance_pct, "vs plan"),
    )
else:
    c3.metric("Plan", "n/a")
    c4.caption(
        "Plan is set by country and product line only. Clear the industry, order type and "
        "customer filters to compare with plan."
    )
show_sql(kq)

# ---------------------------------------------------------------- charts
start = add_months(d.last_closed_month, -23)
mq = monthly_query(f, start, d.as_of.replace(day=1))
monthly = run(mq)
closed = cast(
    pd.DataFrame, monthly[pd.to_datetime(monthly["month"]) <= pd.Timestamp(d.last_closed_month)]
)

st.subheader("Invoiced sales vs plan and last year")
st.plotly_chart(
    sales_vs_plan(closed, with_plan=f.plan_comparable), config=PLOTLY_CONFIG, width="stretch"
)
st.subheader("Orders booked")
st.plotly_chart(orders_booked(monthly, d.as_of), config=PLOTLY_CONFIG, width="stretch")
with st.expander("Table view", icon=":material/table:"):
    st.dataframe(
        monthly,
        hide_index=True,
        width="stretch",
        column_config={
            "month": st.column_config.DateColumn("Month", format="MMM YYYY"),
            "orders": money_column("Orders booked"),
            "sales": money_column("Invoiced sales"),
            "sales_last_year": money_column("Sales last year"),
            "plan": money_column("Plan"),
        },
    )
show_sql(mq)

# ---------------------------------------------------------------- breakdown
st.subheader("Breakdown")
dim = (
    st.segmented_control(
        "Break down by",
        list(DIMENSIONS),
        default=url_dim if url_dim in DIMENSIONS else "country",
        format_func=lambda x: DIMENSIONS[x],
        key="dim",
    )
    or "country"
)
bq = breakdown_query(f, p, dim)  # type: ignore[arg-type]
table = run(bq)
key_col = "customer_id" if dim == "customer" else dim
table["rows"] = [
    rows_link("orders", narrowed(f, dim, value), p.start, p.end) for value in table[key_col]
]
with_plan = f.plan_comparable and dim in ("country", "product_line")
if not with_plan:
    table = table.drop(columns=["plan", "variance", "variance_pct"])
st.dataframe(
    table,
    hide_index=True,
    width="stretch",
    column_config={
        "country": "Country",
        "product_line": "Product line",
        "industry": "Industry",
        "order_type": "Order type",
        "customer_id": "Customer id",
        "customer_name": "Customer",
        "orders": money_column("Orders"),
        "orders_last_year": money_column("Orders last year"),
        "sales": money_column("Sales"),
        "sales_last_year": money_column("Sales last year"),
        "sales_yoy": st.column_config.NumberColumn("Sales vs last year", format="percent"),
        "plan": money_column("Plan"),
        "variance": money_column("Variance"),
        "variance_pct": st.column_config.NumberColumn("Variance %", format="percent"),
        "rows": st.column_config.LinkColumn("Rows", display_text="View orders"),
    },
)
if dim not in ("country", "product_line") or not f.plan_comparable:
    st.caption("No plan columns here: plan exists only by country and product line.")
show_sql(bq)

write_url(f, period=period_key, dim=dim)
