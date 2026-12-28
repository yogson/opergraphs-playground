"""JSON file storage for expenses.

The store is a single JSON document::

    {"version": 1, "next_id": 3, "expenses": [{"id": 1, ...}, {"id": 2, ...}]}

An optional top-level ``"budgets"`` object maps a category to its monthly
budget as a two-decimal string (``{"food": "250.00"}``). It is left out of the
file while no budget is set, and every write keeps the budgets that are there.

An optional top-level ``"recurring"`` list holds the recurring-expense rules
(see ``RecurringRule.to_dict``). It is left out of the file while no rule
exists. An optional ``"recurring_next_id"`` integer remembers the next rule id
once a rule has been added, so rule ids are never reused even after the last
rule is removed; it is left out of the file until then. Every write keeps the
rules that are there.

Writes are atomic: the new document is written to a temporary file in the same
directory, flushed to disk and moved over the old file with ``os.replace``, so
a crash never leaves a half-written database behind. Ids are never reused,
which is what ``next_id`` is for.
"""

from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import json
import os
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final

from tally.models import (
    IMPORT_HEADER,
    IMPORT_HEADER_WITH_NOTE,
    Expense,
    ImportRow,
    RecurringRule,
    ValidationError,
    normalise_amount,
    normalise_category,
    parse_amount,
    parse_import_row,
)

DB_ENV_VAR: Final = "TALLY_DB"
SCHEMA_VERSION: Final = 1


class StorageError(Exception):
    """Base class for every storage problem."""


class CorruptStoreError(StorageError):
    """The database file exists but its content cannot be trusted."""


class ExpenseNotFoundError(StorageError):
    """No expense has the requested id."""


class RuleNotFoundError(StorageError):
    """No recurring rule has the requested id."""


def default_db_path(env: Mapping[str, str] | None = None) -> Path:
    """Where the database lives when the user does not say otherwise.

    ``TALLY_DB`` wins, then ``$XDG_DATA_HOME/tally/expenses.json``, then
    ``~/.local/share/tally/expenses.json``.
    """
    environment = os.environ if env is None else env
    explicit = environment.get(DB_ENV_VAR)
    if explicit:
        return Path(explicit).expanduser()
    data_home = environment.get("XDG_DATA_HOME")
    root = Path(data_home) if data_home else Path.home() / ".local" / "share"
    return root / "tally" / "expenses.json"


