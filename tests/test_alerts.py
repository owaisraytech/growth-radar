"""The brief's bar: all six stories in the top 10 alerts, at most 4 noise alerts in the top 10.

Checked on the demo seed, on other seeds, and with stories moved to other countries,
so the detectors cannot be tuned to one dataset. Matching uses the generator's
answer key, which the app itself never reads.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from radar.alerts.engine import detect
from radar.alerts.model import Alert
from radar.db import connect_read_only
from radar.generate.generator import generate
from radar.generate.spec import StoriesSpec, load_dataset_spec
from radar.ingest.load import load_csv_dir

from conftest import ROOT, Generated

CONFIG = ROOT / "config"


def matches(alert: Alert, story: dict[str, Any]) -> bool:
    if alert.detector != story["detector"]:
        return False
    keys, seg = story["keys"], alert.segment
    if story["detector"] == "run_rate":
        return (
            seg.get("country") == keys["country"]
            and seg.get("order_type") == keys["order_type"]
            and seg.get("industry") in (None, keys["industry"])
        )
    if story["detector"] == "price_volume_mix":
        overlap = set(seg["countries"]) & set(keys["countries"])
        return seg["product_line"] == keys["product_line"] and len(overlap) >= 2
    if "customer_id" in keys:
        return seg.get("customer_id") == keys["customer_id"]
    return seg.get("country") == keys["country"]


def report(alerts: list[Alert], key: dict[str, Any]) -> tuple[dict[str, int | None], int]:
    """Rank of each story's first matching alert, and the noise count in the top 10."""
    ranks: dict[str, int | None] = {}
    story_alerts: set[int] = set()
    for story in key["stories"]:
        hit = next((a for a in alerts if matches(a, story)), None)
        ranks[story["id"]] = hit.rank if hit else None
        story_alerts |= {id(a) for a in alerts if matches(a, story)}
    noise = sum(1 for a in alerts[:10] if id(a) not in story_alerts)
    return ranks, noise


def describe(alerts: list[Alert]) -> str:
    return "\n".join(f"{a.rank:2d} {a.detector:17s} {a.segment_label}" for a in alerts[:12])


def assert_brief_bar(alerts: list[Alert], key: dict[str, Any]) -> None:
    ranks, noise = report(alerts, key)
    missing = {s: r for s, r in ranks.items() if r is None or r > 10}
    assert not missing, f"stories outside the top 10: {missing}\n{describe(alerts)}"
    assert noise <= 4, f"{noise} noise alerts in the top 10\n{describe(alerts)}"


def test_demo_dataset_meets_the_bar(generated: Generated):
    con = connect_read_only(generated.db_path)
    try:
        assert_brief_bar(detect(con), generated.key)
    finally:
        con.close()


def _build(tmp: Path, seed: int, moves: dict[str, dict[str, str]]) -> tuple[list[Alert], dict]:
    raw = yaml.safe_load((CONFIG / "stories.yaml").read_text(encoding="utf-8"))
    for story in raw["stories"]:
        story.update(moves.get(story["id"], {}))
    ds = load_dataset_spec(CONFIG / "dataset.yaml").model_copy(update={"seed": seed})
    result = generate(ds, StoriesSpec.model_validate(raw), tmp / "csv")
    loaded = load_csv_dir(tmp / "csv", tmp / "db")
    con = connect_read_only(loaded.db_path)
    try:
        return detect(con), result.answer_key
    finally:
        con.close()


@pytest.mark.parametrize("seed", [7, 11, 2024])
def test_other_seeds_meet_the_bar(tmp_path: Path, seed: int):
    alerts, key = _build(tmp_path, seed, {})
    assert_brief_bar(alerts, key)


def test_moved_stories_meet_the_bar(tmp_path: Path):
    moves = {
        "S1": {"country": "DE"},
        "S3": {"country": "NL"},
        "S4": {"country": "SE"},
        "S5": {"country": "IT"},
        "S6": {"country": "SE"},
    }
    alerts, key = _build(tmp_path, 99, moves)
    assert key["stories"][0]["keys"]["country"] == "DE"
    assert_brief_bar(alerts, key)
