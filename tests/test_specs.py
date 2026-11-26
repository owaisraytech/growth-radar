from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from radar.generate.spec import (
    FollowUpDrift,
    SegmentDropWithSignals,
    SilentDecline,
    StoriesSpec,
    WhiteSpace,
    load_dataset_spec,
    load_stories,
)

from conftest import ROOT

CONFIG = ROOT / "config"


def test_dataset_spec_loads():
    spec = load_dataset_spec(CONFIG / "dataset.yaml")
    assert spec.as_of == date(2026, 11, 20)
    assert spec.months == 36


def test_all_six_stories_load_with_one_detector_each():
    spec = load_stories(CONFIG / "stories.yaml")
    assert [s.id for s in spec.stories] == ["S1", "S2", "S3", "S4", "S5", "S6"]
    assert len({s.detector for s in spec.stories}) == 6


def test_story_details_match_the_brief():
    spec = load_stories(CONFIG / "stories.yaml")
    s1 = spec.by_id("S1")
    assert isinstance(s1, SegmentDropWithSignals)
    assert (s1.country, s1.industry, s1.order_type) == ("IE", "Life sciences", "Greenfield project")
    assert s1.duration_months == 6 and s1.start_month == date(2026, 5, 1)

    s3 = spec.by_id("S3")
    assert isinstance(s3, SilentDecline)
    assert s3.quarters == 3 and s3.lost_quotes == 0
    assert s3.first_decline_quarter == date(2026, 1, 1)

    s4 = spec.by_id("S4")
    assert isinstance(s4, WhiteSpace)
    assert s4.installed_base == "None" and len(s4.signal_types) == 2 and s4.quotes == 0

    s6 = spec.by_id("S6")
    assert isinstance(s6, FollowUpDrift)
    assert (s6.follow_up_days_from, s6.follow_up_days_to) == (4, 11)


def _stories_with(tmp_path: Path, **changes) -> Path:
    data = yaml.safe_load((CONFIG / "stories.yaml").read_text(encoding="utf-8"))
    data["stories"][0].update(changes)
    out = tmp_path / "stories.yaml"
    out.write_text(yaml.safe_dump(data), encoding="utf-8")
    return out


@pytest.mark.parametrize(
    "change",
    [
        {"country": "XX"},
        {"industry": "Mining"},
        {"start_month": "May 2026"},
        {"drop_pct": 1.5},
        {"unexpected_field": 1},
    ],
)
def test_bad_story_config_fails_fast(tmp_path: Path, change: dict):
    with pytest.raises(ValidationError):
        load_stories(_stories_with(tmp_path, **change))


def test_duplicate_story_ids_rejected(tmp_path: Path):
    with pytest.raises(ValueError, match="duplicate"):
        load_stories(_stories_with(tmp_path, id="S2"))


def test_story_union_picks_model_by_kind():
    spec = StoriesSpec.model_validate(
        yaml.safe_load((CONFIG / "stories.yaml").read_text(encoding="utf-8"))
    )
    kinds = {type(s).__name__ for s in spec.stories}
    assert len(kinds) == 6
