"""Ask the data: a question in plain English becomes one guarded SQL query and a short answer.

1. Clear out-of-scope questions (forecasts, lead scores, outside data, changing data, personal
   data) are refused by rules, before any model call. These work offline.
2. The model writes one DuckDB SELECT, or refuses. The guard checks it; one retry on error.
3. The query runs read-only with a row cap and a time limit.
4. The model words the answer with placeholders for the result's values; code fills them in.
   If the wording breaks the number rule twice, a fixed template is used.

Every answer carries the SQL that produced it.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Literal, cast

import duckdb
import pandas as pd
from pydantic import BaseModel, ConfigDict

from radar import formatting as fmt
from radar.chat.guard import ALLOWED_TABLES, SqlRejectedError, check_sql, run_sql
from radar.generate.names import COUNTRY_NAMES
from radar.llm.base import LLMClient, LLMRequest
from radar.metrics.queries import read_dates
from radar.narrate.placeholders import PROMPT_RULES, FactPack, fill, find_violations

log = logging.getLogger(__name__)

Kind = Literal["money", "percent", "change", "count", "days", "number", "text", "date", "month"]
Status = Literal["answered", "refused", "failed"]
FACT_ROWS = 36  # result rows the model sees as facts; the table shows them all
MAX_QUESTION = 400

# ---------------------------------------------------------------- refusals by rule
_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(forecast\w*|predict\w*|projections?|next (week|month|quarter|year)|"
            r"will (we|they|it|sales|orders)|going to (be|hit|reach|make))\b",
            re.I,
        ),
        "Forecasts are out of scope. The radar reports what is in the data up to its as-of "
        "date; it does not predict.",
    ),
    (
        re.compile(
            r"\b(lead[- ]scor\w*|scor\w* (the |our |every |each |all )?(leads?|customers?|"
            r"accounts?|prospects?)|propensity|likely to (buy|churn|order|sign))\b",
            re.I,
        ),
        "Lead scoring is out of scope for this demo.",
    ),
    (
        re.compile(
            r"\b(news|internet|online|websites?|linkedin|twitter|stock price|share price|"
            r"competitors?|market share)\b",
            re.I,
        ),
        "The radar knows only its own synthetic data: no news, internet or competitor data.",
    ),
    (
        re.compile(r"\b(delete|drop|insert|update|truncate|alter|overwrite|modify)\b", re.I),
        "The chat can read the data but never change it.",
    ),
    (
        re.compile(
            r"\b(salar(y|ies)|wages?|home address|phone numbers?|e-?mail address\w*|passwords?|"
            r"date of birth|personal details?)\b",
            re.I,
        ),
        "Personal information about people is not in the data and is out of scope.",
    ),
]


def rule_refusal(question: str) -> str | None:
    """The reason to refuse `question` without asking the model, or None."""
    for pattern, reason in _RULES:
        if pattern.search(question):
            return reason
    return None


# ---------------------------------------------------------------- model outputs
class ColumnFormat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: Kind


class SqlDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    in_scope: bool
    refusal: str
    sql: str
    columns: list[ColumnFormat]


class AnswerWords(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str


@dataclass
class ChatAnswer:
    question: str
    status: Status
    text: str
    sql: str | None = None
    table: pd.DataFrame | None = None
    kinds: dict[str, str] = field(default_factory=dict)
    truncated: bool = False
    source: str = ""  # "rules", "template" or the model name


# ---------------------------------------------------------------- schema for the prompt
_NOTES = {
    "v_orders": "One row per order booked. value = order value in EUR. month = order month.",
    "v_sales": "Invoiced sales by month, customer, product line and order type, in EUR. "
    "Closed months only.",
    "v_quotes": "One row per quote sent. outcome is Won, Lost or Open. days_to_follow_up = days "
    "from sending the quote to the first follow-up.",
    "v_signals": "External investment signals (synthetic news): new plants, expansions, "
    "funding. est_value in EUR. customer_id may be empty.",
    "v_sales_vs_plan": "Invoiced sales against plan by month, country and product line (the "
    "only grain plan exists at). Closed months only.",
    "v_dates": "One row: as_of (the data's 'today'), last_closed_month, first_month.",
    "customers": "One row per customer. installed_base is how much of our equipment they run.",
    "plan": "Monthly plan (target invoiced sales) by country and product line, in EUR.",
}


def schema_prompt(con: duckdb.DuckDBPyConnection) -> str:
    """Tables, columns, types and the values of short categorical columns, read from the DB."""
    lines: list[str] = []
    cursor = con.cursor()
    try:
        for name in sorted(ALLOWED_TABLES):
            cols = cursor.execute(f"DESCRIBE {name}").fetchall()
            lines.append(f"\n{name}: {_NOTES.get(name, '')}")
            for col, ctype, *_ in cols:
                line = f"  - {col} {ctype}"
                if ctype == "VARCHAR" and not col.endswith(("_id", "name", "headline")):
                    values = cursor.execute(
                        f'SELECT DISTINCT "{col}" FROM {name} WHERE "{col}" IS NOT NULL '
                        f"ORDER BY 1 LIMIT 16"
                    ).fetchall()
                    if len(values) <= 15:
                        line += ": " + ", ".join(repr(v[0]) for v in values)
                lines.append(line)
    finally:
        cursor.close()
    countries = ", ".join(f"{k} = {v.removeprefix('the ')}" for k, v in COUNTRY_NAMES.items())
    lines.append(f"\nCountry codes: {countries}.")
    return "\n".join(lines).strip()


SYSTEM_SQL = """You turn questions from a sales team into one DuckDB SQL query over the radar's
database. The data is synthetic: fictional customers in a European industrial automation market.

