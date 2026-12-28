from __future__ import annotations

import csv
import io
import json
from decimal import Decimal

import pytest

from tally.report import (
    build_report,
    format_amount,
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


def test_render_json_mirrors_report() -> None:
    data = json.loads(render_json(build_report(SAMPLE)))
    assert data == {
        "count": 4,
        "total": "35.36",
        "by_category": [
            {"category": "rent", "total": "20.20", "share": "57.1"},
            {"category": "food", "total": "15.15", "share": "42.8"},
            {"category": "fun", "total": "0.01", "share": "0.0"},
        ],
        "by_month": [
            {"month": "2026-01", "total": "30.30"},
            {"month": "2026-02", "total": "5.06"},
        ],
    }


def test_render_json_has_no_thousands_separators_or_floats() -> None:
    report = build_report([make_expense(1, amount="1234.50")])
    text = render_json(report)
    data = json.loads(text, parse_float=lambda s: pytest.fail("float in JSON"))
    assert data["total"] == "1234.50"
    assert data["by_category"][0]["share"] == "100.0"


def test_render_json_empty() -> None:
    assert json.loads(render_json(build_report([]))) == {
        "count": 0,
        "total": "0.00",
        "by_category": [],
        "by_month": [],
    }


def test_render_csv_rows() -> None:
    rows = list(csv.reader(io.StringIO(render_csv(build_report(SAMPLE)))))
    assert rows == [
        ["section", "name", "total", "share"],
        ["category", "rent", "20.20", "57.1"],
        ["category", "food", "15.15", "42.8"],
        ["category", "fun", "0.01", "0.0"],
        ["month", "2026-01", "30.30", ""],
        ["month", "2026-02", "5.06", ""],
    ]


def test_render_csv_single_category_and_empty() -> None:
    report = build_report([make_expense(1, amount="1234.50", category="eating out")])
    assert render_csv(report).splitlines()[1] == "category,eating out,1234.50,100.0"
    assert render_csv(build_report([])) == "section,name,total,share"
