from __future__ import annotations

from pathlib import Path

from radar.ingest.contract import TABLES, contract_markdown
from radar.ingest.validate import Issue, ValidationReport, validate_csv_dir

from conftest import edit_csv, set_value


def checks(report: ValidationReport, severity: str = "error") -> set[tuple[str, str | None, str]]:
    return {(i.table, i.column, i.check) for i in report.issues if i.severity == severity}


def only_issue(report: ValidationReport) -> Issue:
    assert len(report.issues) == 1, [i.as_text() for i in report.issues]
    return report.issues[0]


def test_mini_fixture_is_clean(mini_dir: Path):
    report = validate_csv_dir(mini_dir)
    assert report.ok
    assert report.issues == []
    assert report.row_counts == {
        "customers": 3,
        "orders": 4,
        "sales": 4,
        "plan": 4,
        "quotes": 3,
        "signals": 2,
    }


def test_missing_file(mini_dir: Path):
    (mini_dir / "plan.csv").unlink()
    report = validate_csv_dir(mini_dir)
    assert not report.ok
    assert checks(report) == {("plan", None, "file")}


def test_missing_column_blocks_table(mini_dir: Path):
    path = mini_dir / "orders.csv"
    header = path.read_text(encoding="utf-8").splitlines()[0].split(",")
    edit_csv(path, lambda rows: rows, fields=[h for h in header if h != "unit_cost"])
    issue = only_issue(validate_csv_dir(mini_dir))
    assert (issue.table, issue.check) == ("orders", "columns")
    assert "unit_cost" in issue.message


def test_extra_column_is_only_a_warning(mini_dir: Path):
    path = mini_dir / "customers.csv"
    header = path.read_text(encoding="utf-8").splitlines()[0].split(",")

    def add_col(rows):
        for r in rows:
            r["crm_owner"] = "x"
        return rows

    edit_csv(path, add_col, fields=[*header, "crm_owner"])
    report = validate_csv_dir(mini_dir)
    assert report.ok
    assert checks(report, "warning") == {("customers", None, "columns")}


def test_header_case_and_spaces_are_tolerated(mini_dir: Path):
    path = mini_dir / "plan.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[0] = " Month , COUNTRY,Product_Line , plan_value"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert validate_csv_dir(mini_dir).issues == []


def test_semicolon_delimiter_is_detected(mini_dir: Path):
    path = mini_dir / "plan.csv"
    path.write_text(path.read_text(encoding="utf-8").replace(",", ";"), encoding="utf-8")
    assert validate_csv_dir(mini_dir).issues == []


def test_bad_date_format(mini_dir: Path):
    edit_csv(mini_dir / "orders.csv", set_value("date", "05/10/2026"))
    issue = only_issue(validate_csv_dir(mini_dir))
    assert (issue.table, issue.column, issue.check) == ("orders", "date", "type")
    assert issue.examples == ("05/10/2026",)


def test_value_not_in_allowed_list(mini_dir: Path):
    edit_csv(mini_dir / "customers.csv", set_value("country", "GB", 2))
    report = validate_csv_dir(mini_dir)
    assert ("customers", "country", "allowed") in checks(report)


def test_negative_value(mini_dir: Path):
    edit_csv(mini_dir / "plan.csv", set_value("plan_value", "-5"))
    assert checks(validate_csv_dir(mini_dir)) == {("plan", "plan_value", "min")}


def test_month_must_be_first_day(mini_dir: Path):
    edit_csv(mini_dir / "plan.csv", set_value("month", "2026-10-15"))
    assert checks(validate_csv_dir(mini_dir)) == {("plan", "month", "month_start")}


def test_blank_required_value(mini_dir: Path):
    edit_csv(mini_dir / "orders.csv", set_value("salesperson_id", "  "))
    assert checks(validate_csv_dir(mini_dir)) == {("orders", "salesperson_id", "nulls")}


def test_duplicate_primary_key(mini_dir: Path):
    edit_csv(mini_dir / "quotes.csv", set_value("quote_id", "Q000001", 1))
    issue = only_issue(validate_csv_dir(mini_dir))
    assert (issue.table, issue.check, issue.examples) == ("quotes", "primary_key", ("Q000001",))


def test_unknown_customer(mini_dir: Path):
    edit_csv(mini_dir / "quotes.csv", set_value("customer_id", "C9999"))
    report = validate_csv_dir(mini_dir)
    assert ("quotes", "customer_id", "foreign_key") in checks(report)


def test_country_must_match_customer(mini_dir: Path):
    edit_csv(mini_dir / "orders.csv", set_value("country", "DE"))
    assert checks(validate_csv_dir(mini_dir)) == {("orders", "country", "matches_customer")}


def test_business_unit_must_match_product_line(mini_dir: Path):
    edit_csv(mini_dir / "sales.csv", set_value("business_unit", "Field Devices"))
    assert checks(validate_csv_dir(mini_dir)) == {
        ("sales", "business_unit", "matches_product_line")
    }


def test_signal_needs_customer_or_industry(mini_dir: Path):
    edit_csv(mini_dir / "signals.csv", set_value("industry", "", 1))
    assert checks(validate_csv_dir(mini_dir)) == {("signals", None, "has_subject")}


def test_value_math_and_loss_reason_are_warnings(mini_dir: Path):
    edit_csv(mini_dir / "orders.csv", set_value("value", "999999"))
    edit_csv(mini_dir / "quotes.csv", set_value("loss_reason", "", 1))
    report = validate_csv_dir(mini_dir)
    assert report.ok
    assert checks(report, "warning") == {
        ("orders", "value", "value_math"),
        ("quotes", "loss_reason", "loss_reason"),
    }


def test_empty_table_is_an_error(mini_dir: Path):
    path = mini_dir / "plan.csv"
    path.write_text(path.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
    report = validate_csv_dir(mini_dir)
    assert ("plan", None, "rows") in checks(report)


def test_contract_markdown_covers_every_table():
    md = contract_markdown()
    for t in TABLES:
        assert f"`{t.file_name}`" in md
        for c in t.columns:
            assert f"`{c.name}`" in md