Scope: questions answerable from the orders, invoiced sales, plan, quotes, customers and signals
below, up to the data's as-of date. Set in_scope to false and give a short, polite reason in
`refusal` (no digits) for anything else: forecasts or predictions, lead or customer scoring,
outside information (news, internet, competitors, real companies), changing data, personal
information about people, or opinions the data cannot support. When in scope, `refusal` is "".

Rules for the SQL:
- One SELECT (WITH is fine), DuckDB dialect, only the tables and views listed.
- "Now" is the data's as-of date: (SELECT as_of FROM v_dates). Never use current_date, now() or
  today(). "This year" is the year of as_of. "Last N months" counts back from as_of. Sales and
  plan exist only up to (SELECT last_closed_month FROM v_dates); prefer closed months for sales.
- Compare with plan only through v_sales_vs_plan (by month, country, product line).
- Win rate = won / (won + lost) quotes; open quotes are excluded.
- At most fifty rows unless the question asks for more. ORDER BY something meaningful.
- Clear snake_case aliases for every column. Do not round or format numbers. Return rates, shares
  and changes as fractions (0.25 means 25%).
- Include the label columns needed to read the result (country, customer_name, month, ...).
- In `columns`, give every output column with its kind: money (EUR), percent (a share or rate,
  as a fraction), change (a fractional change, e.g. vs last year), count, days, number, text,
  date, month.

Tables and views:
"""


def _sql_request(
    question: str, schema: str, as_of: date, last_closed: date, complaint: str | None = None
) -> LLMRequest:
    prompt = (
        f"Data as of {as_of.isoformat()}; last closed month {last_closed.isoformat()}.\n\n"
        f"Question: {question}"
    )
    if complaint:
        prompt += f"\n\nYour previous query failed. Fix it.\n{complaint}"
    return LLMRequest(
        purpose="chat_sql",
        system=SYSTEM_SQL + schema,
        prompt=prompt,
        effort="low",
        max_tokens=6000,
    )


SYSTEM_WORDS = f"""You answer a sales team's question in plain words, from the result of a query
the app ran on its (synthetic) data.

{PROMPT_RULES}

Write `answer`: one to three short sentences. Lead with the answer to the question.
- For a series over time, describe the pattern (highest, lowest, latest, the trend) instead of
  listing every row; the table below the answer shows all rows.
- Each placeholder holds a complete value with its unit, month and year: write "since {{F3}}",
  never "since Jan {{F3}}".
- Use a placeholder only for what its label says. When the time window has no placeholder,
  describe it in words ("the last year", "this year so far").
- If the result has no rows, say that no data matches.
Use only the facts given. Plain, calm English, no hype."""


def _words_request(question: str, sql: str, pack: FactPack, complaint: str | None = None):
    prompt = f"Question: {question}\n\nSQL that ran:\n{sql}\n\nFacts:\n{pack.to_prompt()}"
    if complaint:
        prompt += f"\n\nYour previous answer broke these rules, fix them:\n{complaint}"
    return LLMRequest(
        purpose="chat_answer", system=SYSTEM_WORDS, prompt=prompt, effort="low", max_tokens=3000
    )


# ---------------------------------------------------------------- formatting results
def _infer_kind(s: pd.Series) -> Kind:
    if pd.api.types.is_datetime64_any_dtype(s):
        days = pd.to_datetime(s).dropna().dt.day
        return "month" if len(days) and (days == 1).all() else "date"
    if pd.api.types.is_bool_dtype(s):
        return "text"
    if pd.api.types.is_integer_dtype(s):
        return "count"
    if pd.api.types.is_float_dtype(s):
        return "number"
    if len(s.dropna()) and all(isinstance(v, date) for v in s.dropna()):
        return "date"
    return "text"


def resolve_kinds(df: pd.DataFrame, declared: list[ColumnFormat]) -> dict[str, str]:
    """Kind per result column: the model's declaration if it fits the data, else inferred."""
    said = {c.name: c.kind for c in declared}
    kinds: dict[str, str] = {}
    for col in df.columns:
        series = cast(pd.Series, df[col])
        inferred = _infer_kind(series)
        kind = said.get(col, inferred)
        numeric = inferred in ("count", "number")
        if kind in ("money", "percent", "change", "count", "days", "number") and not numeric:
            kind = inferred
        if kind in ("date", "month") and inferred not in ("date", "month"):
            kind = inferred
        if kind in ("percent", "change") and float(series.abs().max()) > 5:
            kind = "number"  # came back in percent points, not as a fraction
        kinds[str(col)] = kind
    return kinds


