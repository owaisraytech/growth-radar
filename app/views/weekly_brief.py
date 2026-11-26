import streamlit as st

from ui.layout import coming_soon

st.title("Weekly brief")
st.caption("The top five alerts as an email: headline number, one-line cause, suggested action.")
coming_soon(
    "Sun 29 Nov",
    [
        "Email preview, with the same numbers as the live view",
        "Download as HTML",
        "Teams card (optional)",
    ],
)
