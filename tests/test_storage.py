from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path

import pytest

from tally import storage
from tally.models import ImportRow, RecurringRule, ValidationError
from tally.storage import (
    DB_ENV_VAR,
    CorruptStoreError,
    ExpenseNotFoundError,
    ExpenseStore,
    RuleNotFoundError,
    StorageError,
    default_db_path,
    resolve_db_path,
)


def add(
    store: ExpenseStore,
    date: str = "2026-01-10",
    amount: str = "10.00",
    category: str = "food",
    note: str = "",
) -> int:
    return store.add(
        date=dt.date.fromisoformat(date),
        amount=Decimal(amount),
        category=category,
        note=note,
    ).id


def test_round_trip_through_a_new_store_instance(store: ExpenseStore) -> None:
    assert store.load() == []
    assert not store.path.exists()
    add(store, amount="12.50", note="lunch")
    add(store, date="2026-02-01", category="rent", amount="900")
    reloaded = ExpenseStore(store.path).load()
    assert [e.id for e in reloaded] == [1, 2]
    assert reloaded[0].amount == Decimal("12.50")
    assert reloaded[0].note == "lunch"
    assert reloaded[1].category == "rent"


def test_file_format_uses_string_amounts(store: ExpenseStore) -> None:
    assert not store.path.parent.exists()
    add(store, amount="3.10")
    document = json.loads(store.path.read_text(encoding="utf-8"))
    assert document["version"] == 1
    assert document["next_id"] == 2
    assert document["expenses"][0]["amount"] == "3.10"


def test_remove_returns_expense_and_ids_are_not_reused(store: ExpenseStore) -> None:
    add(store)
    second = add(store, category="fun")
    assert store.remove(second).category == "fun"
    assert [e.id for e in store.load()] == [1]
    assert add(store) == second + 1


def test_remove_unknown_id_raises_and_keeps_file(store: ExpenseStore) -> None:
    add(store)
    before = store.path.read_text(encoding="utf-8")
    with pytest.raises(ExpenseNotFoundError):
        store.remove(99)
    assert store.path.read_text(encoding="utf-8") == before


def test_get(store: ExpenseStore) -> None:
    add(store, note="x")
    assert store.get(1).note == "x"
    with pytest.raises(ExpenseNotFoundError):
        store.get(2)


def test_query_filters_and_orders(store: ExpenseStore) -> None:
    add(store, date="2026-02-05", category="food")
    add(store, date="2026-01-20", category="food")
    add(store, date="2026-01-21", category="rent")
    assert [e.id for e in store.query()] == [2, 3, 1]
    assert [e.id for e in store.query(category="food")] == [2, 1]
    assert [e.id for e in store.query(month="2026-01")] == [2, 3]
    assert [e.id for e in store.query(category="rent", month="2026-02")] == []


def test_invalid_expense_is_not_written(store: ExpenseStore) -> None:
    with pytest.raises(ValidationError):
        add(store, amount="-5")
    assert not store.path.exists()


def test_corrupt_files_are_reported(store: ExpenseStore) -> None:
    cases = [
        ("", "invalid JSON"),
        ("{not json", "invalid JSON"),
        ("[]", "top-level"),
        ('{"version": 2, "next_id": 1, "expenses": []}', "version"),
        ('{"version": 1, "next_id": 1, "expenses": {}}', "'expenses'"),
        ('{"version": 1, "next_id": 1, "expenses": [5]}', "entry 1"),
        ('{"version": 1, "next_id": 1, "expenses": [{"id": 1}]}', "missing"),
        ('{"version": 1, "expenses": []}', "next_id"),
    ]
    store.path.parent.mkdir(parents=True)
    for content, fragment in cases:
        store.path.write_text(content, encoding="utf-8")
        with pytest.raises(CorruptStoreError, match=fragment):
            store.load()
    store.path.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(CorruptStoreError, match="UTF-8"):
        store.load()


def test_duplicate_ids_and_stale_next_id_are_corrupt(store: ExpenseStore) -> None:
    add(store)
    document = json.loads(store.path.read_text(encoding="utf-8"))
    document["expenses"].append(dict(document["expenses"][0]))
    store.path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CorruptStoreError, match="duplicate"):
        store.load()
    document["expenses"].pop()
    document["next_id"] = 1
    store.path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CorruptStoreError, match="next_id"):
        store.load()


