"""Reports over a list of expenses: totals and plain-text tables."""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Final, Literal

from tally.models import Expense, RecurringRule

Align = Literal["l", "r"]

_PERCENT: Final = Decimal(100)
_TENTH: Final = Decimal("0.1")
_ZERO: Final = Decimal("0.00")


@dataclass(frozen=True, slots=True)
class Report:
    """Aggregated figures for a set of expenses.

    ``by_category`` is ordered by total descending (ties by name) and
    ``by_month`` chronologically, so the same input always renders the same way.
    ``by_month_category`` holds (month, category, total) rows ordered by month and
    then category.
    """

    count: int
    total: Decimal
    by_category: tuple[tuple[str, Decimal], ...]
    by_month: tuple[tuple[str, Decimal], ...]
    by_month_category: tuple[tuple[str, str, Decimal], ...] = ()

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


def totals_by_month_category(
    expenses: Iterable[Expense],
) -> dict[tuple[str, str], Decimal]:
    """Sum amounts per (``YYYY-MM`` month, category), ordered by month then category."""
    totals: defaultdict[tuple[str, str], Decimal] = defaultdict(lambda: _ZERO)
    for expense in expenses:
        totals[(expense.month, expense.category)] += expense.amount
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
        by_month_category=tuple(
            (m, c, total)
            for (m, c), total in totals_by_month_category(selected).items()
        ),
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


def describe_rule(rule: RecurringRule) -> str:
    """One-line description of a recurring rule."""
    text = (
        f"#{rule.id}: {rule.category} {format_amount(rule.amount)} {rule.every} "
        f"from {rule.start.isoformat()}"
    )
    if rule.end is not None:
        text += f" to {rule.end.isoformat()}"
    if rule.note:
        text += f" ({rule.note})"
    return text


def render_rules(rules: Sequence[RecurringRule]) -> str:
    """Render the recurring rules, or a fixed message when there are none."""
    if not rules:
        return "No recurring rules."
    rows = [
        [
            str(r.id),
            r.category,
            format_amount(r.amount),
            r.every,
            r.start.isoformat(),
            "" if r.end is None else r.end.isoformat(),
            r.note,
        ]
        for r in rules
    ]
    return render_table(
        ["ID", "Category", "Amount", "Every", "Start", "End", "Note"],
        rows,
        ["r", "l", "r", "l", "l", "l", "l"],
    )


def render_budgets(budgets: Mapping[str, Decimal]) -> str:
    """Render monthly budgets sorted by category, or a message when none are set."""
    if not budgets:
        return "No budgets set."
    rows = [[name, format_amount(budgets[name])] for name in sorted(budgets)]
    return render_table(["Category", "Monthly budget"], rows, ["l", "r"])


def render_budget_report(
    budgets: Mapping[str, Decimal],
    expenses: Iterable[Expense],
    *,
    month: str,
) -> str:
    """Render budget, spent and remaining per budgeted category for ``month``.

    Only categories that have a budget are listed; rows where the spending is
    above the budget are marked ``OVER``.
    """
    if not budgets:
        return "No budgets set."
    spent = totals_by_category(e for e in expenses if e.month == month)
    rows: list[list[str]] = []
    for name in sorted(budgets):
        budget = budgets[name]
        used = spent.get(name, _ZERO)
        rows.append(
            [
                name,
                format_amount(budget),
                format_amount(used),
                format_amount(budget - used),
                "OVER" if used > budget else "",
            ]
        )
    return render_table(
        ["Category", "Budget", "Spent", "Remaining", "Status"],
        rows,
        ["l", "r", "r", "r", "l"],
    )


def over_budget_warning(
    budgets: Mapping[str, Decimal],
    expenses: Iterable[Expense],
    *,
    category: str,
    month: str,
) -> str | None:
    """Warning line when ``category`` is over its budget in ``month``, else ``None``.

    Uses the same rule as the ``OVER`` mark: spent strictly greater than budget.
    """
    budget = budgets.get(category)
    if budget is None:
        return None
    spent = sum(
        (e.amount for e in expenses if e.category == category and e.month == month),
        _ZERO,
    )
    if spent <= budget:
        return None
    return (
        f"{category} is over its {month} budget: "
        f"spent {_plain_amount(spent)} of {_plain_amount(budget)} "
        f"(over by {_plain_amount(spent - budget)})"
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


def _plain_amount(amount: Decimal) -> str:
    """Two-decimal string without thousands separators, e.g. ``"1234.50"``."""
    return f"{amount:.2f}"


def render_json(report: Report) -> str:
    """Render ``report`` as one JSON document; amounts are 2-decimal strings."""
    document = {
        "count": report.count,
        "total": _plain_amount(report.total),
        "by_category": [
            {
                "category": name,
                "total": _plain_amount(total),
                "share": f"{report.share(total)}",
            }
            for name, total in report.by_category
        ],
        "by_month": [
            {"month": name, "total": _plain_amount(total)}
            for name, total in report.by_month
        ],
        "by_month_category": [
            {"month": month, "category": category, "total": _plain_amount(total)}
            for month, category, total in report.by_month_category
        ],
    }
    return json.dumps(document, indent=2)


CSV_HEADER: Final = ("section", "month", "category", "count", "total", "share")


def render_csv(report: Report) -> str:
    """Render ``report`` as CSV: one header, a total row, then breakdown rows.

    Rows are ``total``, ``category`` (with share), ``month`` and
    ``month_category``; cells that do not apply to a section are empty. Amounts
    are 2-decimal strings without thousands separators. There is no trailing
    newline, so the caller can print the result.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    writer.writerow(["total", "", "", report.count, _plain_amount(report.total), ""])
    for name, total in report.by_category:
        writer.writerow(
            ["category", "", name, "", _plain_amount(total), f"{report.share(total)}"]
        )
    for name, total in report.by_month:
        writer.writerow(["month", name, "", "", _plain_amount(total), ""])
    for month, category, total in report.by_month_category:
        writer.writerow(
            ["month_category", month, category, "", _plain_amount(total), ""]
        )
    return buffer.getvalue().rstrip("\n")
