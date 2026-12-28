from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal

import pytest

from tally.models import (
    MAX_CATEGORY_LENGTH,
    MAX_NOTE_LENGTH,
    Expense,
    ImportRow,
    RecurringRule,
    ValidationError,
    normalise_category,
    occurrence_dates,
    parse_amount,
    parse_date,
    parse_import_row,
    parse_month,
)

from .conftest import make_expense


def test_expense_normalises_fields() -> None:
    expense = Expense(
        id=1,
        date=dt.date(2026, 1, 5),
        amount=Decimal("5"),
        category="  Eating   OUT ",
        note="  lunch  ",
    )
    assert str(expense.amount) == "5.00"
    assert expense.category == "eating out"
    assert expense.note == "lunch"


def test_expense_is_frozen() -> None:
    expense = make_expense()
    with pytest.raises(dataclasses.FrozenInstanceError):
        expense.id = 2  # type: ignore[misc]


def test_month_property() -> None:
    assert make_expense(date="2026-07-31").month == "2026-07"


def test_expense_rejects_bad_amounts() -> None:
    for amount in ["0", "-1.00", "NaN", "Infinity", "1.005", "1e9"]:
        with pytest.raises(ValidationError):
            make_expense(amount=amount)


def test_expense_rejects_bad_categories() -> None:
    for category in ["", "   ", "-food", "fo/od", "x" * (MAX_CATEGORY_LENGTH + 1)]:
        with pytest.raises(ValidationError):
            make_expense(category=category)


def test_expense_rejects_bad_notes() -> None:
    with pytest.raises(ValidationError, match="single line"):
        make_expense(note="a\nb")
    with pytest.raises(ValidationError, match="longer"):
        make_expense(note="x" * (MAX_NOTE_LENGTH + 1))


def test_expense_rejects_bad_ids_and_types() -> None:
    for bad_id in (0, -3):
        with pytest.raises(ValidationError, match="positive"):
            make_expense(expense_id=bad_id)
    with pytest.raises(ValidationError, match="Decimal"):
        Expense(id=1, date=dt.date(2026, 1, 1), amount=1.5, category="x")  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match=r"datetime\.date"):
        Expense(
            id=1,
            date=dt.datetime(2026, 1, 1, 12, 0),
            amount=Decimal(1),
            category="x",
        )


def test_dict_round_trip() -> None:
    expense = make_expense(amount="1234.50", note="rent share")
    data = expense.to_dict()
    assert data["amount"] == "1234.50"
    assert data["date"] == "2026-01-10"
    assert Expense.from_dict(data) == expense


def test_from_dict_rejects_malformed_data() -> None:
    mutations: list[dict[str, object]] = [
        {"amount": 12.5},
        {"id": "1"},
        {"date": "10/01/2026"},
        {"note": 5},
        {"category": None},
    ]
    for change in mutations:
        data: dict[str, object] = {**make_expense().to_dict(), **change}
        with pytest.raises(ValidationError):
            Expense.from_dict(data)
    incomplete: dict[str, object] = dict(make_expense().to_dict())
    del incomplete["amount"]
    with pytest.raises(ValidationError, match="missing"):
        Expense.from_dict(incomplete)


def test_parsers() -> None:
    assert parse_amount(" 12.5 ") == Decimal("12.5")
    assert parse_amount(7) == Decimal(7)
    for bad_amount in ("abc", "", 1.5, True):
        with pytest.raises(ValidationError):
            parse_amount(bad_amount)  # type: ignore[arg-type]
    assert parse_date("2026-02-28") == dt.date(2026, 2, 28)
    for bad_date in ("2026-02-30", "20260228", "2026-2-8", "yesterday"):
        with pytest.raises(ValidationError):
            parse_date(bad_date)
    assert parse_month("2026-12") == "2026-12"
    with pytest.raises(ValidationError):
        parse_month("2026-13")
    assert normalise_category("Food") == "food"


def test_parse_import_row_applies_the_add_rules() -> None:
    header = ("date", "amount", "category", "note")
    row = parse_import_row([" 2026-01-05", "12.5 ", " Food  Court", " lunch "], header)
    assert row == ImportRow(
        dt.date(2026, 1, 5), Decimal("12.50"), "food court", "lunch"
    )
    assert str(row.amount) == "12.50"