def resolve_db_path(
    cli_value: str | os.PathLike[str] | None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Pick the database path: ``--db`` first, then the environment, then default."""
    if cli_value is not None and str(cli_value) != "":
        return Path(cli_value).expanduser()
    return default_db_path(env)


@dataclass(frozen=True, slots=True)
class RowError:
    """One invalid CSV data row: its line number in the file and the reason."""

    row: int
    reason: str


@dataclass(frozen=True, slots=True)
class ImportResult:
    """Outcome of ``ExpenseStore.import_csv``.

    ``imported`` is 0 whenever ``errors`` is not empty: the import is
    all-or-nothing.
    """

    rows_read: int
    imported: int
    errors: tuple[RowError, ...]


@dataclass(frozen=True, slots=True)
class _Snapshot:
    """The decoded content of a database file."""

    next_id: int
    expenses: tuple[Expense, ...]
    budgets: Mapping[str, Decimal]
    rules: tuple[RecurringRule, ...] = ()
    next_rule_id: int = 1


class ExpenseStore:
    """Reads and writes expenses in one JSON file."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        """The file backing this store."""
        return self._path

    # -- reading ---------------------------------------------------------

    def load(self) -> list[Expense]:
        """Return every expense in insertion order (empty if no file yet)."""
        return list(self._read().expenses)

    def get(self, expense_id: int) -> Expense:
        """Return one expense or raise ``ExpenseNotFoundError``."""
        for expense in self._read().expenses:
            if expense.id == expense_id:
                return expense
        raise ExpenseNotFoundError(f"no expense with id {expense_id}")

    def query(
        self, *, category: str | None = None, month: str | None = None
    ) -> list[Expense]:
        """Return matching expenses ordered by date, then id."""
        matches = [
            expense
            for expense in self._read().expenses
            if (category is None or expense.category == category)
            and (month is None or expense.month == month)
        ]
        return sorted(matches, key=lambda expense: (expense.date, expense.id))

    def budgets(self) -> dict[str, Decimal]:
        """Return the monthly budgets sorted by category (empty if none)."""
        return dict(sorted(self._read().budgets.items()))

    def rules(self) -> list[RecurringRule]:
        """Return the recurring rules in id order (empty if none)."""
        return list(self._read().rules)

    # -- writing ---------------------------------------------------------

    def add(
        self,
        *,
        date: dt.date,
        amount: Decimal,
        category: str,
        note: str = "",
    ) -> Expense:
        """Validate and append a new expense, returning it with its new id."""
        snapshot = self._read()
        expense = Expense(
            id=snapshot.next_id,
            date=date,
            amount=amount,
            category=category,
            note=note,
        )
        self._write(snapshot, snapshot.next_id + 1, [*snapshot.expenses, expense])
        return expense

    def add_many(self, rows: Iterable[ImportRow]) -> list[Expense]:
        """Validate every row, then append them all with one atomic write.

        Ids are assigned in order from ``next_id``. If any row is invalid
        nothing is written. Existing expenses and budgets are kept.
        """
        snapshot = self._read()
        added: list[Expense] = []
        for position, row in enumerate(rows, start=1):
            try:
                added.append(
                    Expense(
                        id=snapshot.next_id + len(added),
                        date=row.date,
                        amount=row.amount,
                        category=row.category,
                        note=row.note,
                    )
                )
            except ValidationError as exc:
                raise ValidationError(f"row {position}: {exc}") from exc
        if added:
            self._write(
                snapshot, snapshot.next_id + len(added), [*snapshot.expenses, *added]
            )
        return added

    def import_csv(self, path: Path) -> ImportResult:
        """Import a CSV file with a fixed header, all or nothing.

        The header must be ``date,amount,category`` or
        ``date,amount,category,note``. A bad header raises ``StorageError``.
        If any data row is invalid, nothing is written and the result lists
        the bad rows; otherwise every row is added with ``add_many``.
        """
        header, numbered = _read_csv_rows(path)
        rows: list[ImportRow] = []
        errors: list[RowError] = []
        for number, cells in numbered:
            try:
                rows.append(parse_import_row(cells, header))
            except ValidationError as exc:
                errors.append(RowError(number, str(exc)))
        if errors:
            return ImportResult(len(numbered), 0, tuple(errors))
        added = self.add_many(rows)
        return ImportResult(len(numbered), len(added), ())

    def remove(self, expense_id: int) -> Expense:
        """Delete one expense and return what was removed."""
        snapshot = self._read()
        kept = [e for e in snapshot.expenses if e.id != expense_id]
        if len(kept) == len(snapshot.expenses):
            raise ExpenseNotFoundError(f"no expense with id {expense_id}")
        removed = next(e for e in snapshot.expenses if e.id == expense_id)
        self._write(snapshot, snapshot.next_id, kept)
        return removed

    def set_budget(self, category: str, amount: Decimal) -> tuple[str, Decimal]:
        """Validate and save a monthly budget, replacing any earlier one.

        Returns the normalised ``(category, amount)`` pair that was stored.
        """
        name = normalise_category(category)
        cents = normalise_amount(amount)
        snapshot = self._read()
        self._write(
            snapshot,
            snapshot.next_id,
            snapshot.expenses,
            budgets={**snapshot.budgets, name: cents},
        )
        return name, cents

    def add_rule(
        self,
        *,
        category: str,
        amount: Decimal,
        every: str,
        start: dt.date,
        end: dt.date | None = None,
        note: str = "",
    ) -> RecurringRule:
        """Validate and save a recurring rule, returning it with its new id."""
        snapshot = self._read()
        rule = RecurringRule(
            id=snapshot.next_rule_id,
            category=category,
            amount=amount,
            every=every,
            start=start,
            end=end,
            note=note,
        )
        self._write(
            snapshot,
            snapshot.next_id,
            snapshot.expenses,
            rules=[*snapshot.rules, rule],
            next_rule_id=snapshot.next_rule_id + 1,
        )
        return rule

    def remove_rule(self, rule_id: int) -> RecurringRule:
        """Delete one rule (expenses are not touched) and return it."""
        snapshot = self._read()
        removed = next((r for r in snapshot.rules if r.id == rule_id), None)
        if removed is None:
            raise RuleNotFoundError(f"no recurring rule with id {rule_id}")
        kept = [r for r in snapshot.rules if r.id != rule_id]
        self._write(snapshot, snapshot.next_id, snapshot.expenses, rules=kept)
        return removed

    def apply_rules(self, until: dt.date) -> list[Expense]:
        """Create every expense due up to ``until`` and advance the watermarks.

        Each rule only produces occurrences after its ``applied_through`` date,
        so a repeated run never duplicates (and never revives a removed
        expense). New expenses, ``next_id`` and watermarks are saved with one
        atomic write; nothing is written if there is nothing to change. Returns
        the created expenses ordered by date, then id.
        """
        snapshot = self._read()
        created: list[Expense] = []
        rules: list[RecurringRule] = []
        next_id = snapshot.next_id
        for rule in snapshot.rules:
            for date in rule.pending(until):
                created.append(
                    Expense(
                        id=next_id,
                        date=date,
                        amount=rule.amount,
                        category=rule.category,
                        note=rule.note,
                    )
                )
                next_id += 1
            through = rule.due_through(until)
            mark = rule.applied_through
            if through >= rule.start and (mark is None or through > mark):
                rule = dataclasses.replace(rule, applied_through=through)
            rules.append(rule)
        if rules != list(snapshot.rules):
            self._write(
                snapshot,
                next_id,
                [*snapshot.expenses, *created],
                rules=rules,
            )
        return sorted(created, key=lambda expense: (expense.date, expense.id))

    # -- internals -------------------------------------------------------

    def _read(self) -> _Snapshot:
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _Snapshot(
                next_id=1, expenses=(), budgets={}, rules=(), next_rule_id=1
            )
        except UnicodeDecodeError as exc:
            raise self._corrupt("file is not valid UTF-8") from exc
        except OSError as exc:
            raise StorageError(f"cannot read {self._path}: {exc.strerror}") from exc
        try:
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            raise self._corrupt(
                f"invalid JSON ({exc.msg} at line {exc.lineno})"
            ) from exc
        return self._decode(document)

    def _decode(self, document: object) -> _Snapshot:
        if not isinstance(document, dict):
            raise self._corrupt("top-level value must be an object")
        version = document.get("version")
        if version != SCHEMA_VERSION:
            raise self._corrupt(f"unsupported version {version!r}")
        raw_expenses = document.get("expenses")
        if not isinstance(raw_expenses, list):
            raise self._corrupt("'expenses' must be a list")
        expenses: list[Expense] = []
        seen: set[int] = set()
        for position, item in enumerate(raw_expenses, start=1):
            if not isinstance(item, dict):
                raise self._corrupt(f"entry {position} is not an object")
            try:
                expense = Expense.from_dict(item)
            except ValidationError as exc:
                raise self._corrupt(f"entry {position}: {exc}") from exc
            if expense.id in seen:
                raise self._corrupt(f"duplicate id {expense.id}")
            seen.add(expense.id)
            expenses.append(expense)
        next_id = document.get("next_id")
        highest = max(seen, default=0)
        if isinstance(next_id, bool) or not isinstance(next_id, int):
            raise self._corrupt("'next_id' must be an integer")
        if next_id <= highest:
            raise self._corrupt(f"'next_id' {next_id} is not above the highest id")
        budgets = self._decode_budgets(document.get("budgets", {}))
        rules, next_rule_id = self._decode_rules(
            document.get("recurring", []), document.get("recurring_next_id")
        )
        return _Snapshot(
            next_id=next_id,
            expenses=tuple(expenses),
            budgets=budgets,
            rules=rules,
            next_rule_id=next_rule_id,
        )

    def _decode_rules(
        self, raw: object, raw_next_id: object
    ) -> tuple[tuple[RecurringRule, ...], int]:
        if not isinstance(raw, list):
            raise self._corrupt("'recurring' must be a list")
        rules: list[RecurringRule] = []
        seen: set[int] = set()
        for position, item in enumerate(raw, start=1):
            if not isinstance(item, dict):
                raise self._corrupt(f"recurring entry {position} is not an object")
            try:
                rule = RecurringRule.from_dict(item)
            except ValidationError as exc:
                raise self._corrupt(f"recurring entry {position}: {exc}") from exc
            if rule.id in seen:
                raise self._corrupt(f"duplicate recurring id {rule.id}")
            seen.add(rule.id)
            rules.append(rule)
        highest = max(seen, default=0)
        if raw_next_id is None:
            return tuple(rules), highest + 1
        if isinstance(raw_next_id, bool) or not isinstance(raw_next_id, int):
            raise self._corrupt("'recurring_next_id' must be an integer")
        if raw_next_id <= highest:
            raise self._corrupt(
                f"'recurring_next_id' {raw_next_id} is not above the highest rule id"
            )
        return tuple(rules), raw_next_id

    def _decode_budgets(self, raw: object) -> dict[str, Decimal]:
        if not isinstance(raw, dict):
            raise self._corrupt("'budgets' must be an object")
        budgets: dict[str, Decimal] = {}
        for key, value in raw.items():
            try:
                if normalise_category(key) != key:
                    raise ValidationError(f"category {key!r} is not normalised")
                if not isinstance(value, str):
                    raise ValidationError("amount must be stored as a string")
                budgets[key] = normalise_amount(parse_amount(value))
            except ValidationError as exc:
                raise self._corrupt(f"budget {key!r}: {exc}") from exc
        return budgets

    def _corrupt(self, reason: str) -> CorruptStoreError:
        return CorruptStoreError(f"corrupt database {self._path}: {reason}")

    def _write(
        self,
        snapshot: _Snapshot,
        next_id: int,
        expenses: Iterable[Expense],
        *,
        budgets: Mapping[str, Decimal] | None = None,
        rules: Sequence[RecurringRule] | None = None,
        next_rule_id: int | None = None,
    ) -> None:
        payload: dict[str, object] = {
            "version": SCHEMA_VERSION,
            "next_id": next_id,
            "expenses": [expense.to_dict() for expense in expenses],
        }
        kept = snapshot.budgets if budgets is None else budgets
        if kept:
            payload["budgets"] = {
                name: str(amount) for name, amount in sorted(kept.items())
            }
        kept_rules = snapshot.rules if rules is None else rules
        if kept_rules:
            payload["recurring"] = [rule.to_dict() for rule in kept_rules]
        rule_counter = snapshot.next_rule_id if next_rule_id is None else next_rule_id
        if rule_counter > 1:
            payload["recurring_next_id"] = rule_counter
        try:
            _atomic_write_json(self._path, payload)
        except OSError as exc:
            raise StorageError(f"cannot write {self._path}: {exc.strerror}") from exc


def _atomic_write_json(path: Path, payload: Mapping[str, object]) -> None:
    """Write ``payload`` to ``path`` so readers see the old or new file, never half."""
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        dir=directory, prefix=f".{path.name}.", suffix=".tmp"
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def _read_csv_rows(path: Path) -> tuple[Sequence[str], list[tuple[int, list[str]]]]:
    """Read a CSV file into its header and ``(line number, cells)`` data rows."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            first = next(reader, None)
            if first is None:
                raise StorageError(f"{path}: file is empty, expected a header row")
            if tuple(first) not in (IMPORT_HEADER, IMPORT_HEADER_WITH_NOTE):
                plain = ",".join(IMPORT_HEADER)
                with_note = ",".join(IMPORT_HEADER_WITH_NOTE)
                raise StorageError(
                    f"{path}: invalid header {','.join(first)!r}, "
                    f"expected '{plain}' or '{with_note}'"
                )
            numbered: list[tuple[int, list[str]]] = []
            while True:
                start = reader.line_num + 1
                cells = next(reader, None)
                if cells is None:
                    break
                numbered.append((start, cells))
    except UnicodeDecodeError:
        raise StorageError(f"{path}: file is not valid UTF-8") from None
    except csv.Error as exc:
        raise StorageError(f"{path}: invalid CSV ({exc})") from exc
    except OSError as exc:
        raise StorageError(f"cannot read {path}: {exc.strerror}") from exc
    return tuple(first), numbered


def write_text_file(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` (UTF-8), replacing an existing file.

    The parent directory must already exist; it is not created.
    """
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise StorageError(f"cannot write {path}: {exc.strerror}") from exc
