"""Growth Radar web app. Run: uv run streamlit run app/main.py"""

import streamlit as st

from ui.layout import render_banner, render_sidebar_status

import utils.transport
import utils.session
st.set_page_config(page_title="Growth Radar", page_icon=":material/radar:", layout="wide")

nav = st.navigation(
    {
        "Monitor": [
            st.Page(
                "views/live_view.py", title="Live view", icon=":material/monitoring:", default=True
            ),
            st.Page("views/alerts.py", title="Alerts", icon=":material/notifications:"),
            st.Page("views/white_space.py", title="White space", icon=":material/grid_view:"),
        ],
        "Share": [
            st.Page("views/weekly_brief.py", title="Weekly brief", icon=":material/mail:"),
            st.Page("views/ask.py", title="Ask the data", icon=":material/chat:"),
        ],
        "Reference": [
            st.Page("views/rows.py", title="Rows", icon=":material/table_rows:"),
            st.Page("views/data.py", title="Data & contract", icon=":material/database:"),
        ],
    }
)

render_banner()
render_sidebar_status()
nav.run()
