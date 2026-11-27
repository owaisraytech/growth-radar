import streamlit as st
from streamlit.elements.lib.column_types import ColumnConfig

from radar.chat import ChatAnswer, ask
from radar.chat.evals import demo_questions
from radar.config import get_settings

from ui.charts import PLOTLY_CONFIG, chat_chart
from ui.data import chat_schema, new_cursor
from ui.layout import llm_client

st.title("Ask the data")
st.caption(
    "Ask about orders, invoiced sales, plan, quotes, customers and signals. Every answer shows "
    "the SQL it ran. Out of scope: forecasts, lead scores, outside data and changing data."
)

if "chat" not in st.session_state:
    st.session_state.chat = []
history: list[ChatAnswer] = st.session_state.chat


def column_config(kinds: dict[str, str]) -> dict[str, ColumnConfig]:
    out: dict[str, ColumnConfig] = {}
    for col, kind in kinds.items():
        if kind == "money":
            out[col] = st.column_config.NumberColumn(f"{col} (€)", format="compact")
        elif kind in ("percent", "change"):
            out[col] = st.column_config.NumberColumn(col, format="percent")
        elif kind == "days":
            out[col] = st.column_config.NumberColumn(col, format="%.1f")
        elif kind in ("count", "number"):
            out[col] = st.column_config.NumberColumn(col, format="localized")
        elif kind == "month":
            out[col] = st.column_config.DateColumn(col, format="MMM YYYY")
        elif kind == "date":
            out[col] = st.column_config.DateColumn(col, format="D MMM YYYY")
    return out


def show(a: ChatAnswer, n: int) -> None:
    with st.chat_message("user"):
        st.text(a.question)
    with st.chat_message("assistant"):
        if a.status == "refused":
            st.info(a.text, icon=":material/block:")
        elif a.status == "failed":
            st.warning(a.text, icon=":material/error:")
        else:
            st.markdown(a.text.replace("$", "\\$"))
        if a.table is not None:
            fig = chat_chart(a.table, a.kinds)
            if fig is not None:
                st.plotly_chart(fig, config=PLOTLY_CONFIG, width="stretch", key=f"chart_{n}")
            st.dataframe(
                a.table, hide_index=True, width="stretch", column_config=column_config(a.kinds)
            )
            if a.truncated:
                st.caption(f"Showing the first {len(a.table)} rows.")
        if a.sql:
            with st.expander("SQL behind this answer", icon=":material/code:"):
                st.code(a.sql, language="sql")
        source = {"rules": "scope rules", "template": "fixed template", "none": "n/a"}
        st.caption(f"Words: {source.get(a.source, a.source)}")


suggestions = demo_questions(get_settings().config_dir / "chat_eval.yaml")
asked: str | None = None
if suggestions:
    st.caption("Try one of these:")
    for i, q in enumerate(suggestions):
        if st.button(q, key=f"suggest_{i}", icon=":material/chat_bubble:"):
            asked = q

for n, answer in enumerate(history):
    show(answer, n)

typed = st.chat_input("Ask a question about the data")
asked = typed or asked
if asked:
    with st.spinner("Writing and running the query..."):
        cursor = new_cursor()
        try:
            answer = ask(asked, cursor, llm_client(), schema=chat_schema())
        finally:
            cursor.close()
    history.append(answer)
    show(answer, len(history) - 1)

if history and st.button("Clear the conversation", icon=":material/delete:"):
    st.session_state.chat = []
    st.rerun()
