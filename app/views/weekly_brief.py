import json

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from radar.brief import render_email, teams_card
from radar.config import get_settings

from ui.data import brief

st.title("Weekly brief")
b = brief()
if b is None:
    st.warning("This database has no brief yet. Run `radar refresh`.", icon=":material/info:")
    st.stop()

app_url = get_settings().app_url
html = render_email(b, app_url)
card = teams_card(b, app_url)
words = "a fixed template" if b.summary_source == "template" else b.summary_source
st.caption(
    f"Built at the last refresh from the top {len(b.items)} alerts. The summary is written by "
    f"{words}; every number is filled in by code and matches the live view and the Alerts page."
)
st.markdown(f"**Subject:** {b.subject}")

email_tab, teams_tab, check_tab = st.tabs(["Email", "Teams card", "Number check"])

with email_tab:
    c1, c2 = st.columns([1, 4])
    c1.download_button(
        "Download HTML",
        html,
        file_name=f"growth-radar-brief-{b.as_of:%Y-%m-%d}.html",
        mime="text/html",
        icon=":material/download:",
    )
    c2.caption("Self-contained HTML with inline styles: paste it into an email or open it.")
    components.html(html, height=1450, scrolling=True)

with teams_tab:
    st.download_button(
        "Download Teams card JSON",
        json.dumps(card, indent=2),
        file_name=f"growth-radar-brief-{b.as_of:%Y-%m-%d}.json",
        mime="application/json",
        icon=":material/download:",
    )
    st.caption(
        "A Teams message with an Adaptive Card (version 1.5), ready for a Teams workflow. "
        "The demo does not post anywhere: no real integrations."
    )
    st.json(card, expanded=False)

with check_tab:
    st.caption(
        f"Every figure in the brief and where to find the same number on screen. KPIs: live "
        f"view, no filters, period **{b.period_label}** ({b.period_range})."
    )
    live = f"/?period={b.period_key}"
    rows = [
        {"figure": k.label, "in the brief": k.value, "change": k.delta or "", "on screen": live}
        for k in b.kpis
    ]
    rows += [
        {
            "figure": f"Alert {i.rank}: {i.segment_label}",
            "in the brief": i.at_stake,
            "change": "",
            "on screen": f"/alerts?alert={i.alert_id}",
        }
        for i in b.items
    ]
    st.dataframe(
        pd.DataFrame(rows),
        hide_index=True,
        width="stretch",
        column_config={"on screen": st.column_config.LinkColumn("On screen", display_text="Open")},
    )
    with st.expander("Show SQL", icon=":material/code:"):
        st.caption("The queries behind the brief, values written in, ready to paste.")
        for sql in b.sql:
            st.code(sql, language="sql")
