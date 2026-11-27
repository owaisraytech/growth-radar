"""Weekly brief: the top alerts as an email (HTML) and a Teams card (Adaptive Card JSON).

The KPIs come from `kpi_query` with no filters over the year to date, the same query the live
view runs for "Year to date", and are formatted by the same functions. Alert figures come from
the stored alerts. So every number in the brief matches a number on screen.

The model writes only the summary, with placeholders; code fills in the numbers.
The brief is built during `radar refresh` and stored in the database with the alerts.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel, ConfigDict

from radar import formatting as fmt
from radar.alerts.model import DETECTOR_LABELS
from radar.llm.base import LLMClient, LLMRequest
from radar.metrics.queries import Filters, Query, kpi_query, periods, read_dates
from radar.narrate.placeholders import PROMPT_RULES, FactPack, fill, find_violations

log = logging.getLogger(__name__)

TOP_N = 5
PERIOD_KEY = "ytd"  # the live view period the brief's KPIs match
SYNTHETIC_NOTE = "All companies, people and figures are fictional, generated for this demo."


@dataclass
class BriefKpi:
    label: str
    value: str
    delta: str | None  # e.g. "+3.2% vs last year", exactly as the live view prints it


@dataclass
class BriefItem:
    rank: int
    alert_id: str
    detector: str
    segment_label: str
    at_stake: str
    headline: str
    cause: str
    action: str


@dataclass
class Brief:
    as_of: date
    period_key: str
    period_label: str
    period_range: str
    kpis: list[BriefKpi]
    summary: list[str]
    summary_source: str
    items: list[BriefItem]
    total_at_stake: str
    sql: list[str] = field(default_factory=list)

    @property
    def subject(self) -> str:
        return (
            f"Growth Radar weekly brief: {len(self.items)} alerts, data as of {self.as_of:%d %b %Y}"
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), default=str)

    @classmethod
    def from_json(cls, raw: str) -> Brief:
        d: dict[str, Any] = json.loads(raw)
        d["as_of"] = date.fromisoformat(d["as_of"])
        d["kpis"] = [BriefKpi(**k) for k in d["kpis"]]
        d["items"] = [BriefItem(**i) for i in d["items"]]
        return cls(**d)


# ---------------------------------------------------------------- numbers
def _money(x: object, signed: bool = False) -> str:
    return "n/a" if pd.isna(x) else fmt.eur(float(x), signed=signed)  # type: ignore[arg-type]


def _delta(x: object, suffix: str) -> str | None:
    return None if pd.isna(x) else f"{fmt.delta_pct(float(x))} {suffix}"  # type: ignore[arg-type]


def _pct(x: object) -> str:
    return "n/a" if pd.isna(x) else fmt.pct(float(x))  # type: ignore[arg-type]


def top_alerts_query(n: int = TOP_N) -> Query:
    return Query(
        "SELECT rank, alert_id, detector, segment_label, eur_at_stake, headline, cause, action\n"
        "FROM alerts\nWHERE rank <= ?\nORDER BY rank",
        (n,),
    )


def _kpis(con: duckdb.DuckDBPyConnection) -> tuple[list[BriefKpi], Query, Any]:
    d = read_dates(con)
    p = periods(d.last_closed_month)[PERIOD_KEY]
    q = kpi_query(Filters(), p)
    k = q.run(con).iloc[0]
    kpis = [
        BriefKpi("Orders booked", _money(k.orders), _delta(k.orders_yoy, "vs last year")),
        BriefKpi("Invoiced sales", _money(k.sales), _delta(k.sales_yoy, "vs last year")),
        BriefKpi("Plan", _money(k.plan), None),
        BriefKpi(
            "Variance to plan", _money(k.variance, signed=True), _delta(k.variance_pct, "vs plan")
        ),
    ]
    return kpis, q, k


# ---------------------------------------------------------------- words
class BriefWording(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: list[str]


SYSTEM = f"""You write the opening of a weekly email for the sales and marketing leaders of a
European supplier of industrial automation. They read it in under a minute.

