"""Weekly brief: numbers equal the live view's query and the stored alerts; words pass the guard."""

from __future__ import annotations

import html
import json

import pytest
from pydantic import BaseModel

from radar import formatting as fmt
from radar.brief import Brief, BriefWording, build_brief, load_brief, render_email, teams_card
from radar.db import connect_read_only
from radar.llm.base import LLMRequest, LLMResult
from radar.metrics.queries import Filters, kpi_query, periods, read_dates

from conftest import Generated


class FakeLLM:
    provider = "fake"
    model = "fake-model"

    def __init__(self, *outputs: BaseModel) -> None:
        self.outputs = list(outputs)
        self.requests: list[LLMRequest] = []

    def generate[T: BaseModel](self, request: LLMRequest, schema: type[T]) -> LLMResult[T]:
        self.requests.append(request)
        if not self.outputs:
            return LLMResult(None, "none", "fake", "fake-model", "no answer")
        out = self.outputs.pop(0)
        assert isinstance(out, schema)
        return LLMResult(out, "live", "fake", "fake-model")


@pytest.fixture(scope="module")
def con(generated: Generated):
    return connect_read_only(generated.db_path)


@pytest.fixture(scope="module")
def brief(con) -> Brief:
    b = load_brief(con)
    assert b is not None, "refresh should store the brief"
    return b


def test_kpis_match_the_live_view_query(con, brief: Brief):
    d = read_dates(con)
    k = kpi_query(Filters(), periods(d.last_closed_month)["ytd"]).run(con).iloc[0]
    got = {x.label: (x.value, x.delta) for x in brief.kpis}
    assert got == {
        "Orders booked": (fmt.eur(k.orders), f"{fmt.delta_pct(k.orders_yoy)} vs last year"),
        "Invoiced sales": (fmt.eur(k.sales), f"{fmt.delta_pct(k.sales_yoy)} vs last year"),
        "Plan": (fmt.eur(k.plan), None),
        "Variance to plan": (
            fmt.eur(k.variance, signed=True),
            f"{fmt.delta_pct(k.variance_pct)} vs plan",
        ),
    }
    assert brief.period_key == "ytd"


def test_items_are_the_top_five_alerts(con, brief: Brief):
    top = con.execute(
        "SELECT alert_id, eur_at_stake, headline FROM alerts ORDER BY rank LIMIT 5"
    ).fetchall()
    assert [(i.alert_id, i.at_stake, i.headline) for i in brief.items] == [
        (a, fmt.eur(v), h) for a, v, h in top
    ]
    assert brief.total_at_stake == fmt.eur(sum(v for _, v, _ in top))


def test_offline_brief_uses_template_and_round_trips(brief: Brief):
    assert brief.summary_source == "template"
    assert len(brief.summary) == 2
    assert Brief.from_json(brief.to_json()) == brief


def test_email_and_teams_card_carry_label_and_numbers(brief: Brief):
    page = render_email(brief, "http://radar.example")
    assert "Synthetic data" in page
    for k in brief.kpis:
        assert html.escape(k.value) in page
    for i in brief.items:
        assert html.escape(i.headline) in page
        assert f"http://radar.example/alerts?alert={i.alert_id}" in page
    card = json.dumps(teams_card(brief, "http://radar.example"), ensure_ascii=False)
    assert "SYNTHETIC DATA" in card
    assert all(i.at_stake in card for i in brief.items)


def test_model_summary_is_used_when_it_passes_the_guard(con):
    llm = FakeLLM(BriefWording(summary=["Sales are at {F4} against plan.", "Watch {F9} first."]))
    b = build_brief(con, llm)
    assert b.summary_source == "fake-model"
    assert b.summary[0].startswith("Sales are at ") and "{" not in " ".join(b.summary)


def test_model_summary_with_digits_falls_back_to_template(con):
    bad = BriefWording(summary=["Sales fell 5% this year.", "Two alerts matter."])
    b = build_brief(con, FakeLLM(bad, bad))
    assert b.summary_source == "template"