def test_parse_import_row_without_note_column() -> None:
    row = parse_import_row(["2026-01-05", "3", "fun"], ("date", "amount", "category"))
    assert row.note == ""


@pytest.mark.parametrize(
    ("cells", "message"),
    [
        (["", "1", "food", ""], "invalid date"),
        (["05.01.2026", "1", "food", ""], "invalid date"),
        (["2026-02-30", "1", "food", ""], "no such day"),
        (["2026-01-05", "abc", "food", ""], "invalid amount"),
        (["2026-01-05", "1,000.00", "food", ""], "invalid amount"),
        (["2026-01-05", "0", "food", ""], "greater than zero"),
        (["2026-01-05", "1.234", "food", ""], "at most 2 decimal"),
        (["2026-01-05", "1", "", ""], "category must not be empty"),
        (["2026-01-05", "1", "bad!", ""], "invalid category"),
        (["2026-01-05", "1", "food", "a\nb"], "single line"),
        (["2026-01-05", "1", "food", "x" * 201], "note is longer"),
        (["2026-01-05", "1", "food"], "expected 4 cells, found 3"),
        (["2026-01-05", "1", "food", "", ""], "expected 4 cells, found 5"),
        ([], "expected 4 cells, found 0"),
    ],
)
def test_parse_import_row_rejects_bad_rows(cells: list[str], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        parse_import_row(cells, ("date", "amount", "category", "note"))


# -- recurring rules -----------------------------------------------------------


def _rule(**overrides: object) -> RecurringRule:
    fields: dict[str, object] = {
        "id": 1,
        "category": " Rent ",
        "amount": Decimal("900"),
        "every": "monthly",
        "start": dt.date(2026, 1, 31),
        "end": None,
        "note": "  flat ",
    }
    fields.update(overrides)
    return RecurringRule(**fields)  # type: ignore[arg-type]


def test_rule_normalises_and_round_trips() -> None:
    rule = _rule(end=dt.date(2026, 12, 31))
    assert (rule.category, rule.amount, rule.note) == (
        "rent",
        Decimal("900.00"),
        "flat",
    )
    assert rule.to_dict() == {
        "id": 1,
        "category": "rent",
        "amount": "900.00",
        "every": "monthly",
        "start": "2026-01-31",
        "end": "2026-12-31",
        "note": "flat",
    }
    assert RecurringRule.from_dict(rule.to_dict()) == rule


def test_rule_without_end_omits_it_and_end_may_equal_start() -> None:
    assert "end" not in _rule().to_dict()
    assert _rule(end=dt.date(2026, 1, 31)).end == dt.date(2026, 1, 31)


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": 0},
        {"id": True},
        {"category": 5},
        {"category": "!!"},
        {"amount": 5},
        {"amount": Decimal("0")},
        {"amount": Decimal("1.234")},
        {"every": "daily"},
        {"start": "2026-01-01"},
        {"start": dt.datetime(2026, 1, 1)},
        {"end": "2026-01-01"},
        {"end": dt.date(2026, 1, 30)},
        {"note": 5},
        {"note": "a\nb"},
    ],
)
def test_rule_rejects_bad_fields(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _rule(**overrides)


def test_rule_end_before_start_message() -> None:
    with pytest.raises(ValidationError, match="before start date"):
        _rule(end=dt.date(2026, 1, 1))


@pytest.mark.parametrize(
    "data",
    [
        {},
        {
            "id": "1",
            "category": "a",
            "amount": "1.00",
            "every": "weekly",
            "start": "2026-01-01",
        },
        {
            "id": 1,
            "category": 1,
            "amount": "1.00",
            "every": "weekly",
            "start": "2026-01-01",
        },
        {
            "id": 1,
            "category": "a",
            "amount": 1,
            "every": "weekly",
            "start": "2026-01-01",
        },
        {"id": 1, "category": "a", "amount": "1.00", "every": 1, "start": "2026-01-01"},
        {"id": 1, "category": "a", "amount": "1.00", "every": "weekly", "start": 1},
        {
            "id": 1,
            "category": "a",
            "amount": "1.00",
            "every": "weekly",
            "start": "2026-01-01",
            "end": 1,
        },
        {
            "id": 1,
            "category": "a",
            "amount": "1.00",
            "every": "weekly",
            "start": "2026-01-01",
            "note": 1,
        },
        {"id": 1, "category": "a", "amount": "1.00", "every": "weekly", "start": "bad"},
    ],
)
def test_rule_from_dict_rejects_malformed(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RecurringRule.from_dict(data)


# -- occurrences ------------------------------------------------------------------


def _d(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


def test_monthly_clamps_to_last_day_but_keeps_anchor() -> None:
    got = occurrence_dates("monthly", _d("2026-01-31"), _d("2026-04-30"))
    assert got == [
        _d("2026-01-31"),
        _d("2026-02-28"),
        _d("2026-03-31"),
        _d("2026-04-30"),
    ]


def test_monthly_leap_year_february() -> None:
    got = occurrence_dates("monthly", _d("2028-01-30"), _d("2028-03-30"))
    assert got == [_d("2028-01-30"), _d("2028-02-29"), _d("2028-03-30")]
    got = occurrence_dates("monthly", _d("2027-01-30"), _d("2027-02-28"))
    assert got[-1] == _d("2027-02-28")


def test_monthly_crosses_year_end_and_includes_until() -> None:
    got = occurrence_dates("monthly", _d("2026-11-15"), _d("2027-01-15"))
    assert got == [_d("2026-11-15"), _d("2026-12-15"), _d("2027-01-15")]
    assert occurrence_dates("monthly", _d("2026-11-15"), _d("2027-01-14"))[-1] == _d(
        "2026-12-15"
    )


def test_weekly_every_seven_days() -> None:
    got = occurrence_dates("weekly", _d("2026-01-01"), _d("2026-01-22"))
    assert got == [
        _d("2026-01-01"),
        _d("2026-01-08"),
        _d("2026-01-15"),
        _d("2026-01-22"),
    ]


def test_start_after_until_gives_nothing() -> None:
    assert occurrence_dates("weekly", _d("2026-05-01"), _d("2026-04-30")) == []
    assert occurrence_dates("monthly", _d("2026-05-01"), _d("2026-04-30")) == []
    assert _rule(start=dt.date(2026, 5, 1)).occurrences(_d("2026-04-30")) == []


def test_end_before_until_stops_at_end() -> None:
    rule = _rule(start=dt.date(2026, 1, 31), end=dt.date(2026, 2, 28))
    assert rule.occurrences(_d("2026-12-31")) == [_d("2026-01-31"), _d("2026-02-28")]
    assert rule.due_through(_d("2026-12-31")) == _d("2026-02-28")
    assert rule.due_through(_d("2026-02-01")) == _d("2026-02-01")


def test_pending_skips_up_to_watermark() -> None:
    rule = _rule(start=dt.date(2026, 1, 31), applied_through=dt.date(2026, 2, 28))
    assert rule.pending(_d("2026-04-30")) == [_d("2026-03-31"), _d("2026-04-30")]
    assert rule.pending(_d("2026-02-01")) == []


def test_occurrences_stop_at_max_date() -> None:
    assert occurrence_dates("monthly", _d("9999-11-30"), dt.date.max) == [
        _d("9999-11-30"),
        _d("9999-12-30"),
    ]
    assert occurrence_dates("weekly", _d("9999-12-25"), dt.date.max) == [
        _d("9999-12-25")
    ]


def test_unknown_frequency_rejected_by_occurrence_dates() -> None:
    with pytest.raises(ValidationError):
        occurrence_dates("daily", _d("2026-01-01"), _d("2026-01-05"))


def test_watermark_round_trips_and_is_validated() -> None:
    rule = _rule(applied_through=dt.date(2026, 2, 28))
    assert rule.to_dict()["applied_through"] == "2026-02-28"
    assert RecurringRule.from_dict(rule.to_dict()) == rule
    assert "applied_through" not in _rule().to_dict()
    with pytest.raises(ValidationError):
        _rule(applied_through="2026-02-28")
    with pytest.raises(ValidationError):
        RecurringRule.from_dict({**_rule().to_dict(), "applied_through": 5})
