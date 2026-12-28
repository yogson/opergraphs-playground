from __future__ import annotations

import csv
import io
import json
from decimal import Decimal

import pytest

from tally.report import (
    Report,
    build_report,
    format_amount,
    over_budget_warning,
    render_csv,
    render_expenses,
    render_json,
    render_table,
    render_text,
    totals_by_category,
    totals_by_month,
)

from .conftest import make_expense

SAMPLE = [
    make_expense(1, "2026-01-05", "10.10", "food"),
    make_expense(2, "2026-01-20", "20.20", "rent"),
    make_expense(3, "2026-02-03", "5.05", "food"),
    make_expense(4, "2026-02-14", "0.01", "fun"),
]


def test_totals_by_category_are_exact_and_sorted() -> None:
    totals = totals_by_category(SAMPLE)
    assert list(totals.items()) == [
        ("rent", Decimal("20.20")),
        ("food", Decimal("15.15")),
        ("fun", Decimal("0.01")),
    ]


def test_category_ties_sort_by_name() -> None:
    expenses = [make_expense(1, category="b"), make_expense(2, category="a")]
    assert list(totals_by_category(expenses)) == ["a", "b"]
    drift = [make_expense(i, amount="0.10") for i in range(1, 4)]
    assert build_report(drift).total == Decimal("0.30")


def test_totals_by_month_are_chronological() -> None:
    expenses = [SAMPLE[2], SAMPLE[0], SAMPLE[1]]
    assert totals_by_month(expenses) == {
        "2026-01": Decimal("30.30"),
        "2026-02": Decimal("5.05"),
    }


def test_build_report_totals_and_count() -> None:
    report = build_report(SAMPLE)
    assert report.count == 4
    assert report.total == Decimal("35.36")
    assert sum(t for _, t in report.by_category) == report.total
    assert sum(t for _, t in report.by_month) == report.total


def test_build_report_month_filter() -> None:
    report = build_report(SAMPLE, month="2026-02")
    assert report.count == 2
    assert report.total == Decimal("5.06")
    assert [m for m, _ in report.by_month] == ["2026-02"]


def test_share_rounds_half_up_and_handles_empty() -> None:
    report = build_report(
        [make_expense(1, amount="1.00"), make_expense(2, amount="2.00")]
    )
    assert report.share(Decimal("1.00")) == Decimal("33.3")
    assert report.share(Decimal("2.00")) == Decimal("66.7")
    assert build_report([]).share(Decimal("0")) == Decimal("0.0")


def test_format_amount_and_table_alignment() -> None:
    assert format_amount(Decimal("1234567.5")) == "1,234,567.50"
    assert format_amount(Decimal("0.07")) == "0.07"
    table = render_table(
        ["Name", "Total"], [["a", "1.00"], ["bbb", "10.00"]], ["l", "r"]
    )
    assert table.splitlines() == [
        "Name  Total",
        "----  -----",
        "a      1.00",
        "bbb   10.00",
    ]


def test_render_table_validates_shape() -> None:
    with pytest.raises(ValueError, match="one cell"):
        render_table(["a", "b"], [["x"]])
    with pytest.raises(ValueError, match="aligns"):
        render_table(["a", "b"], [["x", "y"]], ["l"])


def test_render_text_full_report() -> None:
    text = render_text(build_report(SAMPLE))
    assert text.splitlines()[0] == "4 expenses, total 35.36"
    assert "By category" in text
    assert "By month" in text
    assert "rent" in text
    assert "57.1%" in text  # 20.20 / 35.36
    assert "2026-01" in text


def test_render_text_empty_and_single() -> None:
    assert render_text(build_report([])) == "No expenses to report."
    assert render_text(build_report([], month="2026-05"), month="2026-05") == (
        "No expenses to report for 2026-05."
    )
    assert render_text(build_report(SAMPLE[:1])).startswith("1 expense, total 10.10")


def test_render_expenses() -> None:
    assert render_expenses([]) == "No expenses found."
    lines = render_expenses([make_expense(12, note="hi")]).splitlines()
    assert lines[0].split() == ["ID", "Date", "Amount", "Category", "Note"]
    assert lines[2].split() == ["12", "2026-01-10", "10.00", "food", "hi"]


def test_render_budgets() -> None:
    from decimal import Decimal

    from tally.report import render_budgets

    assert render_budgets({}) == "No budgets set."
    text = render_budgets({"rent": Decimal("900.00"), "food": Decimal("5")})
    assert [line.split() for line in text.splitlines()[2:]] == [
        ["food", "5.00"],
        ["rent", "900.00"],
    ]


def test_render_budget_report_marks_only_overspent_rows() -> None:
    from decimal import Decimal

    from tally.report import render_budget_report

    expenses = [
        make_expense(1, date="2026-03-01", amount="50.00", category="food"),
        make_expense(2, date="2026-03-02", amount="50.01", category="rent"),
        make_expense(3, date="2026-04-02", amount="999.00", category="food"),
    ]
    budgets = {"rent": Decimal("50.00"), "food": Decimal("50.00")}
    lines = render_budget_report(budgets, expenses, month="2026-03").splitlines()
    assert [line.split() for line in lines[2:]] == [
        ["food", "50.00", "50.00", "0.00"],
        ["rent", "50.00", "50.01", "-0.01", "OVER"],
    ]


