import json

import pandas as pd
import streamlit as st

from radar.ingest.contract import CONTRACT_VERSION, TABLES

from ui.layout import current_db

st.title("Data & contract")
st.caption("What is loaded now, and the exact CSV format the app accepts.")

path, meta = current_db()
if path is None:
    st.warning("No data loaded yet. Run `radar load <csv-folder>`.", icon=":material/info:")
else:
    counts = json.loads(meta.get("row_counts", "{}"))
    cols = st.columns(len(counts) or 1)
    for col, (name, n) in zip(cols, counts.items(), strict=False):
        col.metric(name, f"{n:,}")
    st.caption(
        f"Data as of {meta.get('as_of')} · loaded {meta.get('loaded_at')} from "
        f"`{meta.get('source_dir')}` · {meta.get('warnings', '0')} validation warnings"
    )

st.subheader(f"Data contract v{CONTRACT_VERSION}")
st.caption(
    "One CSV per table: UTF-8, header row, dates as YYYY-MM-DD, '.' as decimal separator. "
    "Columns marked as added are not in the original brief."
)
tabs = st.tabs([t.file_name for t in TABLES])
for tab, table in zip(tabs, TABLES, strict=True):
    with tab:
        st.markdown(f"{table.description} Primary key: `{', '.join(table.primary_key)}`.")
        frame = pd.DataFrame(
            [
                {
                    "column": c.name,
                    "type": c.type,
                    "nulls": "yes" if c.nullable else "no",
                    "allowed values": ", ".join(c.allowed) if c.allowed else "",
                    "description": c.description,
                    "added": c.added or "",
                }
                for c in table.columns
            ]
        )
        st.dataframe(frame, hide_index=True, width="stretch")
