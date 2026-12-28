"""Domain model for tally: the ``Expense`` record and its validation rules.

All validation lives here so that every entry point (the CLI, the JSON store)
enforces the same rules and reports problems with ``ValidationError``.
"""

from __future__ import annotations

import calendar
import datetime as dt
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final

CENT: Final = Decimal("0.01")
MAX_AMOUNT: Final = Decimal("1000000000")
MAX_CATEGORY_LENGTH: Final = 40
MAX_NOTE_LENGTH: Final = 200

_CATEGORY_RE: Final = re.compile(r"[a-z0-9][a-z0-9 _-]*")
_DATE_RE: Final = re.compile(r"\d{4}-\d{2}-\d{2}")
_MONTH_RE: Final = re.compile(r"(\d{4})-(\d{2})")

_REQUIRED_KEYS: Final = ("id", "date", "amount", "category")

FREQUENCIES: Final = ("monthly", "weekly")

IMPORT_HEADER: Final = ("date", "amount", "category")
IMPORT_HEADER_WITH_NOTE: Final = ("date", "amount", "category", "note")


class ValidationError(ValueError):
    """Raised when expense data does not satisfy the model's rules."""


def parse_amount(value: str | int | Decimal) -> Decimal:
    """Convert user input to a ``Decimal``.

    Floats are rejected on purpose: they cannot represent money exactly.
    Strings may carry surrounding whitespace but not thousands separators.
    """
    if isinstance(value, bool) or not isinstance(value, str | int | Decimal):
        raise ValidationError(f"amount must be a string, int or Decimal, not {value!r}")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValidationError("amount must not be empty")
        try:
            return Decimal(text)
        except InvalidOperation:
            raise ValidationError(f"invalid amount: {value!r}") from None
    return Decimal(value)


