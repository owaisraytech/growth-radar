"""Fact packs and the number guard.

How the "LLM only writes words around numbers it is given" rule is enforced:

1. Code builds a FactPack from SQL results: F1 = "-58%", F2 = "EUR 4.2m", ...
2. The model sees the facts and writes text with placeholders: "fell {F1}".
3. `find_violations` rejects any text that contains a digit or a number word of
   its own, a placeholder that does not exist, or a unit symbol next to a
   placeholder (the formatted value already carries its unit).
4. `fill` swaps the placeholders for the formatted values.

So every number on screen comes from code, and each one can show its SQL.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

PLACEHOLDER_RE = re.compile(r"\{(F\d+)\}")
_DIGIT_RE = re.compile(r"\d")
# "one" is allowed: it is too common in normal phrasing ("one of the", "one-off").
_NUMBER_WORDS_RE = re.compile(
    r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|"
    r"seventy|eighty|ninety|hundreds?|thousands?|millions?|billions?|dozens?|percent|"
    r"half|halved|double|doubled|twice|triple|tripled|quarter of)\b",
    re.IGNORECASE,
)
_UNIT_NEXT_TO_PLACEHOLDER_RE = re.compile(r"[€$£%]\s*\{F\d+\}|\{F\d+\}\s*[%€$£]")


@dataclass(frozen=True)
class Fact:
    id: str
    label: str
    display: str  # formatted value exactly as it will appear on screen
    value: float | str | None = None  # raw value, for tests and tooltips
    sql: str | None = None  # query the value came from


class FactPack:
    def __init__(self) -> None:
        self._facts: dict[str, Fact] = {}

    def add(
        self, label: str, display: str, value: float | str | None = None, sql: str | None = None
    ) -> str:
        """Add a fact and return its placeholder, e.g. "{F3}"."""
        fact_id = f"F{len(self._facts) + 1}"
        self._facts[fact_id] = Fact(fact_id, label, display, value, sql)
        return "{" + fact_id + "}"

    def __getitem__(self, fact_id: str) -> Fact:
        return self._facts[fact_id]

    def __contains__(self, fact_id: object) -> bool:
        return fact_id in self._facts

    def __iter__(self) -> Iterator[Fact]:
        return iter(self._facts.values())

    def __len__(self) -> int:
        return len(self._facts)

    def to_prompt(self) -> str:
        """Fact table for the prompt. The model sees ids, labels and display values."""
        lines = ["id | fact | value"]
        lines += [f"{f.id} | {f.label} | {f.display}" for f in self]
        return "\n".join(lines)


PROMPT_RULES = (
    "Write numbers ONLY as placeholders from the fact table, e.g. {F1}. "
    "Never type a digit or a number word yourself (no 'two', 'three', 'half', 'double'). "
    "Do not add %, € or other units next to a placeholder: the value already has its unit. "
    "Name time periods, countries and customers with words or with placeholders."
)


def find_violations(text: str, facts: FactPack) -> list[str]:
    """Reasons `text` breaks the numbers rule. Empty list means it is safe to show."""
    problems: list[str] = []
    for fact_id in PLACEHOLDER_RE.findall(text):
        if fact_id not in facts:
            problems.append(f"unknown placeholder {{{fact_id}}}")
    if _UNIT_NEXT_TO_PLACEHOLDER_RE.search(text):
        problems.append("unit symbol next to a placeholder")
    stripped = PLACEHOLDER_RE.sub("", text)
    if digits := _DIGIT_RE.findall(stripped):
        problems.append(f"contains digits outside placeholders: {''.join(digits)[:20]}")
    if words := _NUMBER_WORDS_RE.findall(stripped):
        problems.append(f"contains number words: {', '.join(sorted({w.lower() for w in words}))}")
    return problems


class NumberRuleError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


def fill(text: str, facts: FactPack) -> str:
    """Replace placeholders with display values. Raises NumberRuleError if unsafe."""
    problems = find_violations(text, facts)
    if problems:
        raise NumberRuleError(problems)
    return PLACEHOLDER_RE.sub(lambda m: facts[m.group(1)].display, text)


def cited_facts(text: str, facts: FactPack) -> list[Fact]:
    """Facts referenced in `text`, in order of first use (for footnotes and 'Show SQL')."""
    seen: dict[str, Fact] = {}
    for fact_id in PLACEHOLDER_RE.findall(text):
        if fact_id in facts and fact_id not in seen:
            seen[fact_id] = facts[fact_id]
    return list(seen.values())
