import json
from types import SimpleNamespace

import pandas as pd
import streamlit as st

from radar import formatting as fmt
from radar.alerts.model import DETECTOR_LABELS
from radar.config import get_settings
from radar.feedback import FeedbackStore
from radar.metrics.queries import Filters, Query

from ui.data import dates, run
from ui.filters import rows_link

st.title("Alerts")
d = dates()

try:
    alerts = run(Query("SELECT * FROM alerts ORDER BY rank"))
except Exception:  # database built before alerts existed
    st.warning("No alerts in this database yet. Run `radar refresh`.", icon=":material/info:")
    st.stop()

for col in ("facts", "evidence_sql", "rows_filters", "signal_ids", "explanation"):
    alerts[col] = alerts[col].map(json.loads)

only = st.query_params.get("alert")
if only and only in set(alerts.alert_id):
    alerts = alerts[alerts.alert_id == only]
    st.page_link("views/alerts.py", label="Show all alerts", icon=":material/arrow_back:")
else:
    st.caption(
        f"{len(alerts)} alerts on data as of **{d.as_of:%d %b %Y}**, ranked by money at stake "
        "per year. Every number comes from SQL; the words around them come from the model "
        "or a fixed template."
    )

feedback = FeedbackStore(get_settings().state_db)
votes = feedback.counts()

signal_ids = sorted({s for ids in alerts.signal_ids for s in ids})
signals = (
    run(
        Query(
            f"SELECT signal_id, date, headline FROM signals WHERE signal_id IN "
            f"({', '.join('?' * len(signal_ids))})",
            tuple(signal_ids),
        )
    )
    if signal_ids
    else pd.DataFrame(columns=["signal_id", "date", "headline"])
).set_index("signal_id")

for a in (SimpleNamespace(**row.to_dict()) for _, row in alerts.iterrows()):
    with st.container(border=True):
        left, right = st.columns([5, 1.4])
        with left:
            st.markdown(f"#### {a.rank}. {a.headline}")
            st.caption(
                f"{DETECTOR_LABELS.get(a.detector, a.detector)} · {a.segment_label} · "
                f"{a.period_start:%b %Y} to {a.period_end:%b %Y}"
            )
        right.metric("At stake per year", fmt.eur(float(a.eur_at_stake)))

        st.markdown(f"**Likely cause.** {a.cause}")
        st.markdown(f"**Suggested action.** {a.action}")
        st.markdown(" ".join(a.explanation))

        if a.signal_ids:
            st.markdown("**Matching external signals**")
            for sid in a.signal_ids:
                if sid in signals.index:
                    row = signals.loc[sid]
                    st.markdown(f"- {pd.Timestamp(row.date):%d %b %Y}: {row.headline}")

        with st.expander("Facts and SQL", icon=":material/code:"):
            st.dataframe(
                pd.DataFrame([{"fact": f["label"], "value": f["display"]} for f in a.facts]),
                hide_index=True,
                width="stretch",
            )
            st.caption("Every fact above is produced by these queries:")
            for sql in a.evidence_sql:
                st.code(sql, language="sql")

        filters = Filters(**{k: tuple(v) for k, v in a.rows_filters.items()})
        b1, b2, b3, b4 = st.columns([1.3, 1, 1.2, 3])
        b1.link_button(
            "View rows",
            rows_link(
                a.rows_table, filters, a.period_start.replace(day=1), a.period_end.replace(day=1)
            ),
            icon=":material/table_rows:",
        )
        if b2.button("Useful", key=f"up_{a.key}", icon=":material/thumb_up:"):
            feedback.vote(a.key, a.alert_id, "useful")
            st.toast("Thanks, noted as useful.")
        if b3.button("Not useful", key=f"down_{a.key}", icon=":material/thumb_down:"):
            feedback.vote(a.key, a.alert_id, "not_useful")
            st.toast("Thanks, noted as not useful.")
        up, down = votes.get(a.key, (0, 0))
        words = "fixed template" if a.wording_source == "template" else a.wording_source
        b4.caption(f"Words: {words} · feedback so far: {up} useful, {down} not useful")
