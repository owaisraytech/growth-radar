from datetime import date

import streamlit as st

from radar import formatting as fmt
from radar.metrics.queries import ROW_SOURCES, add_months, rows_query, rows_summary_query

from ui.data import customer_names, dates, run
from ui.filters import filter_bar, url_changed, write_url
from ui.layout import show_sql

MAX_SHOWN = 5_000
TABLE_LABELS = {
    "orders": "Orders",
    "sales": "Invoiced sales",
    "quotes": "Quotes",
    "plan": "Plan",
    "signals": "Signals",
}

st.title("Rows")
st.caption("The raw rows behind any number. Open from a 'View rows' link or filter here.")

d = dates()
names = customer_names()
fresh = url_changed(widget_keys=("rows_table", "rows_start", "rows_end"))


def _month(param: str) -> date | None:
    raw = st.query_params.get(param)
    try:
        return date.fromisoformat(raw).replace(day=1) if raw else None
    except ValueError:
        return None


url_table = st.query_params.get("table")
table = (
    st.segmented_control(
        "Table",
        list(TABLE_LABELS),
        default=url_table if url_table in TABLE_LABELS else "orders",
        format_func=lambda t: TABLE_LABELS[t],
        key="rows_table",
    )
    or "orders"
)

src = ROW_SOURCES[table]
f = filter_bar(names, columns=src.filter_columns, reset=fresh)

first = add_months(d.last_closed_month, -35)
current = d.as_of.replace(day=1)
months = [add_months(first, i) for i in range(36 + (current > d.last_closed_month))]
start_default = _month("start") or add_months(d.last_closed_month, -2)
end_default = _month("end") or d.last_closed_month
a, b = st.columns(2)
start = a.selectbox(
    "From month",
    months,
    index=months.index(start_default) if start_default in months else 0,
    format_func=lambda m: f"{m:%b %Y}",
    key="rows_start",
)
end = b.selectbox(
    "To month",
    months,
    index=months.index(end_default) if end_default in months else len(months) - 1,
    format_func=lambda m: f"{m:%b %Y}",
    key="rows_end",
)
if end < start:
    st.warning("'To month' is before 'From month'; showing nothing.")

summary_q = rows_summary_query(table, f, start, end)
rows_q = rows_query(table, f, start, end, limit=MAX_SHOWN)
summary = run(summary_q).iloc[0]
n = int(summary["rows"])

m1, m2 = st.columns(2)
m1.metric("Rows", f"{n:,}")
if src.value_column and n:
    m2.metric(f"Total {src.value_column.replace('_', ' ')}", fmt.eur(float(summary["total"])))

rows = run(rows_q)
if n > MAX_SHOWN:
    st.caption(f"Showing the first {MAX_SHOWN:,} rows. The download has all {n:,}.")
MONEY = (
    "value",
    "invoiced_value",
    "plan_value",
    "est_value",
    "list_price",
    "net_price",
    "unit_cost",
    "margin",
)
column_config = {
    "date": st.column_config.DateColumn("date", format="YYYY-MM-DD"),
    "month": st.column_config.DateColumn("month", format="MMM YYYY"),
    "week": st.column_config.DateColumn("week", format="YYYY-MM-DD"),
} | {c: st.column_config.NumberColumn(c, format="euro") for c in MONEY}
st.dataframe(rows, hide_index=True, width="stretch", column_config=column_config)
if n:
    full = run(rows_query(table, f, start, end, limit=200_000))
    st.download_button(
        "Download CSV",
        full.to_csv(index=False).encode("utf-8"),
        file_name=f"{table}_{start:%Y%m}_{end:%Y%m}.csv",
        mime="text/csv",
        icon=":material/download:",
    )
show_sql(summary_q, rows_q)

write_url(f, table=table, start=start.isoformat(), end=end.isoformat())
