from __future__ import annotations

import csv
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from radar.config import Settings, get_settings

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).resolve().parents[1]

Row = dict[str, str]


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Every test gets its own data folder, ignores the real .env and never calls a model."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for var in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "RADAR_LLM_PROVIDER", "RADAR_LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("RADAR_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("RADAR_LLM_MODE", "offline")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def mini_dir(tmp_path: Path) -> Path:
    """A writable copy of the small valid CSV set."""
    dst = tmp_path / "csv"
    shutil.copytree(FIXTURES / "mini", dst)
    return dst


def edit_csv(path: Path, fn: Callable[[list[Row]], list[Row]], fields: list[str] | None = None):
    """Rewrite a CSV after applying fn to its rows (list of dicts)."""
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        header = list(reader.fieldnames or [])
    rows = fn(rows)
    header = fields or header
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def set_value(column: str, value: str, row_index: int = 0) -> Callable[[list[Row]], list[Row]]:
    def apply(rows: list[Row]) -> list[Row]:
        rows[row_index][column] = value
        return rows

    return apply


@dataclass
class Generated:
    """The default synthetic dataset, generated and loaded once per test session."""

    data_dir: Path
    db_path: Path
    key: dict[str, Any]

    @property
    def csv_dir(self) -> Path:
        return self.data_dir / "raw"


@pytest.fixture(scope="session")
def generated(tmp_path_factory: pytest.TempPathFactory) -> Generated:
    from radar.generate.generator import generate
    from radar.generate.spec import load_dataset_spec, load_stories
    from radar.llm.cache import CachedLLMClient, LLMCache
    from radar.pipeline import refresh

    data_dir = tmp_path_factory.mktemp("generated") / "data"
    result = generate(
        load_dataset_spec(ROOT / "config" / "dataset.yaml"),
        load_stories(ROOT / "config" / "stories.yaml"),
        data_dir / "raw",
    )
    offline = CachedLLMClient(None, LLMCache(data_dir / "state" / "test.sqlite"), "offline", "none")
    loaded = refresh(data_dir / "raw", data_dir / "db", offline).load
    assert loaded.report.issues == [], [i.as_text() for i in loaded.report.issues]
    return Generated(data_dir, loaded.db_path, result.answer_key)
