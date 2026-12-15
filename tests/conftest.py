from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from tally import cli
from tally.models import Expense
from tally.storage import DB_ENV_VAR, ExpenseStore

FIXED_TODAY = dt.date(2026, 3, 15)


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Never touch the real user database, and make 'today' deterministic."""
    monkeypatch.delenv(DB_ENV_VAR, raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(cli, "today", lambda: FIXED_TODAY)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "expenses.json"


@pytest.fixture
def store(db_path: Path) -> ExpenseStore:
    return ExpenseStore(db_path)


def make_expense(
    expense_id: int = 1,
    date: str = "2026-01-10",
    amount: str = "10.00",
    category: str = "food",
    note: str = "",
) -> Expense:
    return Expense(
        id=expense_id,
        date=dt.date.fromisoformat(date),
        amount=Decimal(amount),
        category=category,
        note=note,
    )