def parse_date(text: str) -> dt.date:
    """Parse a strict ISO ``YYYY-MM-DD`` date."""
    candidate = text.strip()
    if not _DATE_RE.fullmatch(candidate):
        raise ValidationError(f"invalid date {text!r}: expected YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(candidate)
    except ValueError:
        raise ValidationError(f"invalid date {text!r}: no such day") from None


def parse_month(text: str) -> str:
    """Validate a ``YYYY-MM`` month key and return it normalised."""
    candidate = text.strip()
    match = _MONTH_RE.fullmatch(candidate)
    if match is None or not 1 <= int(match.group(2)) <= 12:
        raise ValidationError(f"invalid month {text!r}: expected YYYY-MM")
    return candidate


def normalise_category(text: str) -> str:
    """Lower-case and trim a category name, then validate it."""
    category = " ".join(text.split()).lower()
    if not category:
        raise ValidationError("category must not be empty")
    if len(category) > MAX_CATEGORY_LENGTH:
        raise ValidationError(
            f"category is longer than {MAX_CATEGORY_LENGTH} characters"
        )
    if not _CATEGORY_RE.fullmatch(category):
        raise ValidationError(
            f"invalid category {text!r}: use letters, digits, spaces, '_' or '-'"
        )
    return category


def normalise_amount(amount: Decimal) -> Decimal:
    """Validate an amount (positive, at most 2 decimals) and return it in cents."""
    if not amount.is_finite():
        raise ValidationError("amount must be a finite number")
    if amount <= 0:
        raise ValidationError("amount must be greater than zero")
    if amount >= MAX_AMOUNT:
        raise ValidationError(f"amount must be less than {MAX_AMOUNT}")
    cents = amount.quantize(CENT)
    if cents != amount:
        raise ValidationError("amount must have at most 2 decimal places")
    return cents


def _normalise_note(note: str) -> str:
    cleaned = note.strip()
    if "\n" in cleaned or "\r" in cleaned:
        raise ValidationError("note must be a single line")
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise ValidationError(f"note is longer than {MAX_NOTE_LENGTH} characters")
    return cleaned


@dataclass(frozen=True, slots=True)
class Expense:
    """One recorded expense.

    The constructor validates its input and normalises ``amount`` to exactly
    two decimal places, ``category`` to lower case and ``note`` to a trimmed
    single line.
    """

    id: int
    date: dt.date
    amount: Decimal
    category: str
    note: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int):
            raise ValidationError("id must be an integer")
        if self.id < 1:
            raise ValidationError("id must be a positive integer")
        if isinstance(self.date, dt.datetime) or not isinstance(self.date, dt.date):
            raise ValidationError("date must be a datetime.date")
        if not isinstance(self.amount, Decimal):
            raise ValidationError("amount must be a Decimal")
        if not isinstance(self.category, str):
            raise ValidationError("category must be a string")
        if not isinstance(self.note, str):
            raise ValidationError("note must be a string")
        object.__setattr__(self, "amount", normalise_amount(self.amount))
        object.__setattr__(self, "category", normalise_category(self.category))
        object.__setattr__(self, "note", _normalise_note(self.note))

    @property
    def month(self) -> str:
        """The ``YYYY-MM`` key this expense belongs to."""
        return f"{self.date.year:04d}-{self.date.month:02d}"

    def to_dict(self) -> dict[str, str | int]:
        """Serialise to JSON-compatible primitives (amount stays a string)."""
        return {
            "id": self.id,
            "date": self.date.isoformat(),
            "amount": str(self.amount),
            "category": self.category,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Expense:
        """Build an ``Expense`` from ``to_dict`` output, validating every field."""
        missing = [key for key in _REQUIRED_KEYS if key not in data]
        if missing:
            raise ValidationError(f"missing field(s): {', '.join(missing)}")
        expense_id = data["id"]
        raw_date = data["date"]
        raw_amount = data["amount"]
        category = data["category"]
        note = data.get("note", "")
        if isinstance(expense_id, bool) or not isinstance(expense_id, int):
            raise ValidationError("id must be an integer")
        if not isinstance(raw_date, str):
            raise ValidationError("date must be a string")
        if not isinstance(raw_amount, str):
            raise ValidationError("amount must be stored as a string")
        if not isinstance(category, str):
            raise ValidationError("category must be a string")
        if not isinstance(note, str):
            raise ValidationError("note must be a string")
        return cls(
            id=expense_id,
            date=parse_date(raw_date),
            amount=parse_amount(raw_amount),
            category=category,
            note=note,
        )


def _clamped_day(year: int, month: int, day: int) -> dt.date:
    """``day`` of the month, moved to the month's last day if it is too large."""
    last = calendar.monthrange(year, month)[1]
    return dt.date(year, month, min(day, last))


def occurrence_dates(every: str, start: dt.date, through: dt.date) -> list[dt.date]:
    """Dates of a recurrence from ``start`` up to and including ``through``.

    Weekly rules repeat every 7 days. Monthly rules fall on ``start.day`` of each
    month; in a shorter month the day moves to the month's last day, while the
    anchor stays ``start.day`` (31 Jan, 28 Feb, 31 Mar). Empty if ``through`` is
    before ``start``.
    """
    dates: list[dt.date] = []
    if every == "weekly":
        current = start
        step = dt.timedelta(days=7)
        while current <= through:
            dates.append(current)
            try:
                current += step
            except OverflowError:
                break
        return dates
    if every != "monthly":
        raise ValidationError(f"invalid frequency {every!r}")
    index = start.year * 12 + start.month - 1
    while True:
        year, month = divmod(index, 12)
        if year > dt.MAXYEAR:
            break
        current = _clamped_day(year, month + 1, start.day)
        if current > through:
            break
        dates.append(current)
        index += 1
    return dates


@dataclass(frozen=True, slots=True)
class RecurringRule:
    """One recurring-expense rule.

    The constructor validates its input with the same rules as ``Expense`` and
    normalises ``amount`` to two decimals, ``category`` to lower case and
    ``note`` to a trimmed single line. ``end`` is optional and may not be
    before ``start``.
    """

    id: int
    category: str
    amount: Decimal
    every: str
    start: dt.date
    end: dt.date | None = None
    note: str = ""
    applied_through: dt.date | None = None

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int):
            raise ValidationError("id must be an integer")
        if self.id < 1:
            raise ValidationError("id must be a positive integer")
        if not isinstance(self.category, str):
            raise ValidationError("category must be a string")
        if not isinstance(self.amount, Decimal):
            raise ValidationError("amount must be a Decimal")
        if self.every not in FREQUENCIES:
            raise ValidationError(
                f"invalid frequency {self.every!r}: expected one of "
                f"{', '.join(FREQUENCIES)}"
            )
        if isinstance(self.start, dt.datetime) or not isinstance(self.start, dt.date):
            raise ValidationError("start must be a datetime.date")
        if self.end is not None and (
            isinstance(self.end, dt.datetime) or not isinstance(self.end, dt.date)
        ):
            raise ValidationError("end must be a datetime.date")
        if self.applied_through is not None and (
            isinstance(self.applied_through, dt.datetime)
            or not isinstance(self.applied_through, dt.date)
        ):
            raise ValidationError("applied_through must be a datetime.date")
        if not isinstance(self.note, str):
            raise ValidationError("note must be a string")
        if self.end is not None and self.end < self.start:
            raise ValidationError(
                f"end date {self.end.isoformat()} is before "
                f"start date {self.start.isoformat()}"
            )
        object.__setattr__(self, "amount", normalise_amount(self.amount))
        object.__setattr__(self, "category", normalise_category(self.category))
        object.__setattr__(self, "note", _normalise_note(self.note))

    def to_dict(self) -> dict[str, str | int]:
        """Serialise to JSON-compatible primitives (``end`` only if set)."""
        data: dict[str, str | int] = {
            "id": self.id,
            "category": self.category,
            "amount": str(self.amount),
            "every": self.every,
            "start": self.start.isoformat(),
        }
        if self.end is not None:
            data["end"] = self.end.isoformat()
        data["note"] = self.note
        if self.applied_through is not None:
            data["applied_through"] = self.applied_through.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> RecurringRule:
        """Build a rule from ``to_dict`` output, validating every field."""
        required = ("id", "category", "amount", "every", "start")
        missing = [key for key in required if key not in data]
        if missing:
            raise ValidationError(f"missing field(s): {', '.join(missing)}")
        rule_id = data["id"]
        category = data["category"]
        raw_amount = data["amount"]
        every = data["every"]
        raw_start = data["start"]
        raw_end = data.get("end")
        raw_through = data.get("applied_through")
        note = data.get("note", "")
        if isinstance(rule_id, bool) or not isinstance(rule_id, int):
            raise ValidationError("id must be an integer")
        if not isinstance(category, str):
            raise ValidationError("category must be a string")
        if not isinstance(raw_amount, str):
            raise ValidationError("amount must be stored as a string")
        if not isinstance(every, str):
            raise ValidationError("every must be a string")
        if not isinstance(raw_start, str):
            raise ValidationError("start must be a string")
        if raw_end is not None and not isinstance(raw_end, str):
            raise ValidationError("end must be a string")
        if raw_through is not None and not isinstance(raw_through, str):
            raise ValidationError("applied_through must be a string")
        if not isinstance(note, str):
            raise ValidationError("note must be a string")
        return cls(
            id=rule_id,
            category=category,
            amount=parse_amount(raw_amount),
            every=every,
            start=parse_date(raw_start),
            end=None if raw_end is None else parse_date(raw_end),
            note=note,
            applied_through=(None if raw_through is None else parse_date(raw_through)),
        )

    def due_through(self, until: dt.date) -> dt.date:
        """The date a run for ``until`` applies through: never after ``end``."""
        return until if self.end is None else min(until, self.end)

    def occurrences(self, until: dt.date) -> list[dt.date]:
        """Occurrence dates from ``start`` through ``until``, never after ``end``."""
        return occurrence_dates(self.every, self.start, self.due_through(until))

    def pending(self, until: dt.date) -> list[dt.date]:
        """Occurrences up to ``until`` that lie after the watermark."""
        mark = self.applied_through
        return [d for d in self.occurrences(until) if mark is None or d > mark]


@dataclass(frozen=True, slots=True)
class ImportRow:
    """The fields of one expense to import, before an id is assigned."""

    date: dt.date
    amount: Decimal
    category: str
    note: str = ""


def parse_import_row(cells: Sequence[str], header: Sequence[str]) -> ImportRow:
    """Validate one CSV data row against ``header`` with the rules of ``tally add``.

    Raises ``ValidationError`` describing the first problem found.
    """
    if len(cells) != len(header):
        raise ValidationError(f"expected {len(header)} cells, found {len(cells)}")
    values = dict(zip(header, cells, strict=True))
    return ImportRow(
        date=parse_date(values["date"]),
        amount=normalise_amount(parse_amount(values["amount"])),
        category=normalise_category(values["category"]),
        note=_normalise_note(values.get("note", "")),
    )
