"""Command-line interface.

``tally add | list | remove | report | budget | recur``.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections.abc import Callable, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Final

from tally import __version__
from tally.models import (
    FREQUENCIES,
    ValidationError,
    normalise_category,
    parse_amount,
    parse_date,
    parse_month,
)
from tally.report import (
    build_report,
    describe_rule,
    format_amount,
    over_budget_warning,
    render_budget_report,
    render_budgets,
    render_csv,
    render_expenses,
    render_json,
    render_rules,
    render_text,
)
from tally.storage import (
    DB_ENV_VAR,
    ExpenseStore,
    StorageError,
    resolve_db_path,
    write_text_file,
)

PROG: Final = "tally"

REPORT_FORMATS: Final = ("text", "json", "csv")

Handler = Callable[[ExpenseStore, argparse.Namespace], str]


def today() -> dt.date:
    """Today's date; a separate function so tests can pin it."""
    return dt.date.today()


class ImportRejectedError(Exception):
    """An import found bad rows; ``report`` is the summary printed on stdout."""

    def __init__(self, report: str, bad_rows: int) -> None:
        super().__init__(f"import rejected: {bad_rows} bad row(s), nothing imported")
        self.report = report


# -- argument converters -------------------------------------------------------


def _amount_arg(text: str) -> Decimal:
    try:
        return parse_amount(text)
    except ValidationError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _date_arg(text: str) -> dt.date:
    try:
        return parse_date(text)
    except ValidationError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _month_arg(text: str) -> str:
    try:
        return parse_month(text)
    except ValidationError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _category_arg(text: str) -> str:
    try:
        return normalise_category(text)
    except ValidationError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or greater")
    return value


