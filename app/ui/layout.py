"""Page chrome shown on every screen: synthetic-data banner and status sidebar."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from radar import formatting as fmt
from radar.config import get_settings
from radar.db import current_db_path, read_meta
from radar.llm.cache import CachedLLMClient
from radar.llm.factory import get_llm_client, key_warning
from radar.metrics.queries import Query

SYNTHETIC_NOTE = "All companies, people and figures are fictional, generated for this demo."

_BANNER = f"""
<style>
.gr-banner {{
  background: #FFF4CC; color: #4A3700; border: 1px solid #E3BE4F; border-radius: 6px;
  padding: 6px 12px; font-size: 0.9rem; margin: 0 0 0.75rem 0;
}}
.gr-banner strong {{ letter-spacing: 0.04em; text-transform: uppercase; }}
</style>
<div class="gr-banner" role="note"><strong>Synthetic data</strong> &middot; {SYNTHETIC_NOTE}</div>
"""


def render_banner() -> None:
    st.markdown(_BANNER, unsafe_allow_html=True)


@st.cache_data(show_spinner=False)
def _meta_for(db_path: str) -> dict[str, str]:
    return read_meta(Path(db_path))


def current_db() -> tuple[Path | None, dict[str, str]]:
    """The database the app reads now, and its load metadata.

    The pointer file is read on every rerun, so a `radar load` shows up on the
    next click without restarting the app.
    """
    path = current_db_path(get_settings().db_dir)
    if path is None:
        return None, {}
    return path, _meta_for(str(path))


@st.cache_resource(show_spinner=False)
def llm_client() -> CachedLLMClient:
    return get_llm_client()


def render_sidebar_status() -> None:
    path, meta = current_db()
    with st.sidebar:
        st.markdown("**Growth Radar**")
        if path is None:
            st.caption("No data loaded. Run `radar load <csv-folder>`.")
        else:
            st.caption(f"Data as of **{meta.get('as_of', '?')}**")
            st.caption(f"Loaded {meta.get('loaded_at', '?')}")
        st.caption(f"LLM: {llm_client().describe()}")
        if warning := key_warning(get_settings()):
            st.warning(warning, icon=":material/key:")
        st.caption(":orange[Synthetic data]")


def show_sql(*queries: Query, label: str = "Show SQL") -> None:
    """The exact queries behind what is on screen, values written in, ready to paste."""
    with st.expander(label, icon=":material/code:"):
        st.caption(
            "Run these against the current database in any DuckDB client to get the same numbers."
        )
        for q in queries:
            st.code(q.display(), language="sql")


def delta(x: float | None, suffix: str) -> str | None:
    """Metric delta text. Uses an ASCII sign: Streamlit colours deltas by a leading '-'."""
    if x is None or x != x:  # None or NaN
        return None
    return f"{fmt.delta_pct(x)} {suffix}"


def coming_soon(when: str, items: list[str]) -> None:
    """Placeholder for screens built in a later phase."""
    st.info(f"This screen is built on **{when}**. It will show:", icon=":material/construction:")
    st.markdown("\n".join(f"- {item}" for item in items))
