"""The filter row, kept in the URL so any view can be shared or bookmarked."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from urllib.parse import urlencode

import streamlit as st

from radar.ingest.contract import COUNTRIES, INDUSTRIES, ORDER_TYPES, PRODUCT_LINES
from radar.metrics.queries import FILTER_COLUMNS, Filters

LABELS = {
    "country": "Country",
    "product_line": "Product line",
    "industry": "Industry",
    "order_type": "Order type",
    "customer_id": "Customer",
}


def _options(customers: dict[str, str]) -> dict[str, list[str]]:
    return {
        "country": list(COUNTRIES),
        "product_line": list(PRODUCT_LINES),
        "industry": list(INDUSTRIES),
        "order_type": list(ORDER_TYPES),
        "customer_id": list(customers),
    }


def _url_signature() -> tuple[tuple[str, tuple[str, ...]], ...]:
    return tuple(sorted((k, tuple(st.query_params.get_all(k))) for k in st.query_params))


def url_changed(widget_keys: tuple[str, ...] = ()) -> bool:
    """True when the address changed by navigation (a link, a pasted URL), not by this
    page's own widgets. Page-specific widget state in `widget_keys` is then dropped so
    those widgets start again from the URL."""
    signature = _url_signature()
    changed = st.session_state.get("_url_signature") != signature
    st.session_state["_url_signature"] = signature
    if changed:
        for key in widget_keys:
            st.session_state.pop(key, None)
    return changed


def filters_from_url(customers: dict[str, str]) -> Filters:
    """Filters from the query string, keeping only values that exist."""
    options = _options(customers)
    return Filters(
        **{
            col: tuple(v for v in st.query_params.get_all(col) if v in options[col])
            for col in FILTER_COLUMNS
        }
    )


def filter_bar(
    customers: dict[str, str], columns: tuple[str, ...] = FILTER_COLUMNS, reset: bool = False
) -> Filters:
    """One row of filters above everything they scope. Starts from the URL; `reset`
    re-reads it after navigation."""
    options = _options(customers)
    start = filters_from_url(customers)
    widths = {
        "country": 1.0,
        "product_line": 1.3,
        "industry": 1.2,
        "order_type": 1.2,
        "customer_id": 1.6,
    }
    cells = st.columns([widths[c] for c in columns])
    for cell, col in zip(cells, columns, strict=True):
        key = f"f_{col}"
        if reset or key not in st.session_state:
            st.session_state[key] = list(getattr(start, col))
        with cell:
            st.multiselect(
                LABELS[col],
                options[col],
                key=key,
                placeholder="All",
                format_func=(lambda c: f"{customers.get(c, '')} ({c})")
                if col == "customer_id"
                else str,
            )
    return Filters(**{c: tuple(st.session_state.get(f"f_{c}", [])) for c in columns})


def write_url(f: Filters, **extra: str | None) -> None:
    """Mirror the current filters (and extra settings) into the address bar."""
    params: dict[str, list[str] | str] = {k: list(v) for k, v in f.active.items()}
    params |= {k: v for k, v in extra.items() if v}
    current = {k: st.query_params.get_all(k) for k in st.query_params}
    wanted = {k: v if isinstance(v, list) else [v] for k, v in params.items()}
    if current != wanted:
        st.query_params.from_dict(params)
    st.session_state["_url_signature"] = _url_signature()


def narrowed(f: Filters, dim: str, value: str) -> Filters:
    """The filters with one dimension pinned to a single value (for drill-down links)."""
    col = "customer_id" if dim == "customer" else dim
    return replace(f, **{col: (value,)})


def rows_link(table: str, f: Filters, start: date | None, end: date | None) -> str:
    pairs: list[tuple[str, str]] = [("table", table)]
    pairs += [(col, v) for col, values in f.active.items() for v in values]
    if start:
        pairs.append(("start", start.isoformat()))
    if end:
        pairs.append(("end", end.isoformat()))
    return "rows?" + urlencode(pairs)