def test_month_category_breakdown_is_ordered_and_exact() -> None:
    expenses = [SAMPLE[3], SAMPLE[2], SAMPLE[1], SAMPLE[0], SAMPLE[0]]
    report = build_report(expenses)
    assert report.by_month_category == (
        ("2026-01", "food", Decimal("20.20")),
        ("2026-01", "rent", Decimal("20.20")),
        ("2026-02", "food", Decimal("5.05")),
        ("2026-02", "fun", Decimal("0.01")),
    )


def test_month_category_respects_month_filter() -> None:
    report = build_report(SAMPLE, month="2026-02")
    assert report.by_month_category == (
        ("2026-02", "food", Decimal("5.05")),
        ("2026-02", "fun", Decimal("0.01")),
    )
    assert build_report([]).by_month_category == ()


def test_render_json_contents_and_decimal_strings() -> None:
    expenses = [
        make_expense(1, "2026-01-05", "1000.00", "food"),
        make_expense(2, "2026-01-06", "234.50", "food"),
        make_expense(3, "2026-02-01", "1234.50", "rent"),
    ]
    doc = json.loads(render_json(build_report(expenses)))
    assert doc["count"] == 3
    assert doc["total"] == "2469.00"
    assert doc["by_category"] == [
        {"category": "food", "total": "1234.50", "share": "50.0"},
        {"category": "rent", "total": "1234.50", "share": "50.0"},
    ]
    assert doc["by_month"] == [
        {"month": "2026-01", "total": "1234.50"},
        {"month": "2026-02", "total": "1234.50"},
    ]
    assert doc["by_month_category"] == [
        {"month": "2026-01", "category": "food", "total": "1234.50"},
        {"month": "2026-02", "category": "rent", "total": "1234.50"},
    ]


def test_render_json_empty_report() -> None:
    assert json.loads(render_json(build_report([]))) == {
        "count": 0,
        "total": "0.00",
        "by_category": [],
        "by_month": [],
        "by_month_category": [],
    }


def _parse_csv(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def test_render_csv_rows_and_decimal_strings() -> None:
    expenses = [
        make_expense(1, "2026-01-05", "1000.00", "food"),
        make_expense(2, "2026-01-06", "234.50", "food"),
        make_expense(3, "2026-02-01", "1234.50", "rent"),
    ]
    rows = _parse_csv(render_csv(build_report(expenses)))
    assert rows == [
        ["section", "month", "category", "count", "total", "share"],
        ["total", "", "", "3", "2469.00", ""],
        ["category", "", "food", "", "1234.50", "50.0"],
        ["category", "", "rent", "", "1234.50", "50.0"],
        ["month", "2026-01", "", "", "1234.50", ""],
        ["month", "2026-02", "", "", "1234.50", ""],
        ["month_category", "2026-01", "food", "", "1234.50", ""],
        ["month_category", "2026-02", "rent", "", "1234.50", ""],
    ]


def test_render_csv_escapes_special_characters() -> None:
    # Validation forbids such categories; build the report directly to check
    # that the writer still escapes them.
    name = 'a,"b"'
    report = Report(
        count=1,
        total=Decimal("5.00"),
        by_category=((name, Decimal("5.00")),),
        by_month=(("2026-01", Decimal("5.00")),),
        by_month_category=(("2026-01", name, Decimal("5.00")),),
    )
    text = render_csv(report)
    assert not text.endswith("\n")
    rows = _parse_csv(text)
    assert rows[2][2] == name
    assert rows[-1][2] == name


def test_render_csv_empty_report() -> None:
    assert _parse_csv(render_csv(build_report([]))) == [
        ["section", "month", "category", "count", "total", "share"],
        ["total", "", "", "0", "0.00", ""],
    ]


def test_over_budget_warning_over_equal_under_and_unbudgeted() -> None:
    budgets = {"food": Decimal("250")}
    expenses = [
        make_expense(1, "2026-12-01", "250.00", "food"),
        make_expense(2, "2026-12-05", "10.00", "food"),
        make_expense(3, "2026-11-05", "500.00", "food"),
        make_expense(4, "2026-12-05", "900.00", "rent"),
    ]
    assert over_budget_warning(budgets, expenses, category="food", month="2026-12") == (
        "food is over its 2026-12 budget: spent 260.00 of 250.00 (over by 10.00)"
    )
    assert (
        over_budget_warning(budgets, expenses[:1], category="food", month="2026-12")
        is None
    )
    assert (
        over_budget_warning(budgets, expenses[:0], category="food", month="2026-12")
        is None
    )
    assert (
        over_budget_warning(budgets, expenses, category="rent", month="2026-12") is None
    )
    assert (
        over_budget_warning(budgets, expenses, category="food", month="2026-10") is None
    )


def test_over_budget_warning_has_no_thousands_separators() -> None:
    warning = over_budget_warning(
        {"rent": Decimal("1000")},
        [make_expense(1, "2026-12-01", "1234.50", "rent")],
        category="rent",
        month="2026-12",
    )
    assert warning == (
        "rent is over its 2026-12 budget: spent 1234.50 of 1000.00 (over by 234.50)"
    )
