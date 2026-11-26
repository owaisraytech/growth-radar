import streamlit as st

from ui.layout import coming_soon

st.title("Ask the data")
st.caption("Ask a question in plain words. Every answer shows the SQL it ran.")
coming_soon(
    "Sun 29 Nov",
    [
        "Question to SQL to result table",
        "The SQL shown for every answer",
        "'Not in the data' when the question cannot be answered from these tables",
    ],
)
