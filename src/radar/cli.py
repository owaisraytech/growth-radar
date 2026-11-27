"""`radar` command line. Run `radar --help` for the list of commands."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Annotated

import typer
from pydantic import BaseModel
from rich.console import Console
from rich.table import Table

from radar import __version__
from radar import formatting as fmt
from radar.config import get_settings
from radar.db import current_db_path, read_meta
from radar.ingest.contract import contract_markdown
from radar.ingest.load import ValidationFailedError, load_csv_dir
from radar.ingest.validate import ValidationReport, validate_csv_dir
from radar.llm.factory import key_warning

app = typer.Typer(
    help="Growth Radar: load sales data, find what changed, explain it.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()

CsvDir = Annotated[
    Path | None,
    typer.Argument(help="Folder with the six CSV files. Default: data/raw", show_default=False),
]


def _print_report(report: ValidationReport) -> None:
    if report.row_counts:
        counts = Table("table", "rows", title=f"CSV folder: {report.csv_dir}")
        for name, n in report.row_counts.items():
            counts.add_row(name, f"{n:,}")
        console.print(counts)
    for issue in report.issues:
        style = "red" if issue.severity == "error" else "yellow"
        console.print(issue.as_text(), style=style, markup=False, highlight=False)
    console.print(report.summary(), style="bold green" if report.ok else "bold red")


@app.command()
def info() -> None:
    """Show settings, the loaded database and the LLM status."""
    from radar.llm import get_llm_client

    s = get_settings()
    t = Table("setting", "value", title=f"Growth Radar {__version__}", show_header=False)
    t.add_row("data dir", str(s.data_dir))
    db = current_db_path(s.db_dir)
    if db:
        meta = read_meta(db)
        t.add_row("database", db.name)
        t.add_row("data as of", meta.get("as_of", "?"))
        t.add_row("loaded at", meta.get("loaded_at", "?"))
        t.add_row("rows", meta.get("row_counts", "?"))
    else:
        t.add_row("database", "none loaded (run: radar load <csv-folder>)")
    llm = get_llm_client(s)
    t.add_row("LLM", llm.describe())
    t.add_row("LLM cache", f"{llm.cache.count()} answers")
    console.print(t)
    if warning := key_warning(s):
        console.print(warning, style="yellow", markup=False, highlight=False)


@app.command()
def contract(
    out: Annotated[
        Path | None, typer.Option(help="Write Markdown here instead of printing.")
    ] = None,
) -> None:
    """Print the data contract (the six CSV files and their columns)."""
    md = contract_markdown()
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        console.print(f"Wrote {out}")
    else:
        console.print(md, markup=False, highlight=False)


@app.command()
def validate(csv_dir: CsvDir = None) -> None:
    """Check a CSV folder against the data contract without loading it."""
    report = validate_csv_dir(csv_dir or get_settings().raw_dir)
    _print_report(report)
    raise typer.Exit(0 if report.ok else 1)


@app.command()
def load(csv_dir: CsvDir = None) -> None:
    """Validate a CSV folder and load it into a new database (made current on success)."""
    s = get_settings()
    try:
        result = load_csv_dir(csv_dir or s.raw_dir, s.db_dir)
    except ValidationFailedError as exc:
        _print_report(exc.report)
        console.print("Nothing loaded; the current database is unchanged.", style="red")
        raise typer.Exit(1) from None
    _print_report(result.report)
    console.print(f"Loaded {result.db_path.name}, data as of {result.meta['as_of']}")


@app.command()
def generate(
    out: Annotated[Path | None, typer.Option(help="Output folder. Default: data/raw")] = None,
    seed: Annotated[int | None, typer.Option(help="Override the seed in dataset.yaml")] = None,
    dataset: Annotated[Path | None, typer.Option(help="Dataset spec YAML")] = None,
    stories: Annotated[Path | None, typer.Option(help="Stories spec YAML")] = None,
) -> None:
    """Generate the synthetic CSVs (baseline plus the six seeded stories)."""
    from radar.generate.generator import generate as run_generator
    from radar.generate.spec import load_dataset_spec, load_stories

    s = get_settings()
    ds = load_dataset_spec(dataset or s.config_dir / "dataset.yaml")
    if seed is not None:
        ds = ds.model_copy(update={"seed": seed})
    spec = load_stories(stories or s.config_dir / "stories.yaml")
    result = run_generator(ds, spec, out or s.raw_dir)
    t = Table("table", "rows", title=f"Generated into {result.out_dir} (seed {ds.seed})")
    for name, n in result.row_counts.items():
        t.add_row(name, f"{n:,}")
    console.print(t)
    console.print(f"Data as of {ds.as_of}; {result.seconds:.1f} s")


@app.command()
def refresh(csv_dir: CsvDir = None) -> None:
    """Load the CSVs, find and word the alerts, then switch the app to the new data."""
    from radar.llm import get_llm_client
    from radar.pipeline import refresh as run_refresh

    s = get_settings()
    llm = get_llm_client(s)
    console.print(f"LLM: {llm.describe()}")
    try:
        result = run_refresh(csv_dir or s.raw_dir, s.db_dir, llm)
    except ValidationFailedError as exc:
        _print_report(exc.report)
        console.print("Refresh stopped; the app keeps showing the previous data.", style="red")
        raise typer.Exit(1) from None
    console.print(result.load.report.summary(), style="green")
    t = Table("#", "alert", "about", "at stake / yr", "words", title="Alerts")
    for a in result.alerts:
        t.add_row(
            str(a.rank), a.detector, a.segment_label, fmt.eur(a.eur_at_stake), a.wording_source
        )
    console.print(t)
    console.print(
        f"Refresh done in {result.seconds:.1f} s; data as of {result.load.meta['as_of']}. "
        "Reload the app to see it."
    )


def _open_current():
    from radar.db import connect_read_only

    db = current_db_path(get_settings().db_dir)
    if db is None:
        console.print("No data loaded. Run: radar generate, then radar refresh.", style="red")
        raise typer.Exit(1)
    return connect_read_only(db)


@app.command()
def brief(
    out: Annotated[Path, typer.Option(help="Email HTML file")] = Path("exports/weekly_brief.html"),
    teams: Annotated[Path | None, typer.Option(help="Also write the Teams card JSON here")] = None,
) -> None:
    """Write the weekly brief (built at refresh) as an HTML email, and optionally a Teams card."""
    from radar.brief import load_brief, render_email, teams_card

    b = load_brief(_open_current())
    if b is None:
        console.print("This database has no brief yet. Run: radar refresh", style="red")
        raise typer.Exit(1)
    app_url = get_settings().app_url
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_email(b, app_url), encoding="utf-8")
    console.print(b.subject)
    console.print(f"Wrote {out}")
    if teams:
        teams.parent.mkdir(parents=True, exist_ok=True)
        teams.write_text(json.dumps(teams_card(b, app_url), indent=2), encoding="utf-8")
        console.print(f"Wrote {teams}")


@app.command()
def ask(question: Annotated[str, typer.Argument(help="Question in plain English")]) -> None:
    """Ask the data one question; prints the answer, the SQL and the first rows."""
    from radar.chat import ask as run_ask
    from radar.llm import get_llm_client

    llm = get_llm_client()
    answer = run_ask(question, _open_current(), llm)
    style = {"answered": "green", "refused": "yellow", "failed": "red"}[answer.status]
    console.print(f"[{answer.status}] {answer.text}", style=style, markup=False, highlight=False)
    if answer.sql:
        console.print(answer.sql, markup=False, highlight=False)
    if answer.table is not None:
        console.print(answer.table.head(15).to_string(index=False), markup=False)
    console.print(f"words: {answer.source} | LLM: {llm.describe()}", style="dim")


@app.command("chat-eval")
def chat_eval(
    file: Annotated[Path | None, typer.Option(help="Eval YAML")] = None,
) -> None:
    """Run the chat eval set (calls the model; answers are cached for offline use)."""
    from radar.chat.evals import load_eval, run_eval
    from radar.llm import get_llm_client

    llm = get_llm_client()
    console.print(f"LLM: {llm.describe()}")
    items = load_eval(file or get_settings().config_dir / "chat_eval.yaml")
    con = _open_current()
    results = run_eval(items, con, llm)
    t = Table("ok", "expect", "got", "question", "note", title="Chat eval")
    for r in results:
        t.add_row(
            "PASS" if r.passed else "FAIL",
            r.item.expect,
            r.answer.status,
            r.item.question,
            r.note[:60],
            style=None if r.passed else "red",
        )
    console.print(t)
    passed = sum(r.passed for r in results)
    console.print(f"{passed}/{len(results)} passed")
    raise typer.Exit(0 if passed == len(results) else 1)


class _Ping(BaseModel):
    reply: str


@app.command("llm-check")
def llm_check() -> None:
    """Send one tiny request to the configured model and report the result."""
    from radar.llm import LLMRequest, get_llm_client

import utils.transport
import utils.session
    logging.basicConfig(level=logging.WARNING)
    client = get_llm_client()
    console.print(f"LLM: {client.describe()}")
    if warning := key_warning(get_settings()):
        console.print(warning, style="yellow", markup=False, highlight=False)
    request = LLMRequest(
        purpose="llm_check",
        system="You are a health check. Answer in one short word.",
        prompt="Reply with the word ready.",
        effort="low",
        max_tokens=2000,
    )
    result = client.generate(request, _Ping)
    if result.ok and result.output is not None:
        console.print(
            json.dumps(
                {
                    "reply": result.output.reply,
                    "source": result.source,
                    "model": result.model,
                    "latency_ms": result.latency_ms,
                },
            ),
            style="green",
            markup=False,
            highlight=False,
        )
    else:
        console.print(f"Not available: {result.error}", style="yellow")
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
