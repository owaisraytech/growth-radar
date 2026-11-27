"""Smoke tests: every page renders, with and without data, and shows the synthetic label."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from radar.config import get_settings
from radar.ingest.load import load_csv_dir

from conftest import ROOT, Generated

MAIN = str(ROOT / "app" / "main.py")
PAGES = [
    "views/live_view.py",
    "views/alerts.py",
    "views/white_space.py",
    "views/weekly_brief.py",
    "views/ask.py",
    "views/rows.py",
    "views/data.py",
]


def _has_synthetic_banner(at: AppTest) -> bool:
    return any("Synthetic data" in m.value for m in at.markdown)


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_with_banner(page: str):
    at = AppTest.from_file(MAIN, default_timeout=30).run()
    at.switch_page(page).run()
    assert not at.exception, at.exception
    assert _has_synthetic_banner(at)


def test_data_page_shows_loaded_data(mini_dir: Path):
    load_csv_dir(mini_dir, get_settings().db_dir)
    at = AppTest.from_file(MAIN, default_timeout=30).run()
    at.switch_page("views/data.py").run()
    assert not at.exception, at.exception
    assert [m.label for m in at.metric][:2] == ["customers", "orders"]
    assert any("2026-11-20" in c.value for c in at.caption)


@pytest.fixture
def with_generated_data(generated: Generated, monkeypatch: pytest.MonkeyPatch) -> Generated:
    monkeypatch.setenv("RADAR_DATA_DIR", str(generated.data_dir))
    get_settings.cache_clear()
    return generated


def _page(page: str, params: dict[str, list[str] | str] | None = None) -> AppTest:
    at = AppTest.from_file(MAIN, default_timeout=60).run()
    at.switch_page(page)
    for key, value in (params or {}).items():
        at.query_params[key] = value
    at.run()
    assert not at.exception, at.exception
    return at


def test_live_view_shows_kpis_charts_and_breakdown(with_generated_data: Generated):
    at = _page("views/live_view.py")
    labels = [m.label for m in at.metric]
    assert labels == ["Orders booked", "Invoiced sales", "Plan", "Variance to plan"]
    assert all(m.value.startswith(("€", "\u2212€", "+€")) for m in at.metric)
    assert any("Show SQL" in e.label for e in at.expander)
    assert len(at.dataframe) >= 2  # table view + breakdown


def test_live_view_takes_filters_from_the_url(with_generated_data: Generated):
    at = _page(
        "views/live_view.py",
        {"country": ["IE"], "industry": "Life sciences", "dim": "customer", "period": "last_12m"},
    )
    assert at.multiselect(key="f_country").value == ["IE"]
    assert at.multiselect(key="f_industry").value == ["Life sciences"]
    assert [m.label for m in at.metric][2] == "Plan"
    assert at.metric[2].value == "n/a"  # plan does not exist by industry
    breakdown = at.dataframe[-1].value
    assert "customer_name" in breakdown.columns and len(breakdown) > 0


def test_rows_page_opens_from_a_link(with_generated_data: Generated):
    at = _page(
        "views/rows.py",
        {"table": "quotes", "country": "PL", "start": "2026-08-01", "end": "2026-10-01"},
    )
    assert at.multiselect(key="f_country").value == ["PL"]
    assert int(at.metric[0].value.replace(",", "")) > 50
    shown = at.dataframe[0].value
    assert set(shown["country"]) == {"PL"}


def _card_titles(at: AppTest) -> list[str]:
    return [m.value for m in at.markdown if m.value.startswith("#### ")]


def test_alerts_page_shows_ranked_cards(with_generated_data: Generated):
    at = _page("views/alerts.py")
    titles = _card_titles(at)
    assert len(titles) >= 6 and titles[0].startswith("#### 1. ")
    assert sum(m.label == "At stake per year" for m in at.metric) == len(titles)


def test_alert_deep_link_and_vote(with_generated_data: Generated):
    from radar.config import get_settings
    from radar.feedback import FeedbackStore

    at = _page("views/alerts.py", {"alert": "A-002"})
    assert len(_card_titles(at)) == 1 and _card_titles(at)[0].startswith("#### 2. ")
    next(b for b in at.button if b.label == "Useful").click().run()
    assert not at.exception, at.exception
    assert sum(u for u, _ in FeedbackStore(get_settings().state_db).counts().values()) >= 1


def test_white_space_page(with_generated_data: Generated):
    at = _page("views/white_space.py")
    assert [m.label for m in at.metric] == ["Break in", "Grow", "Defend", "Visit less"]
    s4 = next(s for s in with_generated_data.key["stories"] if s["id"] == "S4")
    targets = at.dataframe[0].value
    assert len(targets) >= 1 and targets["installed_base"].isin(["None", "Small"]).all()
    assert s4["keys"]["customer_id"] in set(at.dataframe[1].value["customer_id"])


def test_weekly_brief_page_shows_email_and_number_check(with_generated_data: Generated):
    at = _page("views/weekly_brief.py")
    assert any(m.value.startswith("**Subject:**") for m in at.markdown)
    assert len(at.tabs) == 3
    assert len(at.dataframe) == 1  # number check table


def test_ask_page_refuses_a_forecast(with_generated_data: Generated):
    at = _page("views/ask.py")
    assert sum(b.label.endswith("?") or "." in b.label for b in at.button) >= 3  # suggestions
    at.chat_input[0].set_value("Forecast next quarter's orders for Germany.").run()
    assert not at.exception, at.exception
    assert any("Forecasts are out of scope" in i.value for i in at.info)
