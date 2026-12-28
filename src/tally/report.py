"""Reports over a list of expenses: totals and plain-text tables."""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Final, Literal

from tally.models import Expense

Align = Literal["l", "r"]

_PERCENT: Final = Decimal(100)
_TENTH: Final = Decimal("0.1")
_ZERO: Final = Decimal("0.00")


@dataclass(frozen=True, slots=True)
class Report:
    """Aggregated figures for a set of expenses.

    ``by_category`` is ordered by total descending (ties by name) and
    ``by_month`` chronologically, so the same input always renders the same way.
    """

    count: int
    total: Decimal
    by_category: tuple[tuple[str, Decimal], ...]
    by_month: tuple[tuple[str, Decimal], ...]

    def share(self, amount: Decimal) -> Decimal:
        """``amount`` as a percentage of the grand total, rounded to 0.1."""
        if self.total == 0:
            return Decimal("0.0")
        return (amount * _PERCENT / self.total).quantize(_TENTH, rounding=ROUND_HALF_UP)


def totals_by_category(expenses: Iterable[Expense]) -> dict[str, Decimal]:
    """Sum amounts per category, largest first."""
    totals: defaultdict[str, Decimal] = defaultdict(lambda: _ZERO)
    for expense in expenses:
        totals[expense.category] += expense.amount
    ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    return dict(ordered)


def totals_by_month(expenses: Iterable[Expense]) -> dict[str, Decimal]:
    """Sum amounts per ``YYYY-MM`` month, oldest first."""
    totals: defaultdict[str, Decimal] = defaultdict(lambda: _ZERO)
    for expense in expenses:
        totals[expense.month] += expense.amount
    return dict(sorted(totals.items()))


def build_report(expenses: Iterable[Expense], *, month: str | None = None) -> Report:
    """Aggregate ``expenses``, optionally limited to one ``YYYY-MM`` month."""
    selected = [e for e in expenses if month is None or e.month == month]
    by_category = totals_by_category(selected)
    by_month = totals_by_month(selected)
    return Report(
        count=len(selected),
        total=sum((e.amount for e in selected), _ZERO),
        by_category=tuple(by_category.items()),
        by_month=tuple(by_month.items()),
    )


def format_amount(amount: Decimal) -> str:
    """Format money with thousands separators and two decimals."""
    return f"{amount:,.2f}"


def render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    aligns: Sequence[Align] | None = None,
) -> str:
    """Render rows as an aligned plain-text table with a dashed header rule."""
    columns = len(headers)
    if any(len(row) != columns for row in rows):
        raise ValueError("every row must have one cell per header")
    alignment: Sequence[Align] = aligns if aligns is not None else ["l"] * columns
    if len(alignment) != columns:
        raise ValueError("aligns must have one entry per header")
    widths = [
        max(len(headers[i]), *(len(row[i]) for row in rows))
        if rows
        else len(headers[i])
        for i in range(columns)
    ]

    def line(cells: Sequence[str]) -> str:
        parts = [
            cell.rjust(width) if align == "r" else cell.ljust(width)
            for cell, width, align in zip(cells, widths, alignment, strict=True)
        ]
        return "  ".join(parts).rstrip()

    rule = "  ".join("-" * width for width in widths)
    return "\n".join([line(headers), rule, *(line(row) for row in rows)])


def render_expenses(expenses: Sequence[Expense]) -> str:
    """Render an expense listing, or a friendly message when it is empty."""
    if not expenses:
        return "No expenses found."
    rows = [
        [
            str(e.id),
            e.date.isoformat(),
            format_amount(e.amount),
            e.category,
            e.note,
        ]
        for e in expenses
    ]
    return render_table(
        ["ID", "Date", "Amount", "Category", "Note"],
        rows,
        ["r", "l", "r", "l", "l"],
    )


def render_text(report: Report, *, month: str | None = None) -> str:
    """Render the full text report: a summary line and two breakdown tables."""
    scope = f" for {month}" if month else ""
    if report.count == 0:
        return f"No expenses to report{scope}."
    noun = "expense" if report.count == 1 else "expenses"
    summary = f"{report.count} {noun}{scope}, total {format_amount(report.total)}"
    category_rows = [
        [name, format_amount(total), f"{report.share(total)}%"]
        for name, total in report.by_category
    ]
    month_rows = [[name, format_amount(total)] for name, total in report.by_month]
    return "\n".join(
        [
            summary,
            "",
            "By category",
            render_table(
                ["Category", "Total", "Share"], category_rows, ["l", "r", "r"]
            ),
            "",
            "By month",
            render_table(["Month", "Total"], month_rows, ["l", "r"]),
        ]
    )


def plain_amount(amount: Decimal) -> str:
    """Format money for machine output: two decimals, no thousands separators."""
    return f"{amount:.2f}"


def render_json(report: Report) -> str:
    """Render the report as one JSON object; amounts are strings, never floats."""
    document = {
        "count": report.count,
        "total": plain_amount(report.total),
        "by_category": [
            {
                "category": name,
                "total": plain_amount(total),
                "share": str(report.share(total)),
            }
            for name, total in report.by_category
        ],
        "by_month": [
            {"month": name, "total": plain_amount(total)}
            for name, total in report.by_month
        ],
    }
    return json.dumps(document, indent=2)


def render_csv(report: Report) -> str:
    """Render the report as one CSV table: a header, then category and month rows.

    Month rows leave ``share`` empty. There is no grand-total row.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["section", "name", "total", "share"])
    for name, total in report.by_category:
        writer.writerow(["category", name, plain_amount(total), report.share(total)])
    for name, total in report.by_month:
        writer.writerow(["month", name, plain_amount(total), ""])
    return buffer.getvalue().removesuffix("\n")