# -- parser --------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser with all sub-commands."""
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="A small command-line expense tracker.",
        epilog=f"The database path can also be set with the {DB_ENV_VAR} variable.",
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    parser.add_argument(
        "--db",
        metavar="PATH",
        help=f"JSON database file (default: ${DB_ENV_VAR} or the user data dir)",
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    add = commands.add_parser("add", help="record an expense")
    add.add_argument("amount", type=_amount_arg, help="amount, e.g. 12.50")
    add.add_argument("category", type=_category_arg, help="category, e.g. food")
    add.add_argument("--note", "-n", default="", help="free-text note")
    add.add_argument("--date", "-d", type=_date_arg, help="YYYY-MM-DD (default: today)")
    add.set_defaults(handler=_cmd_add)

    listing = commands.add_parser("list", help="list expenses")
    listing.add_argument(
        "--category", "-c", type=_category_arg, help="only this category"
    )
    listing.add_argument("--month", "-m", type=_month_arg, help="only this YYYY-MM")
    listing.add_argument(
        "--limit", "-l", type=_positive_int, help="show only the latest N expenses"
    )
    listing.set_defaults(handler=_cmd_list)

    remove = commands.add_parser("remove", help="delete an expense by id")
    remove.add_argument("id", type=_positive_int, help="id shown by 'tally list'")
    remove.set_defaults(handler=_cmd_remove)

    report = commands.add_parser("report", help="totals by category and month")
    report.add_argument("--month", "-m", type=_month_arg, help="only this YYYY-MM")
    report.add_argument(
        "--budgets",
        action="store_true",
        help="show budget, spent and remaining per budgeted category "
        "(current month unless --month is given)",
    )
    report.add_argument(
        "--format",
        choices=REPORT_FORMATS,
        default="text",
        help="output format (default: text); not allowed with --budgets unless text",
    )
    report.add_argument(
        "--output",
        metavar="PATH",
        type=Path,
        help="write the report to PATH (overwriting it) instead of stdout; "
        "not allowed with --budgets",
    )
    report.set_defaults(handler=_cmd_report)

    import_ = commands.add_parser(
        "import", help="add expenses from a CSV file (all or nothing)"
    )
    import_.add_argument(
        "path",
        metavar="PATH",
        type=Path,
        help="UTF-8 CSV with header date,amount,category[,note]",
    )
    import_.set_defaults(handler=_cmd_import)

    budget = commands.add_parser("budget", help="manage monthly budgets")
    budget_commands = budget.add_subparsers(
        dest="budget_command", metavar="ACTION", required=True
    )
    budget_set = budget_commands.add_parser(
        "set", help="set (or overwrite) the monthly budget of a category"
    )
    budget_set.add_argument("category", type=_category_arg, help="category, e.g. food")
    budget_set.add_argument("amount", type=_amount_arg, help="amount, e.g. 250.00")
    budget_set.set_defaults(handler=_cmd_budget_set)
    budget_list = budget_commands.add_parser("list", help="list monthly budgets")
    budget_list.set_defaults(handler=_cmd_budget_list)
    budget_report = budget_commands.add_parser(
        "report",
        help="budget, spent and remaining per budgeted category "
        "(alias of 'report --budgets')",
    )
    budget_report.add_argument(
        "--month",
        "-m",
        type=_month_arg,
        help="YYYY-MM (default: current month)",
    )
    budget_report.set_defaults(handler=_cmd_budget_report)

    recur = commands.add_parser("recur", help="manage recurring expense rules")
    recur_commands = recur.add_subparsers(
        dest="recur_command", metavar="ACTION", required=True
    )
    recur_add = recur_commands.add_parser("add", help="save a recurring rule")
    recur_add.add_argument("category", type=_category_arg, help="category, e.g. rent")
    recur_add.add_argument("amount", type=_amount_arg, help="amount, e.g. 900.00")
    recur_add.add_argument(
        "--every", required=True, choices=FREQUENCIES, help="monthly or weekly"
    )
    recur_add.add_argument(
        "--start", required=True, type=_date_arg, help="first date, YYYY-MM-DD"
    )
    recur_add.add_argument(
        "--end", type=_date_arg, help="last date, YYYY-MM-DD (default: none)"
    )
    recur_add.add_argument("--note", "-n", default="", help="free-text note")
    recur_add.set_defaults(handler=_cmd_recur_add)
    recur_list = recur_commands.add_parser("list", help="list recurring rules")
    recur_list.set_defaults(handler=_cmd_recur_list)
    recur_apply = recur_commands.add_parser(
        "apply", help="create the expenses that are due from the rules"
    )
    recur_apply.add_argument(
        "--until",
        type=_date_arg,
        help="create occurrences up to and including this date (default: today)",
    )
    recur_apply.set_defaults(handler=_cmd_recur_apply)
    recur_remove = recur_commands.add_parser(
        "remove", help="delete a rule by id (created expenses are kept)"
    )
    recur_remove.add_argument(
        "id", type=_positive_int, help="id shown by 'tally recur list'"
    )
    recur_remove.set_defaults(handler=_cmd_recur_remove)

    return parser


# -- command handlers -----------------------------------------------------------


def _describe(expense_id: int, date: dt.date, amount: Decimal, category: str) -> str:
    return f"#{expense_id}: {date.isoformat()} {format_amount(amount)} {category}"


def _cmd_add(store: ExpenseStore, args: argparse.Namespace) -> str:
    when: dt.date = args.date if args.date is not None else today()
    expense = store.add(
        date=when, amount=args.amount, category=args.category, note=args.note
    )
    warning = over_budget_warning(
        store.budgets(),
        store.load(),
        category=expense.category,
        month=expense.month,
    )
    if warning is not None:
        print(f"{PROG}: warning: {warning}", file=sys.stderr)
    return "Added " + _describe(
        expense.id, expense.date, expense.amount, expense.category
    )


def _cmd_list(store: ExpenseStore, args: argparse.Namespace) -> str:
    expenses = store.query(category=args.category, month=args.month)
    if args.limit is not None:
        expenses = expenses[-args.limit :]
    return render_expenses(expenses)


def _cmd_remove(store: ExpenseStore, args: argparse.Namespace) -> str:
    expense = store.remove(args.id)
    return "Removed " + _describe(
        expense.id, expense.date, expense.amount, expense.category
    )


def _budget_report(store: ExpenseStore, month: str | None) -> str:
    chosen = month if month is not None else f"{today():%Y-%m}"
    return render_budget_report(store.budgets(), store.load(), month=chosen)


def _cmd_report(store: ExpenseStore, args: argparse.Namespace) -> str:
    if args.budgets:
        return _budget_report(store, args.month)
    report = build_report(store.load(), month=args.month)
    if args.format == "json":
        return render_json(report)
    if args.format == "csv":
        return render_csv(report)
    return render_text(report, month=args.month)


def _cmd_import(store: ExpenseStore, args: argparse.Namespace) -> str:
    result = store.import_csv(args.path)
    lines = [f"Rows read: {result.rows_read}", f"Imported: {result.imported}"]
    if not result.errors:
        lines.append("Skipped: 0")
        return "\n".join(lines)
    lines.append(f"Nothing imported: {len(result.errors)} bad row(s)")
    lines.extend(f"row {error.row}: {error.reason}" for error in result.errors)
    raise ImportRejectedError("\n".join(lines), len(result.errors))


def _cmd_budget_set(store: ExpenseStore, args: argparse.Namespace) -> str:
    category, amount = store.set_budget(args.category, args.amount)
    return f"Set budget {category} {format_amount(amount)}"


def _cmd_budget_list(store: ExpenseStore, args: argparse.Namespace) -> str:
    return render_budgets(store.budgets())


def _cmd_budget_report(store: ExpenseStore, args: argparse.Namespace) -> str:
    return _budget_report(store, args.month)


def _cmd_recur_add(store: ExpenseStore, args: argparse.Namespace) -> str:
    rule = store.add_rule(
        category=args.category,
        amount=args.amount,
        every=args.every,
        start=args.start,
        end=args.end,
        note=args.note,
    )
    return "Added rule " + describe_rule(rule)


def _cmd_recur_list(store: ExpenseStore, args: argparse.Namespace) -> str:
    return render_rules(store.rules())


def _cmd_recur_remove(store: ExpenseStore, args: argparse.Namespace) -> str:
    return "Removed rule " + describe_rule(store.remove_rule(args.id))


def _cmd_recur_apply(store: ExpenseStore, args: argparse.Namespace) -> str:
    until: dt.date = args.until if args.until is not None else today()
    created = store.apply_rules(until)
    lines = [_describe(e.id, e.date, e.amount, e.category) for e in created]
    lines.append(f"Created: {len(created)}")
    if created:
        budgets = store.budgets()
        expenses = store.load()
        touched = sorted({(e.month, e.category) for e in created})
        for month, category in touched:
            warning = over_budget_warning(
                budgets, expenses, category=category, month=month
            )
            if warning is not None:
                print(f"{PROG}: warning: {warning}", file=sys.stderr)
    return "\n".join(lines)


# -- entry points ---------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code.

    Exit codes: 0 success, 1 runtime failure (bad database, unknown id),
    2 usage error (raised by argparse).
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "report" and args.budgets and args.format != "text":
        parser.error(f"--format {args.format} cannot be combined with --budgets")
    if args.command == "report" and args.budgets and args.output is not None:
        parser.error("--output cannot be combined with --budgets")
    handler: Handler = args.handler
    store = ExpenseStore(resolve_db_path(args.db))
    try:
        output = handler(store, args)
        destination: Path | None = getattr(args, "output", None)
        if destination is not None:
            write_text_file(destination, output + "\n")
    except ImportRejectedError as exc:
        print(exc.report)
        print(f"{PROG}: error: {exc}", file=sys.stderr)
        return 1
    except (StorageError, ValidationError) as exc:
        print(f"{PROG}: error: {exc}", file=sys.stderr)
        return 1
    if destination is None:
        print(output)
    else:
        print(f"Wrote report to {destination}", file=sys.stderr)
    return 0


def run() -> None:
    """Console-script entry point."""
    sys.exit(main())
