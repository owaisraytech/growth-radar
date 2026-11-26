"""Alert wording: templates always pass the number guard; model text with numbers is refused."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import BaseModel

from radar.alerts.engine import detect, load_alerts
from radar.alerts.model import Alert
from radar.db import connect_read_only
from radar.llm.base import LLMRequest, LLMResult
from radar.narrate.alerts import AlertWording, template_wording, word_alert
from radar.narrate.placeholders import find_violations

from conftest import Generated


@pytest.fixture(scope="module")
def alerts(generated: Generated) -> Iterator[list[Alert]]:
    con = connect_read_only(generated.db_path)
    try:
        yield detect(con)
    finally:
        con.close()


class ScriptedLLM:
    """Returns the given cards in order, then fails."""

    def __init__(self, *cards: AlertWording):
        self.cards = list(cards)
        self.requests: list[LLMRequest] = []

    provider = "fake"
    model = "fake-model"

    def generate[T: BaseModel](self, request: LLMRequest, schema: type[T]) -> LLMResult[T]:
        self.requests.append(request)
        if not self.cards:
            return LLMResult(None, "none", "fake", "fake-model", "no more cards")
        card = schema.model_validate(self.cards.pop(0).model_dump())
        return LLMResult(card, "live", "fake", "fake-model")


def test_every_detector_has_a_template_that_passes_the_guard(alerts: list[Alert]):
    assert {a.detector for a in alerts} >= {
        "run_rate",
        "price_volume_mix",
        "silent_decline",
        "white_space",
        "hidden_shortfall",
        "process_drift",
    }
    for a in alerts:
        wording, pack = template_wording(a)
        assert len(wording.explanation) == 3
        for text in (wording.headline, wording.cause, wording.action, *wording.explanation):
            assert find_violations(text, pack) == [], (a.detector, text)


def test_stored_alerts_have_words_and_sql(generated: Generated):
    con = connect_read_only(generated.db_path)
    try:
        df = load_alerts(con)
    finally:
        con.close()
    assert len(df) >= 6
    assert (df.wording_source == "template").all()  # tests run offline
    assert all(len(e) == 3 for e in df.explanation)
    assert all(sql for sql in df.evidence_sql)
    assert list(df["rank"]) == sorted(df["rank"])


def test_model_numbers_are_refused_then_template_used(alerts: list[Alert]):
    bad = AlertWording(
        headline="Orders fell 79%", cause="c", action="a", explanation=["one", "two", "three"]
    )
    llm = ScriptedLLM(bad, bad)
    a = alerts[0]
    word_alert(a, llm)
    assert a.wording_source == "template"
    assert len(llm.requests) == 2 and "broke these rules" in llm.requests[1].prompt
    assert "79%" not in a.headline


def test_good_model_wording_is_used_and_numbers_come_from_code(alerts: list[Alert]):
    a = next(x for x in alerts if x.detector == "process_drift")
    good = AlertWording(
        headline="Quote follow-up slows in {F1}",
        cause="Likely slower follow-up: {F3} against {F4}.",
        action="Set a follow-up target for open quotes.",
        explanation=["Follow-up takes {F3}.", "Win rate is {F5}.", "That costs {F9} a year."],
    )
    word_alert(a, ScriptedLLM(good))
    assert a.wording_source == "fake-model"
    assert a.facts[2].display in a.cause and "{F" not in a.cause
    assert a.explanation[2] == f"That costs {a.facts[8].display} a year."


def test_refresh_cli_runs_offline(generated: Generated, tmp_path: Path, monkeypatch):
    from typer.testing import CliRunner

    from radar.cli import app
    from radar.config import get_settings

    monkeypatch.setenv("RADAR_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    result = CliRunner().invoke(app, ["refresh", str(generated.csv_dir)])
    assert result.exit_code == 0, result.output
    assert "Alerts" in result.output and "template" in result.output