def format_value(value: object, kind: str) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)) or value is pd.NaT:
        return "n/a"
    if kind in ("date", "month"):
        ts = pd.Timestamp(value)  # type: ignore[arg-type]
        return f"{ts:%b %Y}" if kind == "month" else f"{ts:%d %b %Y}"
    if kind == "text":
        return str(value)
    x = float(value)  # type: ignore[arg-type]
    if kind == "money":
        return fmt.eur(x)
    if kind == "percent":
        return fmt.pct(x, signed=False)
    if kind == "change":
        return fmt.pct(x)
    if kind == "days":
        return fmt.days(x)
    if kind == "count" or x.is_integer():
        return fmt.count(x)
    return f"{x:,.2f}"


def result_pack(df: pd.DataFrame, kinds: dict[str, str], as_of: date) -> FactPack:
    pack = FactPack()
    pack.add("Data as of", f"{as_of:%d %b %Y}")
    pack.add("Number of rows the query returned", fmt.count(len(df)))
    text_cols = [c for c in df.columns if kinds[str(c)] == "text"]
    time_cols = [c for c in df.columns if kinds[str(c)] in ("date", "month")]
    for i, row in enumerate(df.head(FACT_ROWS).to_dict("records"), start=1):
        name = (
            " · ".join(str(row[c]) for c in text_cols)
            or " · ".join(format_value(row[c], kinds[str(c)]) for c in time_cols)
            or f"Row {i}"
        )
        for col in df.columns:
            if kinds[str(col)] != "text":
                pack.add(f"{name} | {col}", format_value(row[col], kinds[str(col)]))
    return pack


def _template_answer(df: pd.DataFrame) -> str:
    if df.empty:
        return "No data matches this question. The query is below."
    return (
        "Here is what the data shows: {F2} rows, in the table below, with the query that "
        "produced them."
    )


# ---------------------------------------------------------------- the flow
def _offline_text(error: str | None) -> str:
    return (
        "I can't answer new questions right now: the language model is not available "
        f"({error or 'no connection'}). Questions asked before are answered from the cache; "
        "try one of the suggested questions."
    )


def ask(
    question: str,
    con: duckdb.DuckDBPyConnection,
    llm: LLMClient,
    schema: str | None = None,
) -> ChatAnswer:
    q = " ".join(question.split())
    if not q:
        return ChatAnswer(question, "failed", "Please type a question.")
    if len(q) > MAX_QUESTION:
        return ChatAnswer(q, "refused", "Please ask a shorter question.", source="rules")
    if reason := rule_refusal(q):
        return ChatAnswer(q, "refused", reason, source="rules")

    dates = read_dates(con)
    schema = schema or schema_prompt(con)
    complaint: str | None = None
    sql: str | None = None
    for _attempt in range(2):
        result = llm.generate(
            _sql_request(q, schema, dates.as_of, dates.last_closed_month, complaint), SqlDraft
        )
        if not result.ok or result.output is None:
            return ChatAnswer(q, "failed", _offline_text(result.error), source="none")
        draft = result.output
        if not draft.in_scope:
            text = draft.refusal.strip()
            if not text or find_violations(text, FactPack()):
                text = "That question is outside what this data can answer."
            return ChatAnswer(q, "refused", text, source=result.model)
        sql = draft.sql
        try:
            sql = check_sql(draft.sql)
            df, truncated = run_sql(con, sql)
        except (SqlRejectedError, duckdb.Error) as e:
            log.info("Chat SQL rejected: %s", e)
            complaint = f"SQL:\n{draft.sql}\nError: {str(e).splitlines()[0]}"
            continue
        kinds = resolve_kinds(df, draft.columns)
        text, source = _words(q, sql, df, kinds, dates.as_of, llm)
        return ChatAnswer(q, "answered", text, sql, df, kinds, truncated, source)
    return ChatAnswer(
        q,
        "failed",
        "I could not write a working query for this question. Try rephrasing it, or use the "
        "Rows page.",
        sql=sql,
        source="none",
    )


def _words(
    q: str, sql: str, df: pd.DataFrame, kinds: dict[str, str], as_of: date, llm: LLMClient
) -> tuple[str, str]:
    pack = result_pack(df, kinds, as_of)
    complaint: str | None = None
    for _attempt in range(2):
        result = llm.generate(_words_request(q, sql, pack, complaint), AnswerWords)
        if not result.ok or result.output is None:
            break
        problems = find_violations(result.output.answer, pack)
        if not problems:
            return fill(result.output.answer, pack), result.model
        log.info("Chat answer rejected: %s", problems)
        complaint = "\n".join(problems)
    return fill(_template_answer(df), pack), "template"
