from __future__ import annotations

import datetime as dt
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest

from tally.models import ValidationError
from tally.storage import (
    DB_ENV_VAR,
    CorruptStoreError,
    ExpenseNotFoundError,
    ExpenseStore,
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