def test_writing_never_overwrites_a_corrupt_file(store: ExpenseStore) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_text("garbage", encoding="utf-8")
    with pytest.raises(CorruptStoreError):
        add(store)
    assert store.path.read_text(encoding="utf-8") == "garbage"
    with pytest.raises(StorageError):
        ExpenseStore(store.path.parent).load()  # a directory, not a file


def test_atomic_write_leaves_old_file_and_no_temp_on_failure(
    store: ExpenseStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(store)
    before = store.path.read_text(encoding="utf-8")

    def boom(src: object, dst: object) -> None:
        raise OSError(5, "disk on fire")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(StorageError, match="cannot write"):
        add(store, amount="99")
    monkeypatch.undo()
    assert store.path.read_text(encoding="utf-8") == before
    assert [p.name for p in store.path.parent.iterdir()] == [store.path.name]


def test_default_path_precedence(tmp_path: Path) -> None:
    assert (
        default_db_path({DB_ENV_VAR: str(tmp_path / "a.json")}) == tmp_path / "a.json"
    )
    assert default_db_path({"XDG_DATA_HOME": str(tmp_path)}) == (
        tmp_path / "tally" / "expenses.json"
    )
    assert default_db_path({}).name == "expenses.json"


def test_resolve_db_path_prefers_the_flag(tmp_path: Path) -> None:
    env = {DB_ENV_VAR: str(tmp_path / "env.json")}
    assert resolve_db_path(str(tmp_path / "flag.json"), env) == tmp_path / "flag.json"
    assert resolve_db_path(None, env) == tmp_path / "env.json"
    assert resolve_db_path("", env) == tmp_path / "env.json"


# -- budgets ---------------------------------------------------------------------


def test_set_budget_stores_two_decimal_string_and_keeps_version(
    store: ExpenseStore,
) -> None:
    assert store.set_budget("  Food ", Decimal("250")) == ("food", Decimal("250.00"))
    document = json.loads(store.path.read_text(encoding="utf-8"))
    assert document["budgets"] == {"food": "250.00"}
    assert document["version"] == 1
    assert store.budgets() == {"food": Decimal("250.00")}


def test_set_budget_overwrites_and_sorts(store: ExpenseStore) -> None:
    store.set_budget("rent", Decimal("900"))
    store.set_budget("food", Decimal("100"))
    store.set_budget("FOOD", Decimal("120.50"))
    assert list(store.budgets().items()) == [
        ("food", Decimal("120.50")),
        ("rent", Decimal("900.00")),
    ]


@pytest.mark.parametrize("amount", ["0", "-1", "1.001", "NaN", "Infinity"])
def test_set_budget_rejects_bad_amount_and_writes_nothing(
    store: ExpenseStore, amount: str
) -> None:
    with pytest.raises(ValidationError):
        store.set_budget("food", Decimal(amount))
    assert not store.path.exists()


def test_set_budget_rejects_bad_category(store: ExpenseStore) -> None:
    with pytest.raises(ValidationError):
        store.set_budget("!!", Decimal("5"))
    assert not store.path.exists()


def test_budgets_survive_add_and_remove(store: ExpenseStore) -> None:
    store.set_budget("food", Decimal("50"))
    expense_id = add(store)
    assert store.budgets() == {"food": Decimal("50.00")}
    store.remove(expense_id)
    assert store.budgets() == {"food": Decimal("50.00")}
    assert json.loads(store.path.read_text(encoding="utf-8"))["budgets"] == {
        "food": "50.00"
    }


def test_budget_does_not_disturb_expenses(store: ExpenseStore) -> None:
    add(store)
    store.set_budget("food", Decimal("50"))
    assert [e.id for e in store.load()] == [1]
    assert add(store) == 2


def test_no_budgets_key_is_written_without_budgets(store: ExpenseStore) -> None:
    add(store)
    assert "budgets" not in json.loads(store.path.read_text(encoding="utf-8"))
    assert store.budgets() == {}


@pytest.mark.parametrize(
    "budgets",
    [
        [],
        "food",
        None,
        {"Food": "10.00"},
        {"": "10.00"},
        {"food": 10},
        {"food": "abc"},
        {"food": "0.00"},
        {"food": "1.234"},
    ],
)
def test_malformed_budgets_are_corrupt(store: ExpenseStore, budgets: object) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_text(
        json.dumps({"version": 1, "next_id": 1, "expenses": [], "budgets": budgets}),
        encoding="utf-8",
    )
    with pytest.raises(CorruptStoreError, match="corrupt database"):
        store.budgets()


# -- bulk add and CSV import ---------------------------------------------------


def _rows(*items: tuple[str, str, str, str]) -> list[ImportRow]:
    return [
        ImportRow(date=dt.date.fromisoformat(d), amount=Decimal(a), category=c, note=n)
        for d, a, c, n in items
    ]


def test_add_many_assigns_ids_in_order_and_advances_next_id(
    store: ExpenseStore,
) -> None:
    store.add(date=dt.date(2026, 1, 1), amount=Decimal("1"), category="food")
    added = store.add_many(
        _rows(("2026-02-01", "2", "rent", ""), ("2026-02-02", "3.50", "fun", "x"))
    )
    assert [e.id for e in added] == [2, 3]
    assert [e.id for e in store.load()] == [1, 2, 3]
    document = json.loads(store.path.read_text(encoding="utf-8"))
    assert document["next_id"] == 4
    assert document["expenses"][2]["amount"] == "3.50"


def test_add_many_is_atomic_when_a_row_is_invalid(store: ExpenseStore) -> None:
    store.add(date=dt.date(2026, 1, 1), amount=Decimal("1"), category="food")
    before = store.path.read_bytes()
    with pytest.raises(ValidationError, match="row 2"):
        store.add_many(
            _rows(("2026-02-01", "2", "rent", ""), ("2026-02-02", "-3", "fun", ""))
        )
    assert store.path.read_bytes() == before


def test_add_many_keeps_budgets_and_writes_once(
    store: ExpenseStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.set_budget("food", Decimal("250"))
    calls: list[int] = []
    original = storage._atomic_write_json

    def counting(path: Path, payload: Mapping[str, object]) -> None:
        calls.append(1)
        original(path, payload)

    monkeypatch.setattr(storage, "_atomic_write_json", counting)
    store.add_many(
        _rows(("2026-02-01", "2", "food", ""), ("2026-02-02", "3", "food", ""))
    )
    assert len(calls) == 1
    assert store.budgets() == {"food": Decimal("250.00")}


def test_add_many_with_no_rows_does_not_create_the_file(store: ExpenseStore) -> None:
    assert store.add_many([]) == []
    assert not store.path.exists()


def test_import_csv_rejects_bad_headers(store: ExpenseStore, tmp_path: Path) -> None:
    for header in (
        "date,amount",
        "amount,date,category",
        "date,amount,category,note,extra",
        "Date,Amount,Category",
    ):
        source = tmp_path / "in.csv"
        source.write_text(header + "\n2026-01-01,1,food\n", encoding="utf-8")
        with pytest.raises(StorageError, match="invalid header"):
            store.import_csv(source)
    assert not store.path.exists()


def test_import_csv_empty_and_invalid_files(
    store: ExpenseStore, tmp_path: Path
) -> None:
    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")
    with pytest.raises(StorageError, match="empty"):
        store.import_csv(empty)
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"date,amount,category\n2026-01-01,1,caf\xe9\n")
    with pytest.raises(StorageError, match="UTF-8"):
        store.import_csv(bad)
    with pytest.raises(StorageError, match="cannot read"):
        store.import_csv(tmp_path)
    with pytest.raises(StorageError, match="cannot read"):
        store.import_csv(tmp_path / "missing.csv")


def test_import_csv_reports_csv_errors(store: ExpenseStore, tmp_path: Path) -> None:
    huge = tmp_path / "huge.csv"
    huge.write_text("date,amount,category\n2026-01-01,1," + "a" * 200_000 + "\n")
    with pytest.raises(StorageError, match="invalid CSV"):
        store.import_csv(huge)


def test_import_csv_row_numbers_count_lines_from_the_header(
    store: ExpenseStore, tmp_path: Path
) -> None:
    source = tmp_path / "in.csv"
    source.write_text(
        "date,amount,category,note\n"
        "2026-01-01,1,food,\n"
        '2026-01-02,2,food,"two\nlines"\n'
        "\n"
        "2026-01-03,3\n",
        encoding="utf-8",
    )
    result = store.import_csv(source)
    assert (result.rows_read, result.imported) == (4, 0)
    assert [e.row for e in result.errors] == [3, 5, 6]
    assert not store.path.exists()


# -- recurring rules -------------------------------------------------------------


def _doc(store: ExpenseStore) -> dict[str, object]:
    return json.loads(store.path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _add_rule(store: ExpenseStore, category: str = "rent") -> RecurringRule:
    return store.add_rule(
        category=category,
        amount=Decimal("900"),
        every="monthly",
        start=dt.date(2026, 1, 31),
    )


def test_add_rule_stores_under_recurring_key(store: ExpenseStore) -> None:
    rule = store.add_rule(
        category="Rent",
        amount=Decimal("900"),
        every="weekly",
        start=dt.date(2026, 1, 1),
        end=dt.date(2026, 2, 1),
        note="flat",
    )
    assert rule.id == 1
    assert _doc(store)["recurring"] == [
        {
            "id": 1,
            "category": "rent",
            "amount": "900.00",
            "every": "weekly",
            "start": "2026-01-01",
            "end": "2026-02-01",
            "note": "flat",
        }
    ]
    assert store.rules() == [rule]


def test_rule_ids_are_never_reused(store: ExpenseStore) -> None:
    assert _add_rule(store).id == 1
    assert _add_rule(store).id == 2
    store.remove_rule(2)
    assert _add_rule(store).id == 3
    store.remove_rule(1)
    store.remove_rule(3)
    assert store.rules() == []
    assert _add_rule(store).id == 4


def test_no_recurring_key_while_no_rules(store: ExpenseStore) -> None:
    store.add(date=dt.date(2026, 1, 1), amount=Decimal("5"), category="food")
    assert "recurring" not in _doc(store)
    assert "recurring_next_id" not in _doc(store)
    _add_rule(store)
    store.remove_rule(1)
    assert "recurring" not in _doc(store)
    assert store.rules() == []


def test_every_write_keeps_rules(store: ExpenseStore, tmp_path: Path) -> None:
    rule = _add_rule(store)
    store.add(date=dt.date(2026, 1, 1), amount=Decimal("5"), category="food")
    assert store.rules() == [rule]
    store.set_budget("food", Decimal("50"))
    assert store.rules() == [rule]
    store.add_many([ImportRow(dt.date(2026, 1, 2), Decimal("1.00"), "food")])
    assert store.rules() == [rule]
    csv_path = tmp_path / "in.csv"
    csv_path.write_text(
        "date,amount,category\n2026-01-03,2.00,food\n", encoding="utf-8"
    )
    store.import_csv(csv_path)
    assert store.rules() == [rule]
    store.remove(1)
    assert store.rules() == [rule]
    assert len(store.load()) == 2


def test_remove_rule_keeps_expenses(store: ExpenseStore) -> None:
    store.add(date=dt.date(2026, 1, 1), amount=Decimal("5"), category="food")
    _add_rule(store)
    removed = store.remove_rule(1)
    assert removed.category == "rent"
    assert len(store.load()) == 1


def test_remove_unknown_rule(store: ExpenseStore) -> None:
    _add_rule(store)
    before = store.path.read_text(encoding="utf-8")
    with pytest.raises(RuleNotFoundError):
        store.remove_rule(9)
    assert store.path.read_text(encoding="utf-8") == before


def test_add_rule_validation_writes_nothing(store: ExpenseStore) -> None:
    with pytest.raises(ValidationError):
        store.add_rule(
            category="rent",
            amount=Decimal("5"),
            every="monthly",
            start=dt.date(2026, 2, 1),
            end=dt.date(2026, 1, 1),
        )
    assert not store.path.exists()


def test_file_without_recurring_key_loads(store: ExpenseStore) -> None:
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(
        json.dumps({"version": 1, "next_id": 1, "expenses": []}), encoding="utf-8"
    )
    assert store.rules() == []
    assert _add_rule(store).id == 1


_GOOD_RULE = {
    "id": 2,
    "category": "rent",
    "amount": "900.00",
    "every": "monthly",
    "start": "2026-01-01",
}


@pytest.mark.parametrize(
    ("recurring", "next_id"),
    [
        ({}, None),
        ("x", None),
        ([5], None),
        ([{"id": 1}], None),
        ([{**_GOOD_RULE, "every": "daily"}], None),
        ([{**_GOOD_RULE, "end": "2025-01-01"}], None),
        ([_GOOD_RULE, _GOOD_RULE], None),
        ([_GOOD_RULE], 2),
        ([_GOOD_RULE], "3"),
        ([_GOOD_RULE], True),
    ],
)
def test_malformed_recurring_is_corrupt(
    store: ExpenseStore, recurring: object, next_id: object
) -> None:
    document: dict[str, object] = {
        "version": 1,
        "next_id": 1,
        "expenses": [],
        "recurring": recurring,
    }
    if next_id is not None:
        document["recurring_next_id"] = next_id
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CorruptStoreError):
        store.rules()


def test_missing_next_id_continues_after_highest_rule(store: ExpenseStore) -> None:
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(
        json.dumps(
            {"version": 1, "next_id": 1, "expenses": [], "recurring": [_GOOD_RULE]}
        ),
        encoding="utf-8",
    )
    assert _add_rule(store).id == 3


# -- apply_rules ------------------------------------------------------------------


def _rule_for_apply(store: ExpenseStore, **kw: object) -> RecurringRule:
    fields: dict[str, object] = {
        "category": "rent",
        "amount": Decimal("900"),
        "every": "monthly",
        "start": dt.date(2026, 1, 31),
    }
    fields.update(kw)
    return store.add_rule(**fields)  # type: ignore[arg-type]


def test_apply_rules_creates_and_advances_watermark(store: ExpenseStore) -> None:
    _rule_for_apply(store, note="flat")
    created = store.apply_rules(dt.date(2026, 3, 31))
    assert [(e.id, e.date.isoformat(), e.note) for e in created] == [
        (1, "2026-01-31", "flat"),
        (2, "2026-02-28", "flat"),
        (3, "2026-03-31", "flat"),
    ]
    assert _doc(store)["next_id"] == 4
    assert store.rules()[0].applied_through == dt.date(2026, 3, 31)
    assert len(store.load()) == 3


def test_apply_rules_is_idempotent_and_never_moves_back(store: ExpenseStore) -> None:
    _rule_for_apply(store)
    store.apply_rules(dt.date(2026, 3, 31))
    before = store.path.read_text(encoding="utf-8")
    assert store.apply_rules(dt.date(2026, 3, 31)) == []
    assert store.apply_rules(dt.date(2026, 2, 1)) == []
    assert store.path.read_text(encoding="utf-8") == before
    assert store.rules()[0].applied_through == dt.date(2026, 3, 31)


def test_apply_rules_does_not_recreate_removed_expense(store: ExpenseStore) -> None:
    _rule_for_apply(store)
    store.apply_rules(dt.date(2026, 2, 28))
    store.remove(1)
    assert store.apply_rules(dt.date(2026, 2, 28)) == []
    created = store.apply_rules(dt.date(2026, 3, 31))
    assert [e.date.isoformat() for e in created] == ["2026-03-31"]
    assert [e.id for e in store.load()] == [2, 3]


def test_apply_rules_respects_end_and_start(store: ExpenseStore) -> None:
    _rule_for_apply(store, end=dt.date(2026, 2, 28))
    _rule_for_apply(store, category="gym", start=dt.date(2027, 1, 1))
    created = store.apply_rules(dt.date(2026, 12, 31))
    assert [e.date.isoformat() for e in created] == ["2026-01-31", "2026-02-28"]
    rules = store.rules()
    assert rules[0].applied_through == dt.date(2026, 2, 28)
    assert rules[1].applied_through is None


def test_apply_rules_orders_by_date_then_id_and_writes_nothing_if_none(
    store: ExpenseStore,
) -> None:
    assert store.apply_rules(dt.date(2026, 1, 1)) == []
    assert not store.path.exists()
    _rule_for_apply(store, start=dt.date(2026, 1, 1), every="weekly")
    _rule_for_apply(store, category="gym", start=dt.date(2026, 1, 1))
    created = store.apply_rules(dt.date(2026, 1, 8))
    assert [(e.date.isoformat(), e.id, e.category) for e in created] == [
        ("2026-01-01", 1, "rent"),
        ("2026-01-01", 3, "gym"),
        ("2026-01-08", 2, "rent"),
    ]


def test_apply_rules_keeps_expenses_after_rule_removed(store: ExpenseStore) -> None:
    _rule_for_apply(store)
    store.apply_rules(dt.date(2026, 2, 28))
    store.remove_rule(1)
    assert len(store.load()) == 2
