from __future__ import annotations

import pytest

from radar.formatting import MINUS
from radar.narrate.placeholders import (
    FactPack,
    NumberRuleError,
    cited_facts,
    fill,
    find_violations,
)


@pytest.fixture
def facts() -> FactPack:
    pack = FactPack()
    pack.add("Greenfield orders change vs baseline", f"{MINUS}58%", -0.58, "SELECT ...")
    pack.add("Money at stake per year", "€4.2m", 4_200_000)
    pack.add("Customers announcing US plants", "3", 3)
    return pack


def test_ids_are_sequential(facts: FactPack):
    assert [f.id for f in facts] == ["F1", "F2", "F3"]
    assert "F2 | Money at stake per year | €4.2m" in facts.to_prompt()


def test_fill_replaces_placeholders(facts: FactPack):
    text = "Greenfield orders fell {F1}, putting {F2} a year at stake; {F3} customers are moving."
    assert fill(text, facts) == (
        f"Greenfield orders fell {MINUS}58%, putting €4.2m a year at stake; 3 customers are moving."
    )


def test_cited_facts_in_first_use_order(facts: FactPack):
    cited = cited_facts("{F2} at stake after a {F1} drop, see {F2}", facts)
    assert [f.id for f in cited] == ["F2", "F1"]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("Orders fell 58% this quarter.", "digits"),
        ("Orders fell {F1} over the last 2 quarters.", "digits"),
        ("Orders fell by half.", "number words"),
        ("Three customers announced plants.", "number words"),
        ("Orders doubled.", "number words"),
        ("Orders fell {F9}.", "unknown placeholder"),
        ("Orders fell {F1}%.", "unit symbol"),
        ("At stake: €{F2}.", "unit symbol"),
    ],
)
def test_violations_are_caught(facts: FactPack, text: str, problem: str):
    problems = find_violations(text, facts)
    assert any(problem in p for p in problems), problems
    with pytest.raises(NumberRuleError):
        fill(text, facts)


def test_plain_words_and_one_are_allowed(facts: FactPack):
    text = "Orders fell {F1}; one customer is building abroad, the others are quiet."
    assert find_violations(text, facts) == []
