import json

import pandas as pd
import streamlit as st

from radar.metrics.queries import Filters, Query, customer_position_query

from ui.charts import PLOTLY_CONFIG, white_space
from ui.data import dates, run
from ui.filters import rows_link
from ui.layout import show_sql

st.title("White space")
d = dates()
st.caption(
    "Each dot is a customer. Across: how much of our equipment they run. Up: how their "
    "spend with us moved over the last 12 months. Diamonds mark customers with investment news "
    "(new plant, expansion or funding) in the last year."
)

q = customer_position_query(d.as_of)
pos = run(q)

# Name only the customers an alert talks about (selective labels, not every dot).
try:
    flagged = run(
        Query(
            "SELECT segment, detector FROM alerts WHERE detector IN "
            "('white_space', 'silent_decline')"
        )
    )
    ids = {
        json.loads(s)["customer_id"]: det
        for s, det in zip(flagged.segment, flagged.detector, strict=True)
    }
except Exception:
    ids = {}
names = dict(zip(pos.customer_id, pos.name, strict=True))
labels = {cid: names[cid] for cid in ids if cid in names}

MIN_SPEND = 20_000  # tiny accounts swing wildly in percent; they stay in the table view
shown = pos[(pos.spend_12m + pos.spend_prior_12m) >= MIN_SPEND]
st.plotly_chart(white_space(pd.DataFrame(shown), labels), config=PLOTLY_CONFIG, width="stretch")
st.caption(
    f"Customers with under €{MIN_SPEND // 1000}k of orders over two years are left off "
    "the chart; they are in the table view below."
)
counts = pos.quadrant.value_counts()
cols = st.columns(4)
for col, quad in zip(cols, ("Break in", "Grow", "Defend", "Visit less"), strict=True):
    col.metric(quad, f"{int(counts.get(quad, 0))} customers")

st.subheader("Break in: growing, little installed base, investing")
targets = pd.DataFrame(pos[(pos.quadrant == "Break in") & (pos.investment_signals > 0)])
# Never quoted first: that is the white space. Then by announced investment.
targets = targets.sort_values(by=["quotes_12m", "signal_value"], ascending=[True, False])
if targets.empty:
    st.caption("No customer in Break in has investment news right now.")
else:
    targets = targets.assign(
        signals=[
            rows_link("signals", Filters(customer_id=(c,)), None, None) for c in targets.customer_id
        ]
    )
    st.dataframe(
        targets[
            [
                "name",
                "country",
                "industry",
                "installed_base",
                "spend_12m",
                "spend_trend",
                "investment_signals",
                "signal_value",
                "quotes_12m",
                "signals",
            ]
        ],
        hide_index=True,
        width="stretch",
        column_config={
            "name": "Customer",
            "country": "Country",
            "industry": "Industry",
            "installed_base": "Installed base",
            "spend_12m": st.column_config.NumberColumn("Spend 12 months (€)", format="compact"),
            "spend_trend": st.column_config.NumberColumn("Spend trend", format="percent"),
            "investment_signals": "Investment signals",
            "signal_value": st.column_config.NumberColumn("Announced (€)", format="compact"),
            "quotes_12m": "Quotes 12 months",
            "signals": st.column_config.LinkColumn("Signals", display_text="View signals"),
        },
    )

with st.expander("Table view: every customer", icon=":material/table:"):
    st.dataframe(pos, hide_index=True, width="stretch")
show_sql(q)
