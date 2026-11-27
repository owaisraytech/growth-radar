"""`radar refresh`: load the CSVs, find alerts, word them, then switch the app over."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import duckdb

from radar.alerts.engine import detect, store
from radar.alerts.model import Alert
from radar.brief import build_brief, store_brief
from radar.ingest.load import LoadResult, load_csv_dir
from radar.llm.base import LLMClient
from radar.narrate.alerts import word_alerts


@dataclass
class RefreshResult:
    load: LoadResult
    alerts: list[Alert]
    seconds: float


def refresh(csv_dir: Path, db_dir: Path, llm: LLMClient) -> RefreshResult:
    started = time.perf_counter()

    def build(con: duckdb.DuckDBPyConnection) -> list[Alert]:
        alerts = detect(con)
        word_alerts(alerts, llm)
        store(con, alerts)
        store_brief(con, build_brief(con, llm))
        return alerts

    result = load_csv_dir(csv_dir, db_dir, post_load=build)
    alerts = result.post_load if isinstance(result.post_load, list) else []
    return RefreshResult(result, alerts, time.perf_counter() - started)
