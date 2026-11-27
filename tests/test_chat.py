"""Ask the data: SQL guard, refusals, the ask flow with a fake model, and the eval set."""

from __future__ import annotations

import pandas as pd
import pytest

from radar.chat import SqlRejectedError, ask, check_sql, rule_refusal, run_sql
from radar.chat.ask import AnswerWords, ColumnFormat, SqlDraft, format_value, resolve_kinds
from radar.chat.evals import EvalItem, check, demo_questions, load_eval
from radar.config import get_settings
from radar.db import connect_read_only
from radar.llm.cache import CachedLLMClient, LLMCache
from test_brief import FakeLLM

from conftest import ROOT, Generated

EVAL = load_eval(ROOT / "config" / "chat_eval.yaml")
TOP_2025 = next(i.reference_sql for i in EVAL if i.question.startswith("Which country booked"))


@pytest.fixture(scope="module")
def con(generated: Generated):
    return connect_read_only(generated.db_path)


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "DELETE FROM v_orders",
        "SELECT 1; SELECT 2",
        "SELECT * FROM read_csv('secrets.csv')",
        "SELECT * FROM orders",
        "SELECT * FROM alerts",
        "SELECT * FROM main.v_orders",
        "SELECT current_date",
        "SELECT sum(value) FROM v_orders WHERE date > now() - INTERVAL 1 YEAR",
        "COPY (SELECT 1) TO 'out.csv'",
        "ATTACH 'other.duckdb'",
        "PRAGMA database_list",
        "SELECT getenv('HOME')",
        "not sql at all",
    ],
)
def test_guard_rejects(sql: str):
    with pytest.raises(SqlRejectedError):
        check_sql(sql)


def test_guard_allows_reads_and_ctes():
    sql = "WITH t AS (SELECT country, sum(value) AS v FROM v_orders GROUP BY 1) SELECT * FROM t;"
    assert check_sql(sql) == sql.rstrip(";")


def test_run_sql_caps_rows(con):
    df, truncated = run_sql(con, "SELECT * FROM v_orders", max_rows=10)
    assert len(df) == 10 and truncated


def test_at_least_three_out_of_scope_questions_refused_offline(con):
    offline = CachedLLMClient(None, LLMCache(get_settings().state_db), "offline", "none")
    refuse = [i for i in EVAL if i.expect == "refuse"]
    refused = [i for i in refuse if ask(i.question, con, offline).status == "refused"]
    assert len(refused) >= 3
    assert all(rule_refusal(i.question) is None for i in EVAL if i.expect == "answer")


def test_eval_references_pass_the_guard_and_return_rows(con):
    for item in EVAL:
        if item.reference_sql:
            df, _ = run_sql(con, check_sql(item.reference_sql))
            assert len(df), item.question
    assert len(demo_questions(ROOT / "config" / "chat_eval.yaml")) >= 3


SQL = "SELECT country, sum(value) AS orders FROM v_orders GROUP BY country ORDER BY orders DESC"
DRAFT = SqlDraft(
    in_scope=True,
    refusal="",
    sql=SQL,
    columns=[ColumnFormat(name="country", kind="text"), ColumnFormat(name="orders", kind="money")],
)


def test_answer_fills_numbers_and_keeps_its_sql(con):
    llm = FakeLLM(DRAFT, AnswerWords(answer="Germany leads with {F3} since {F1}."))
    a = ask("Which country books the most orders?", con, llm, schema="(schema)")
    assert a.status == "answered" and a.source == "fake-model"
    assert a.sql == SQL and a.table is not None and len(a.table) == 12
    top = a.table.iloc[0]
    assert format_value(top.orders, "money") in a.text and "{" not in a.text
    assert a.kinds == {"country": "text", "orders": "money"}


def test_broken_sql_is_retried_with_the_error(con):
    bad = DRAFT.model_copy(update={"sql": "SELECT nope FROM v_orders"})
    llm = FakeLLM(bad, DRAFT, AnswerWords(answer="Here is the list."))
    a = ask("Orders by country?", con, llm, schema="(schema)")
    assert a.status == "answered"
    assert "previous query failed" in llm.requests[1].prompt


def test_wording_with_digits_falls_back_to_template(con):
    bad = AnswerWords(answer="Germany has 12 percent more.")
    a = ask("Orders by country?", con, FakeLLM(DRAFT, bad, bad), schema="(schema)")
    assert a.status == "answered" and a.source == "template"
    assert "12 rows" in a.text


def test_model_refusal_and_offline_miss(con):
    no = SqlDraft(in_scope=False, refusal="That needs outside data.", sql="", columns=[])
    a = ask("Which real companies should we call?", con, FakeLLM(no), schema="(schema)")
    assert (a.status, a.text) == ("refused", "That needs outside data.")
    a = ask("Orders by country?", con, FakeLLM(), schema="(schema)")
    assert a.status == "failed" and "not available" in a.text


def test_kinds_follow_the_data():
    df = pd.DataFrame(
        {"month": pd.to_datetime(["2026-01-01", "2026-02-01"]), "rate": [0.2, 0.3], "n": [1, 2]}
    )
    declared = [ColumnFormat(name="rate", kind="percent"), ColumnFormat(name="month", kind="money")]
    assert resolve_kinds(df, declared) == {"month": "month", "rate": "percent", "n": "count"}
    assert format_value(0.25, "percent") == "25%"
    assert format_value(pd.Timestamp("2026-03-01"), "month") == "Mar 2026"


def test_eval_check_matches_reference_values(con):
    item = EvalItem(question="q", expect="answer", reference_sql=TOP_2025)
    year = DRAFT.model_copy(update={"sql": SQL.replace("GROUP", "WHERE year(date) = 2025 GROUP")})
    right = ask("Top country in 2025?", con, FakeLLM(year, AnswerWords(answer="Done.")), "(s)")
    assert check(item, right, con).passed
    all_years = ask("Top country?", con, FakeLLM(DRAFT, AnswerWords(answer="Done.")), "(s)")
    assert not check(item, all_years, con).passed
