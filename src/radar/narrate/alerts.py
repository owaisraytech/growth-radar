"""Words for alert cards. The model sees the facts as placeholders and never types a number.

Order of preference: model wording that passes the number guard, then one retry with
the guard's complaints, then a fixed template (also what offline mode shows).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, ConfigDict

from radar.alerts.model import DETECTOR_LABELS, Alert
from radar.llm.base import LLMClient, LLMRequest
from radar.narrate.placeholders import PROMPT_RULES, FactPack, fill, find_violations

log = logging.getLogger(__name__)


class AlertWording(BaseModel):
    model_config = ConfigDict(extra="forbid")

    headline: str
    cause: str
    action: str
    explanation: list[str]


SYSTEM = f"""You write alert cards for the sales and marketing team of a European supplier of
industrial automation (control systems, instruments, valves, test and safety equipment).
Readers are busy account managers and an engineer who checks every number.

{PROMPT_RULES}

Write:
- headline: at most twelve words, the change and where it happened.
- cause: one sentence with the most likely driver. Say "likely" when the facts only suggest it.
- action: one sentence, a concrete next step for the account team this week.
- explanation: a list of exactly three sentences: what changed, why it matters, what in the
  facts supports the cause.
Changes and variances already carry their sign (+ or the minus sign): write "changed by
{{F5}}" or "at {{F5}}", never "down {{F5}}" or "up {{F5}}". Money labelled "at risk", "lost" or
"opportunity" is an amount per year: say so.
Use only the facts given. Plain, calm English. No hype, no exclamation marks."""

CONTEXT = {
    "run_rate": "Orders in a segment fell sharply, against both the same months last year and "
    "the six months before. The number of orders fell too, not just their size.",
    "price_volume_mix": "In one product line, price rose (like for like, against standard cost) "
    "while units fell in several countries. Margin looks fine; customers are buying less.",
    "silent_decline": "A customer with a large installed base is buying fewer spares quarter "
    "after quarter, with no lost quote on record: the decline is silent.",
    "white_space": "A growing customer with no installed base announced investments, and we "
    "have sent no quotes.",
    "hidden_shortfall": "A country is on plan in total, but only because of one large order; "
    "repeat business underneath is falling.",
    "process_drift": "In one country, quotes wait longer for a first follow-up and the share of "
    "quotes won has dropped with it.",
}


def build_pack(alert: Alert) -> tuple[FactPack, dict[str, str]]:
    pack = FactPack()
    by_label = {f.label: pack.add(f.label, f.display, f.value) for f in alert.facts}
    return pack, by_label


def _problems(w: AlertWording, pack: FactPack) -> list[str]:
    problems = []
    if len(w.explanation) != 3:
        problems.append(f"explanation must have exactly three sentences, got {len(w.explanation)}")
    for name, text in (
        ("headline", w.headline),
        ("cause", w.cause),
        ("action", w.action),
        *(("explanation", s) for s in w.explanation),
    ):
        problems += [f"{name}: {p}" for p in find_violations(text, pack)]
    return problems


# ---------------------------------------------------------------- templates
def _t(alert: Alert, p: dict[str, str]) -> AlertWording:
    """Fixed wording per detector, built from the same placeholders."""
    g = p.get
    d = alert.detector
    if d == "run_rate":
        signals = g("Customers in the segment announcing new plants")
        cause = (
            f"Likely new projects moving elsewhere: {signals} in this segment announced new plants."
            if signals
            else "Fewer orders arrived in both halves of the period; the cause is not yet clear."
        )
        return AlertWording(
            headline=f"{p['Segment']}: orders {p['Change vs last year']} vs last year",
            cause=cause,
            action="Call the largest accounts in this segment to ask where their next projects "
            "will be built.",
            explanation=[
                f"Orders over {p['Period']} were {p['Orders in the period']}, against "
                f"{p['Orders in the same months last year']} in the same months last year.",
                f"At this pace the segment books {p['Orders at risk per year']} less per year.",
                f"The number of orders fell too ({p['Number of orders, now vs last year']}), "
                "so this is not one missing project.",
            ],
        )
    if d == "price_volume_mix":
        return AlertWording(
            headline=f"{p['Product line']}: price up, units down in {p['Countries']}",
            cause=f"Likely the price rise of {p['Price vs last year, like for like']}: units fell "
            f"{p['Units vs last year']} while the same line elsewhere moved "
            f"{p['Same line in other countries']}.",
            action="Review the price change with the country managers and check which "
            "customers moved volume.",
            explanation=[
                f"Like-for-like price rose {p['Price vs last year, like for like']} while units "
                f"fell {p['Units vs last year']}.",
                f"Margin looks healthy at {p['Margin now']} against {p['Margin last year']}, "
                "which hides the loss of volume.",
                f"The lost units are worth {p['Revenue lost with the units, per year']} a year.",
            ],
        )
    if d == "silent_decline":
        return AlertWording(
            headline=f"{p['Customer']}: spares falling quarter after quarter",
            cause="Likely buying spares elsewhere or running down stock; no lost quote was "
            "recorded.",
            action="Ask the account owner to visit the site and review the spares agreement.",
            explanation=[
                f"Spares fell to {p['Spares over the three quarters']} from "
                f"{p['Same quarters last year']} in the same quarters last year.",
                f"By quarter the change was {p['Spares by quarter vs a year earlier']}, while "
                f"other customers in the country moved {p['Other customers in the country']}.",
                f"With a {p['Installed base']} installed base, {p['Spares at risk per year']} "
                "a year is at risk.",
            ],
        )
    if d == "white_space":
        return AlertWording(
            headline=f"{p['Customer']}: investing, and no quote from us",
            cause=f"The customer announced investments ({p['Headlines']}) but we have no "
            "installed base there.",
            action="Assign an account owner and request a meeting about the new capacity.",
            explanation=[
                f"{p['Customer']} has {p['Investment signals in the last year']} investment "
                f"signals and {p['Quotes sent in the last year']} quotes in the last year.",
                f"Spend with us is small at {p['Spend with us, last 12 months']} but moving "
                f"{p['Spend trend vs prior 12 months']}.",
                f"The opportunity is about {p['Opportunity per year']} a year.",
            ],
        )
    if d == "hidden_shortfall":
        return AlertWording(
            headline=f"{p['Country']}: on plan only because of one large order",
            cause=f"Repeat business is down {p['Repeat business (spares) vs last year']}, hidden "
            "by one project order.",
            action="Review the spares accounts in this country before the next plan review.",
            explanation=[
                f"Sales are {p['Sales vs plan']} against plan for {p['Period']}.",
                f"Without the largest order ({p['Largest order']}) sales would be "
                f"{p['Sales vs plan without it']} against plan.",
                f"Falling repeat business puts {p['Repeat business at risk per year']} a year "
                "at risk.",
            ],
        )
    return AlertWording(  # process_drift
        headline=f"{p['Country']}: slower quote follow-up, fewer wins",
        cause=f"Likely the slower follow-up: {p['Median days to first follow-up now']} now "
        f"against {p['Same months last year']} last year.",
        action="Check the sales team's capacity and set a follow-up target for open quotes.",
        explanation=[
            f"The median wait for a first follow-up is {p['Median days to first follow-up now']} "
            f"against {p['Same months last year']} last year.",
            f"The quote win rate fell to {p['Quote win rate now']} from "
            f"{p['Quote win rate last year']}.",
            f"At this rate {p['Wins lost per year at this rate']} of wins a year is lost.",
        ],
    )


def template_wording(alert: Alert) -> tuple[AlertWording, FactPack]:
    pack, p = build_pack(alert)
    return _t(alert, p), pack


# ---------------------------------------------------------------- the model
def _request(alert: Alert, pack: FactPack, complaint: str | None = None) -> LLMRequest:
    prompt = (
        f"Alert type: {DETECTOR_LABELS[alert.detector]}\n"
        f"What the detector found: {CONTEXT[alert.detector]}\n\n"
        f"Facts (use the ids as placeholders):\n{pack.to_prompt()}"
    )
    if complaint:
        prompt += f"\n\nYour previous card broke these rules, fix them:\n{complaint}"
    return LLMRequest(
        purpose="alert_wording", system=SYSTEM, prompt=prompt, effort="low", max_tokens=6000
    )


def word_alert(alert: Alert, llm: LLMClient) -> None:
    """Fill headline, cause, action and explanation on the alert (numbers filled by code)."""
    template, pack = template_wording(alert)
    wording, source = template, "template"
    result = llm.generate(_request(alert, pack), AlertWording)
    if result.ok and result.output is not None:
        problems = _problems(result.output, pack)
        if problems:
            log.info("Alert %s wording rejected: %s", alert.alert_id, problems)
            retry = llm.generate(_request(alert, pack, "\n".join(problems)), AlertWording)
            if retry.ok and retry.output is not None and not _problems(retry.output, pack):
                wording, source = retry.output, retry.model
        else:
            wording, source = result.output, result.model
    alert.headline = fill(wording.headline, pack)
    alert.cause = fill(wording.cause, pack)
    alert.action = fill(wording.action, pack)
    alert.explanation = [fill(s, pack) for s in wording.explanation]
    alert.wording_source = source


def word_alerts(
    alerts: list[Alert],
    llm: LLMClient,
    workers: int = 8,
    progress: Callable[[Alert], None] | None = None,
) -> None:
    def one(a: Alert) -> None:
        word_alert(a, llm)
        if progress:
            progress(a)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, alerts))
