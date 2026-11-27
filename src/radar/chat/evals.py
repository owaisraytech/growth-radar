"""Eval set for the chat (`config/chat_eval.yaml`) and the checks behind `radar chat-eval`.

An answered question passes when every value in the first row of its reference SQL also appears
in the chat's result (numbers within 0.5%). A refusal question passes when the chat refuses.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import duckdb
import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict

from radar.chat.ask import ChatAnswer, ask
from radar.llm.base import LLMClient


class EvalItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    expect: Literal["answer", "refuse"]
    demo: bool = False
    reference_sql: str | None = None


def load_eval(path: Path) -> list[EvalItem]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [EvalItem.model_validate(item) for item in raw]


def demo_questions(path: Path) -> list[str]:
    return [i.question for i in load_eval(path) if i.demo] if path.exists() else []


def _close(a: object, b: object) -> bool:
    try:
        x, y = float(a), float(b)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return str(a).strip().lower() == str(b).strip().lower()
    if math.isnan(x) or math.isnan(y):
        return False
    return math.isclose(x, y, rel_tol=0.005, abs_tol=0.5)


def _matches(expected: dict[str, object], table: pd.DataFrame) -> bool:
    cells = [v for row in table.to_dict("records") for v in row.values()]
    for value in expected.values():
        if isinstance(value, pd.Timestamp):
            value = value.date()
        if not any(_close(value, c.date() if isinstance(c, pd.Timestamp) else c) for c in cells):
            return False
    return True


@dataclass
class EvalResult:
    item: EvalItem
    answer: ChatAnswer
    passed: bool
    note: str


def check(item: EvalItem, answer: ChatAnswer, con: duckdb.DuckDBPyConnection) -> EvalResult:
    if item.expect == "refuse":
        ok = answer.status == "refused"
        return EvalResult(item, answer, ok, "refused" if ok else f"got {answer.status}")
    if answer.status != "answered" or answer.table is None:
        return EvalResult(item, answer, False, f"got {answer.status}")
    if not item.reference_sql:
        return EvalResult(item, answer, True, "answered (no reference)")
    ref = con.execute(item.reference_sql).df()
    if ref.empty:
        return EvalResult(item, answer, False, "reference returned no rows")
    expected = ref.iloc[0].to_dict()
    ok = _matches(expected, answer.table)
    return EvalResult(item, answer, ok, "values match" if ok else f"expected {expected}")


def run_eval(
    items: list[EvalItem], con: duckdb.DuckDBPyConnection, llm: LLMClient
) -> list[EvalResult]:
    return [check(item, ask(item.question, con, llm), con) for item in items]