{PROMPT_RULES}

Write `summary`: two or three short sentences. First the overall position against plan and last
year for the period, then the one or two alerts with the most money at stake per year and the
total at stake. Do not list every alert: the email lists them below.
Changes already carry their sign: write "at {{F4}} against plan", never "down {{F4}}".
Use only the facts given. Plain, calm English, no hype."""


def _pack(brief_kpis: Any, p_label: str, top: pd.DataFrame, total: float) -> FactPack:
    pack = FactPack()
    pack.add("Period", p_label)
    pack.add("Invoiced sales", _money(brief_kpis.sales))
    pack.add("Invoiced sales vs last year", _pct(brief_kpis.sales_yoy))
    pack.add("Variance to plan", _money(brief_kpis.variance, signed=True))
    pack.add("Variance to plan, percent", _pct(brief_kpis.variance_pct))
    pack.add("Orders booked vs last year", _pct(brief_kpis.orders_yoy))
    pack.add("Alerts in this brief", fmt.count(len(top)))
    pack.add("Money at stake per year, these alerts", fmt.eur(total))
    for r in top.to_dict("records"):
        pack.add(f"Alert {r['rank']}: where", str(r["segment_label"]))
        pack.add(
            f"Alert {r['rank']}: type", DETECTOR_LABELS.get(str(r["detector"]), str(r["detector"]))
        )
        pack.add(f"Alert {r['rank']}: at stake per year", fmt.eur(float(r["eur_at_stake"])))
    return pack


def _template(pack: FactPack, n_alerts: int) -> list[str]:
    ids = {f.label: "{" + f.id + "}" for f in pack}
    out = [
        f"{ids['Period']}: invoiced sales are {ids['Invoiced sales']}, at "
        f"{ids['Variance to plan']} against plan and {ids['Invoiced sales vs last year']} "
        "against last year.",
    ]
    if n_alerts:
        out.append(
            f"The radar found {ids['Alerts in this brief']} alerts worth "
            f"{ids['Money at stake per year, these alerts']} a year; the largest is in "
            f"{ids['Alert 1: where']} ({ids['Alert 1: type']}, "
            f"{ids['Alert 1: at stake per year']} a year)."
        )
    else:
        out.append("The radar found no alerts this week.")
    return out


def _problems(w: BriefWording, pack: FactPack) -> list[str]:
    problems = [] if 2 <= len(w.summary) <= 3 else ["summary must have two or three sentences"]
    for s in w.summary:
        problems += find_violations(s, pack)
    return problems


def _request(pack: FactPack, complaint: str | None = None) -> LLMRequest:
    prompt = f"Facts (use the ids as placeholders):\n{pack.to_prompt()}"
    if complaint:
        prompt += f"\n\nYour previous summary broke these rules, fix them:\n{complaint}"
    return LLMRequest(
        purpose="brief_summary", system=SYSTEM, prompt=prompt, effort="low", max_tokens=4000
    )


def _summary(pack: FactPack, n_alerts: int, llm: LLMClient) -> tuple[list[str], str]:
    result = llm.generate(_request(pack), BriefWording)
    if result.ok and result.output is not None:
        problems = _problems(result.output, pack)
        if not problems:
            return [fill(s, pack) for s in result.output.summary], result.model
        log.info("Brief summary rejected: %s", problems)
        retry = llm.generate(_request(pack, "\n".join(problems)), BriefWording)
        if retry.ok and retry.output is not None and not _problems(retry.output, pack):
            return [fill(s, pack) for s in retry.output.summary], retry.model
    return [fill(s, pack) for s in _template(pack, n_alerts)], "template"


# ---------------------------------------------------------------- build and store
def build_brief(con: duckdb.DuckDBPyConnection, llm: LLMClient) -> Brief:
    d = read_dates(con)
    p = periods(d.last_closed_month)[PERIOD_KEY]
    kpis, kq, k = _kpis(con)
    tq = top_alerts_query()
    top = tq.run(con)
    total = float(top.eur_at_stake.sum()) if len(top) else 0.0
    pack = _pack(k, p.label, top, total)
    summary, source = _summary(pack, len(top), llm)
    items = [
        BriefItem(
            rank=int(r["rank"]),
            alert_id=str(r["alert_id"]),
            detector=DETECTOR_LABELS.get(str(r["detector"]), str(r["detector"])),
            segment_label=str(r["segment_label"]),
            at_stake=fmt.eur(float(r["eur_at_stake"])),
            headline=str(r["headline"]),
            cause=str(r["cause"]),
            action=str(r["action"]),
        )
        for r in top.to_dict("records")
    ]
    return Brief(
        as_of=d.as_of,
        period_key=PERIOD_KEY,
        period_label=p.label,
        period_range=f"{p.start:%b %Y} to {p.end:%b %Y}",
        kpis=kpis,
        summary=summary,
        summary_source=source,
        items=items,
        total_at_stake=fmt.eur(total),
        sql=[kq.display(), tq.display()],
    )


def store_brief(con: duckdb.DuckDBPyConnection, brief: Brief) -> None:
    con.execute("CREATE OR REPLACE TABLE brief (brief_json VARCHAR)")
    con.execute("INSERT INTO brief VALUES (?)", [brief.to_json()])


def load_brief(con: duckdb.DuckDBPyConnection) -> Brief | None:
    try:
        row = con.execute("SELECT brief_json FROM brief").fetchone()
    except duckdb.CatalogException:
        return None  # database built before the brief existed
    return Brief.from_json(row[0]) if row else None


# ---------------------------------------------------------------- outputs
_env = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def render_email(brief: Brief, app_url: str) -> str:
    """Self-contained HTML email: inline styles and tables, so mail clients show it as is."""
    return _env.get_template("brief_email.html").render(
        b=brief, app=app_url.rstrip("/"), note=SYNTHETIC_NOTE
    )


def teams_card(brief: Brief, app_url: str) -> dict[str, Any]:
    """Teams message with an Adaptive Card, ready for a Teams workflow. Nothing is posted."""
    app = app_url.rstrip("/")
    body: list[dict[str, Any]] = [
        {
            "type": "TextBlock",
            "text": f"SYNTHETIC DATA · {SYNTHETIC_NOTE}",
            "size": "Small",
            "color": "Warning",
            "wrap": True,
        },
        {
            "type": "TextBlock",
            "text": "Growth Radar weekly brief",
            "size": "Large",
            "weight": "Bolder",
        },
        {
            "type": "TextBlock",
            "text": f"Data as of {brief.as_of:%d %b %Y}",
            "isSubtle": True,
            "spacing": "None",
        },
        {"type": "TextBlock", "text": " ".join(brief.summary), "wrap": True},
        {
            "type": "FactSet",
            "facts": [
                {"title": k.label, "value": f"{k.value} ({k.delta})" if k.delta else k.value}
                for k in brief.kpis
            ],
        },
    ]
    for item in brief.items:
        body.append(
            {
                "type": "Container",
                "separator": True,
                "items": [
                    {
                        "type": "TextBlock",
                        "text": f"{item.rank}. {item.headline}",
                        "weight": "Bolder",
                        "wrap": True,
                    },
                    {
                        "type": "FactSet",
                        "facts": [
                            {"title": "At stake per year", "value": item.at_stake},
                            {"title": "Likely cause", "value": item.cause},
                            {"title": "Suggested action", "value": item.action},
                        ],
                    },
                ],
                "selectAction": {
                    "type": "Action.OpenUrl",
                    "url": f"{app}/alerts?alert={item.alert_id}",
                },
            }
        )
    card = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.5",
        "body": body,
        "actions": [
            {"type": "Action.OpenUrl", "title": "Open alerts", "url": f"{app}/alerts"},
            {
                "type": "Action.OpenUrl",
                "title": "Open live view",
                "url": f"{app}/?period={brief.period_key}",
            },
        ],
    }
    return {
        "type": "message",
        "attachments": [
            {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}
        ],
    }
