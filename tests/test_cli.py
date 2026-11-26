from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from radar.cli import app

from conftest import edit_csv, set_value

runner = CliRunner()


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in ("info", "contract", "validate", "load", "llm-check"):
        assert command in result.output


def test_validate_ok_and_failing(mini_dir: Path):
    assert runner.invoke(app, ["validate", str(mini_dir)]).exit_code == 0
    edit_csv(mini_dir / "customers.csv", set_value("installed_base", "Huge"))
    result = runner.invoke(app, ["validate", str(mini_dir)])
    assert result.exit_code == 1
    assert "installed_base" in result.output


def test_load_then_info(mini_dir: Path):
    loaded = runner.invoke(app, ["load", str(mini_dir)])
    assert loaded.exit_code == 0, loaded.output
    assert "data as of 2026-11-20" in loaded.output

    info = runner.invoke(app, ["info"])
    assert info.exit_code == 0, info.output
    assert "2026-11-20" in info.output
    assert "offline" in info.output


def test_load_failure_exits_nonzero(mini_dir: Path):
    (mini_dir / "orders.csv").unlink()
    result = runner.invoke(app, ["load", str(mini_dir)])
    assert result.exit_code == 1
    assert "unchanged" in result.output


def test_contract_writes_markdown(tmp_path: Path):
    out = tmp_path / "contract.md"
    assert runner.invoke(app, ["contract", "--out", str(out)]).exit_code == 0
    assert "## `orders.csv`" in out.read_text(encoding="utf-8")


def test_llm_check_offline_exits_nonzero():
    result = runner.invoke(app, ["llm-check"])
    assert result.exit_code == 1
    assert "Not available" in result.output
