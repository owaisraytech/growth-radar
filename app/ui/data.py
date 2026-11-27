"""Read-only data access for the pages. Results are cached per database file, so a
`radar refresh` (new file) shows up on the next click and old results are never mixed in."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd
import streamlit as st

from radar.brief import Brief, load_brief
from radar.chat import schema_prompt
from radar.config import get_settings
from radar.db import connect_read_only, current_db_path
from radar.metrics.queries import Dates, Query, read_dates


@st.cache_resource(show_spinner=False, max_entries=3)
def _connection(db_path: str) -> duckdb.DuckDBPyConnection:
    return connect_read_only(Path(db_path))


@st.cache_data(show_spinner=False, max_entries=500)
def _run(db_path: str, sql: str, params: tuple[object, ...]) -> pd.DataFrame:
    cursor = _connection(db_path).cursor()  # one cursor per query: safe across sessions
    try:
        return cursor.execute(sql, list(params)).df()
    finally:
        cursor.close()


def db_path_or_stop() -> str:
    path = current_db_path(get_settings().db_dir)
    if path is None:
        st.warning(
            "No data loaded yet. Run `radar generate` and then `radar refresh`.",
            icon=":material/info:",
        )
        st.stop()
    return str(path)


def run(query: Query) -> pd.DataFrame:
    return _run(db_path_or_stop(), query.sql, query.params)


@st.cache_data(show_spinner=False)
def _dates(db_path: str) -> Dates:
    cursor = _connection(db_path).cursor()
    try:
        return read_dates(cursor)
    finally:
        cursor.close()


def dates() -> Dates:
    return _dates(db_path_or_stop())


@st.cache_data(show_spinner=False)
def _customer_names(db_path: str) -> dict[str, str]:
    cursor = _connection(db_path).cursor()
    try:
        rows = cursor.execute("SELECT customer_id, name FROM customers ORDER BY name").fetchall()
        return dict(rows)
    finally:
        cursor.close()


def customer_names() -> dict[str, str]:
    """customer_id -> name, ordered by name."""
    return _customer_names(db_path_or_stop())


@st.cache_data(show_spinner=False)
def _brief(db_path: str) -> Brief | None:
    cursor = _connection(db_path).cursor()
    try:
        return load_brief(cursor)
    finally:
        cursor.close()


def brief() -> Brief | None:
    """The weekly brief stored at the last refresh, or None for an older database."""
    return _brief(db_path_or_stop())


@st.cache_data(show_spinner=False)
def _chat_schema(db_path: str) -> str:
    cursor = _connection(db_path).cursor()
    try:
        return schema_prompt(cursor)
    finally:
        cursor.close()


def chat_schema() -> str:
    return _chat_schema(db_path_or_stop())


def new_cursor() -> duckdb.DuckDBPyConnection:
    """A cursor of its own on the current database (close it after use)."""
    return _connection(db_path_or_stop()).cursor()
