from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tally.cli import main
from tally.storage import DB_ENV_VAR


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_add_uses_today_by_default(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    code, out, _ = run(capsys, "--db", str(db_path), "add", "12.5", "Food")
    assert code == 0
    assert out.strip() == "Added #1: 2026-03-15 12.50 food"


def test_add_with_date_and_note_then_list(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(
        capsys, "--db", db, "add", "9", "fun", "--date", "2026-01-02", "--note", "movie"
    )
    code, out, _ = run(capsys, "--db", db, "list")
    assert code == 0
    row = out.splitlines()[2].split()
    assert row == ["1", "2026-01-02", "9.00", "fun", "movie"]


def test_list_filters_and_limit(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "add", "1", "food", "-d", "2026-01-01")
    run(capsys, "--db", db, "add", "2", "rent", "-d", "2026-01-02")
    run(capsys, "--db", db, "add", "3", "food", "-d", "2026-02-01")
    _, out, _ = run(capsys, "--db", db, "list", "--category", "food")
    assert len(out.strip().splitlines()) == 4  # header, rule, two rows
    _, out, _ = run(capsys, "--db", db, "list", "--month", "2026-01", "--limit", "1")
    assert out.splitlines()[2].split()[0] == "2"
    _, out, _ = run(capsys, "--db", db, "list", "--month", "2025-01")
    assert out.strip() == "No expenses found."


def test_remove(capsys: pytest.CaptureFixture[str], db_path: Path) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "add", "4", "food", "-d", "2026-01-01")
    code, out, _ = run(capsys, "--db", db, "remove", "1")
    assert code == 0
    assert out.strip() == "Removed #1: 2026-01-01 4.00 food"
    _, out, _ = run(capsys, "--db", db, "list")
    assert out.strip() == "No expenses found."


def test_remove_unknown_id_fails_cleanly(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    code, out, err = run(capsys, "--db", str(db_path), "remove", "7")
    assert code == 1
    assert out == ""
    assert err.strip() == "tally: error: no expense with id 7"


def test_report_output(capsys: pytest.CaptureFixture[str], db_path: Path) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "add", "10", "food", "-d", "2026-01-05")
    run(capsys, "--db", db, "add", "30", "rent", "-d", "2026-02-05")
    code, out, _ = run(capsys, "--db", db, "report")
    assert code == 0
    assert out.splitlines()[0] == "2 expenses, total 40.00"
    assert "rent" in out
    assert "75.0%" in out
    _, out, _ = run(capsys, "--db", db, "report", "--month", "2026-01")
    assert out.splitlines()[0] == "1 expense for 2026-01, total 10.00"


def test_report_on_empty_database(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    code, out, _ = run(capsys, "--db", str(db_path), "report")
    assert (code, out.strip()) == (0, "No expenses to report.")


def test_flag_beats_env_var_beats_default(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(DB_ENV_VAR, str(tmp_path / "env.json"))
    run(capsys, "--db", str(tmp_path / "flag.json"), "add", "1", "food")
    assert (tmp_path / "flag.json").is_file()
    assert not (tmp_path / "env.json").exists()
    run(capsys, "add", "1", "food")
    assert (tmp_path / "env.json").is_file()
    monkeypatch.delenv(DB_ENV_VAR)
    run(capsys, "add", "1", "food")
    assert (tmp_path / "xdg" / "tally" / "expenses.json").is_file()


def test_corrupt_database_gives_exit_code_1(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db_path.parent.mkdir(parents=True)
    db_path.write_text("{oops", encoding="utf-8")
    code, out, err = run(capsys, "--db", str(db_path), "list")
    assert code == 1
    assert out == ""
    assert "corrupt database" in err
    assert db_path.read_text(encoding="utf-8") == "{oops"


def test_usage_errors_exit_with_2(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    bad_invocations = [
        [],
        ["add", "abc", "food"],
        ["add", "1", "food", "--date", "2026-13-01"],
        ["list", "--month", "2026-1"],
        ["remove", "0"],
        ["report", "--month", "nope"],
    ]
    for argv in bad_invocations:
        with pytest.raises(SystemExit) as info:
            main(["--db", str(db_path), *argv])
        assert info.value.code == 2
        assert "usage:" in capsys.readouterr().err
    assert not db_path.exists()


def test_domain_validation_errors_exit_with_1(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    code, out, err = run(capsys, "--db", str(db_path), "add", "-5", "food")
    assert (code, out) == (1, "")
    assert "greater than zero" in err
    assert not db_path.exists()


def test_module_entry_point_in_a_subprocess(tmp_path: Path) -> None:
    db = tmp_path / "sub.json"
    base = [sys.executable, "-m", "tally", "--db", str(db)]
    added = subprocess.run(
        [*base, "add", "2.50", "coffee", "--date", "2026-01-01"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert added.returncode == 0
    assert added.stdout.strip() == "Added #1: 2026-01-01 2.50 coffee"
    version = subprocess.run(
        [*base, "--version"], capture_output=True, text=True, check=False
    )
    assert version.stdout.startswith("tally ")


# -- budget ------------------------------------------------------------------------


def test_budget_set_and_list(capsys: pytest.CaptureFixture[str], db_path: Path) -> None:
    db = str(db_path)
    code, out, _ = run(capsys, "--db", db, "budget", "set", "Rent", "900")
    assert code == 0
    assert out.strip() == "Set budget rent 900.00"
    run(capsys, "--db", db, "budget", "set", "food", "1234.5")
    code, out, _ = run(capsys, "--db", db, "budget", "list")
    assert code == 0
    rows = [line.split() for line in out.splitlines()]
    assert rows[2:] == [["food", "1,234.50"], ["rent", "900.00"]]


def test_budget_set_overwrites(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "budget", "set", "food", "10")
    run(capsys, "--db", db, "budget", "set", "FOOD", "20")
    _, out, _ = run(capsys, "--db", db, "budget", "list")
    assert [line.split() for line in out.splitlines()[2:]] == [["food", "20.00"]]


def test_budget_list_empty(capsys: pytest.CaptureFixture[str], db_path: Path) -> None:
    code, out, _ = run(capsys, "--db", str(db_path), "budget", "list")
    assert code == 0
    assert out.strip() == "No budgets set."


@pytest.mark.parametrize("amount", ["0", "-5", "abc", "1.234"])
def test_budget_set_rejects_bad_amount(
    capsys: pytest.CaptureFixture[str], db_path: Path, amount: str
) -> None:
    argv = ["--db", str(db_path), "budget", "set", "food", amount]
    try:
        code = main(argv)
    except SystemExit as exc:
        code = int(exc.code or 0)
    capsys.readouterr()
    assert code in (1, 2)
    assert not db_path.exists()


def test_budget_set_rejects_bad_category(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--db", str(db_path), "budget", "set", "!!", "5"])
    assert exc.value.code == 2
    assert not db_path.exists()


def test_budget_requires_action() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["budget"])
    assert exc.value.code == 2


def test_budgets_survive_add_and_remove_via_cli(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "budget", "set", "food", "50")
    run(capsys, "--db", db, "add", "5", "food", "-d", "2026-03-01")
    run(capsys, "--db", db, "remove", "1")
    _, out, _ = run(capsys, "--db", db, "budget", "list")
    assert [line.split() for line in out.splitlines()[2:]] == [["food", "50.00"]]


def test_corrupt_budgets_reported(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db_path.parent.mkdir(parents=True)
    db_path.write_text(
        '{"version": 1, "next_id": 1, "expenses": [], "budgets": []}',
        encoding="utf-8",
    )
    code, out, err = run(capsys, "--db", str(db_path), "budget", "list")
    assert code == 1
    assert out == ""
    assert err.startswith("tally: error: corrupt database")


def test_v1_file_without_budgets_loads(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db_path.parent.mkdir(parents=True)
    db_path.write_text('{"version": 1, "next_id": 1, "expenses": []}', encoding="utf-8")
    code, out, _ = run(capsys, "--db", str(db_path), "budget", "list")
    assert code == 0
    assert out.strip() == "No budgets set."


def _seed_budgets(capsys: pytest.CaptureFixture[str], db: str) -> None:
    for argv in (
        ("budget", "set", "food", "100"),
        ("budget", "set", "rent", "900"),
        ("budget", "set", "fun", "50"),
        ("add", "40.50", "food", "--date", "2026-03-02"),
        ("add", "19.50", "food", "--date", "2026-03-20"),
        ("add", "950", "rent", "--date", "2026-03-01"),
        ("add", "70", "travel", "--date", "2026-03-05"),
        ("add", "30", "food", "--date", "2026-02-10"),
        ("add", "130", "fun", "--date", "2026-02-11"),
    ):
        assert run(capsys, "--db", db, *argv)[0] == 0


def test_report_budgets_current_month(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed_budgets(capsys, db)
    code, out, _ = run(capsys, "--db", db, "report", "--budgets")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].split() == ["Category", "Budget", "Spent", "Remaining", "Status"]
    assert [line.split() for line in lines[2:]] == [
        ["food", "100.00", "60.00", "40.00"],
        ["fun", "50.00", "0.00", "50.00"],
        ["rent", "900.00", "950.00", "-50.00", "OVER"],
    ]
    assert "travel" not in out


def test_report_budgets_month_override(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed_budgets(capsys, db)
    code, out, _ = run(capsys, "--db", db, "report", "--budgets", "--month", "2026-02")
    assert code == 0
    assert [line.split() for line in out.splitlines()[2:]] == [
        ["food", "100.00", "30.00", "70.00"],
        ["fun", "50.00", "130.00", "-80.00", "OVER"],
        ["rent", "900.00", "0.00", "900.00"],
    ]


def test_report_budgets_without_budgets(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "add", "5", "food")
    code, out, _ = run(capsys, "--db", db, "report", "--budgets")
    assert code == 0
    assert out.strip() == "No budgets set."


def test_budget_report_matches_report_budgets_default_month(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed_budgets(capsys, db)
    expected = run(capsys, "--db", db, "report", "--budgets")
    actual = run(capsys, "--db", db, "budget", "report")
    assert actual == expected
    assert actual[0] == 0
    assert "OVER" in actual[1]


@pytest.mark.parametrize("flag", ["--month", "-m"])
def test_budget_report_month_matches_report_budgets(
    capsys: pytest.CaptureFixture[str], db_path: Path, flag: str
) -> None:
    db = str(db_path)
    _seed_budgets(capsys, db)
    expected = run(capsys, "--db", db, "report", "--budgets", "--month", "2026-02")
    actual = run(capsys, "--db", db, "budget", "report", flag, "2026-02")
    assert actual == expected
    assert "OVER" in actual[1]


def test_budget_report_without_budgets(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    code, out, _ = run(capsys, "--db", str(db_path), "budget", "report")
    assert code == 0
    assert out.strip() == "No budgets set."


@pytest.mark.parametrize("month", ["2026-13", "march", "2026-3"])
def test_budget_report_invalid_month_is_usage_error(
    capsys: pytest.CaptureFixture[str], db_path: Path, month: str
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--db", str(db_path), "budget", "report", "--month", month])
    assert exc.value.code == 2
    assert "month" in capsys.readouterr().err


def test_budget_help_lists_report(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["budget", "--help"])
    assert exc.value.code == 0
    assert "report" in capsys.readouterr().out


def test_report_without_budgets_flag_is_unchanged(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed_budgets(capsys, db)
    _, out, _ = run(capsys, "--db", db, "report", "--month", "2026-03")
    assert out.startswith("4 expenses for 2026-03, total 1,080.00")
    assert "Remaining" not in out
    _, out, _ = run(capsys, "--db", db, "report")
    assert out.startswith("6 expenses, total 1,240.00")


def _seed(capsys: pytest.CaptureFixture[str], db: str) -> None:
    run(capsys, "--db", db, "add", "1000", "food", "-d", "2026-01-05")
    run(capsys, "--db", db, "add", "234.50", "food", "-d", "2026-01-06")
    run(capsys, "--db", db, "add", "30", "rent", "-d", "2026-02-05")


def test_report_json_matches_text_figures(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    code, out, err = run(capsys, "--db", db, "report", "--format", "json")
    assert (code, err) == (0, "")
    doc = json.loads(out)
    assert doc["count"] == 3
    assert doc["total"] == "1264.50"
    assert doc["by_category"][0] == {
        "category": "food",
        "total": "1234.50",
        "share": "97.6",
    }
    assert doc["by_month"] == [
        {"month": "2026-01", "total": "1234.50"},
        {"month": "2026-02", "total": "30.00"},
    ]
    assert doc["by_month_category"][-1] == {
        "month": "2026-02",
        "category": "rent",
        "total": "30.00",
    }
    _, text, _ = run(capsys, "--db", db, "report")
    assert "1,264.50" in text


def test_report_json_month_filter(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    _, out, _ = run(capsys, "--db", db, "report", "--format", "json", "-m", "2026-02")
    doc = json.loads(out)
    assert (doc["count"], doc["total"]) == (1, "30.00")
    assert [r["month"] for r in doc["by_month_category"]] == ["2026-02"]


@pytest.mark.parametrize("extra", [[], ["--month", "2025-01"]])
def test_report_json_empty(
    capsys: pytest.CaptureFixture[str], db_path: Path, extra: list[str]
) -> None:
    code, out, _ = run(
        capsys, "--db", str(db_path), "report", "--format", "json", *extra
    )
    assert code == 0
    assert json.loads(out) == {
        "count": 0,
        "total": "0.00",
        "by_category": [],
        "by_month": [],
        "by_month_category": [],
    }


def test_report_format_text_is_unchanged(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    _, default, _ = run(capsys, "--db", db, "report")
    _, text, _ = run(capsys, "--db", db, "report", "--format", "text")
    assert default == text


def test_report_budgets_with_json_is_usage_error(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--db", str(db_path), "report", "--budgets", "--format", "json"])
    assert exc.value.code == 2
    assert "--budgets" in capsys.readouterr().err


def test_report_budgets_with_text_format_is_unchanged(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "budget", "set", "food", "250")
    _, plain, _ = run(capsys, "--db", db, "report", "--budgets")
    code, text, _ = run(capsys, "--db", db, "report", "--budgets", "--format", "text")
    assert (code, text) == (0, plain)


def test_report_csv_matches_json_figures(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    code, out, err = run(capsys, "--db", db, "report", "--format", "csv")
    assert (code, err) == (0, "")
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[0] == ["section", "month", "category", "count", "total", "share"]
    assert rows[1] == ["total", "", "", "3", "1264.50", ""]
    assert ["category", "", "food", "", "1234.50", "97.6"] in rows
    assert ["month", "2026-02", "", "", "30.00", ""] in rows
    assert rows[-1] == ["month_category", "2026-02", "rent", "", "30.00", ""]
    _, js, _ = run(capsys, "--db", db, "report", "--format", "json")
    doc = json.loads(js)
    assert rows[1][4] == doc["total"]
    assert len(rows) == 2 + len(doc["by_category"]) + len(doc["by_month"]) + len(
        doc["by_month_category"]
    )


def test_report_csv_month_filter(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    _, out, _ = run(capsys, "--db", db, "report", "--format", "csv", "-m", "2026-02")
    rows = list(csv.reader(io.StringIO(out)))
    assert rows[1] == ["total", "", "", "1", "30.00", ""]
    assert {r[1] for r in rows[2:] if r[0] in ("month", "month_category")} == {
        "2026-02"
    }


@pytest.mark.parametrize("extra", [[], ["--month", "2025-01"]])
def test_report_csv_empty(
    capsys: pytest.CaptureFixture[str], db_path: Path, extra: list[str]
) -> None:
    code, out, _ = run(
        capsys, "--db", str(db_path), "report", "--format", "csv", *extra
    )
    assert code == 0
    assert list(csv.reader(io.StringIO(out))) == [
        ["section", "month", "category", "count", "total", "share"],
        ["total", "", "", "0", "0.00", ""],
    ]


def test_report_budgets_with_csv_is_usage_error(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--db", str(db_path), "report", "--budgets", "--format", "csv"])
    assert exc.value.code == 2


@pytest.mark.parametrize("fmt", ["text", "json", "csv"])
def test_report_output_writes_same_as_stdout(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path, fmt: str
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    _, expected, _ = run(capsys, "--db", db, "report", "--format", fmt)
    target = tmp_path / "out.txt"
    code, out, err = run(
        capsys, "--db", db, "report", "--format", fmt, "--output", str(target)
    )
    assert (code, out) == (0, "")
    assert err == f"Wrote report to {target}\n"
    assert target.read_text(encoding="utf-8") == expected


def test_report_output_overwrites_existing_file(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    target = tmp_path / "out.json"
    target.write_text("old content that is much longer than the report " * 500)
    code, out, _ = run(
        capsys, "--db", db, "report", "--format", "json", "--output", str(target)
    )
    assert (code, out) == (0, "")
    assert json.loads(target.read_text(encoding="utf-8"))["count"] == 3


def test_report_output_on_empty_database(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    target = tmp_path / "out.csv"
    code, out, _ = run(
        capsys,
        "--db",
        str(db_path),
        "report",
        "--format",
        "csv",
        "--output",
        str(target),
    )
    assert (code, out) == (0, "")
    assert target.exists()


def test_report_without_output_still_uses_stdout(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    for fmt in ("text", "json", "csv"):
        code, out, err = run(capsys, "--db", db, "report", "--format", fmt)
        assert (code, err) == (0, "")
        assert out


@pytest.mark.parametrize("kind", ["missing_dir", "directory"])
def test_report_output_unwritable_path(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path, kind: str
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    target = tmp_path / "nope" / "out.txt" if kind == "missing_dir" else tmp_path
    code, out, err = run(capsys, "--db", db, "report", "--output", str(target))
    assert (code, out) == (1, "")
    assert err.startswith("tally: error: cannot write ")
    assert "Traceback" not in err
    assert "Wrote report" not in err


def test_report_output_permission_denied(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    target = tmp_path / "locked.txt"
    target.write_text("x")
    target.chmod(0o400)
    if os.access(target, os.W_OK):  # pragma: no cover - running as root
        pytest.skip("permissions are not enforced for this user")
    code, out, err = run(capsys, "--db", db, "report", "--output", str(target))
    assert (code, out) == (1, "")
    assert err.startswith("tally: error: ")
    assert "Traceback" not in err


@pytest.mark.parametrize("extra", [[], ["--format", "json"], ["--format", "csv"]])
def test_report_budgets_with_output_is_usage_error(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path, extra: list[str]
) -> None:
    target = tmp_path / "out.txt"
    with pytest.raises(SystemExit) as info:
        main(
            [
                "--db",
                str(db_path),
                "report",
                "--budgets",
                "--output",
                str(target),
                *extra,
            ]
        )
    assert info.value.code == 2
    assert "--budgets" in capsys.readouterr().err
    assert not target.exists()


# -- import --------------------------------------------------------------------


def write_csv(tmp_path: Path, text: str, name: str = "in.csv") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8", newline="")
    return path


def test_import_clean_file_with_note(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "add", "5", "rent", "-d", "2026-01-01")
    source = write_csv(
        tmp_path,
        "date,amount,category,note\n"
        "2026-02-01,12.5,Food,lunch\n"
        '2026-02-02,3,fun,"a, b"\n'
        "2026-02-02,3,fun,\n",
    )
    code, out, err = run(capsys, "--db", db, "import", str(source))
    assert (code, err) == (0, "")
    assert out.splitlines() == ["Rows read: 3", "Imported: 3", "Skipped: 0"]
    document = json.loads(db_path.read_text(encoding="utf-8"))
    assert document["next_id"] == 5
    assert [e["id"] for e in document["expenses"]] == [1, 2, 3, 4]
    assert document["expenses"][1] == {
        "id": 2,
        "date": "2026-02-01",
        "amount": "12.50",
        "category": "food",
        "note": "lunch",
    }
    assert document["expenses"][2]["note"] == "a, b"
    assert document["expenses"][3]["amount"] == "3.00"  # duplicates are kept


def test_import_clean_file_without_note_column(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    source = write_csv(tmp_path, "date,amount,category\r\n2026-02-01,7,food\r\n")
    code, out, _ = run(capsys, "--db", str(db_path), "import", str(source))
    assert code == 0
    assert "Imported: 1" in out
    expense = json.loads(db_path.read_text(encoding="utf-8"))["expenses"][0]
    assert (expense["amount"], expense["note"]) == ("7.00", "")


def test_import_bad_rows_writes_nothing(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "add", "5", "rent", "-d", "2026-01-01")
    before = db_path.read_bytes()
    source = write_csv(
        tmp_path,
        "date,amount,category,note\n"
        "2026-02-01,12.5,food,ok\n"
        "01.02.2026,1,food,\n"
        "2026-02-03,abc,food,\n"
        "2026-02-04,1,,\n"
        "2026-02-05,1,food\n",
    )
    code, out, err = run(capsys, "--db", db, "import", str(source))
    assert code == 1
    lines = out.splitlines()
    assert lines[:3] == [
        "Rows read: 5",
        "Imported: 0",
        "Nothing imported: 4 bad row(s)",
    ]
    assert lines[3].startswith("row 3: invalid date")
    assert lines[4].startswith("row 4: invalid amount")
    assert lines[5].startswith("row 5: category must not be empty")
    assert lines[6] == "row 6: expected 4 cells, found 3"
    assert err.startswith("tally: error: import rejected")
    assert db_path.read_bytes() == before


def test_import_header_only_file_changes_nothing(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    source = write_csv(tmp_path, "date,amount,category\n")
    code, out, _ = run(capsys, "--db", str(db_path), "import", str(source))
    assert code == 0
    assert out.splitlines() == ["Rows read: 0", "Imported: 0", "Skipped: 0"]
    assert not db_path.exists()


def test_import_missing_file_is_a_clean_error(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    code, out, err = run(
        capsys, "--db", str(db_path), "import", str(tmp_path / "nope.csv")
    )
    assert (code, out) == (1, "")
    assert err.startswith("tally: error: cannot read")
    assert "Traceback" not in err
    assert not db_path.exists()


@pytest.mark.parametrize(
    "text",
    ["", "date,amount\n2026-01-01,1\n", "amount,date,category\n1,2026-01-01,a\n"],
)
def test_import_wrong_header_fails(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path, text: str
) -> None:
    code, out, err = run(
        capsys, "--db", str(db_path), "import", str(write_csv(tmp_path, text))
    )
    assert (code, out) == (1, "")
    assert err.startswith("tally: error: ")
    assert not db_path.exists()


def test_import_invalid_utf8_is_a_clean_error(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    source = tmp_path / "latin.csv"
    source.write_bytes(b"date,amount,category\n2026-01-01,1,caf\xe9\n")
    code, _, err = run(capsys, "--db", str(db_path), "import", str(source))
    assert code == 1
    assert "not valid UTF-8" in err


# -- over-budget warning on add -----------------------------------------------------


def _warn_setup(capsys: pytest.CaptureFixture[str], db: str) -> None:
    run(capsys, "--db", db, "budget", "set", "food", "250")
    run(capsys, "--db", db, "add", "250", "food", "--date", "2026-12-01")
    run(capsys, "--db", db, "add", "500", "food", "--date", "2026-11-01")


def test_add_warns_on_stderr_when_over_budget(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _warn_setup(capsys, db)
    code, out, err = run(
        capsys, "--db", db, "add", "10", "food", "--date", "2026-12-09"
    )
    assert code == 0
    assert out == "Added #3: 2026-12-09 10.00 food\n"
    assert err == (
        "tally: warning: food is over its 2026-12 budget: "
        "spent 260.00 of 250.00 (over by 10.00)\n"
    )
    # warned again on every add while still over
    code, out, err = run(capsys, "--db", db, "add", "5", "food", "--date", "2026-12-10")
    assert (code, out) == (0, "Added #4: 2026-12-10 5.00 food\n")
    assert "spent 265.00 of 250.00 (over by 15.00)" in err
    assert err.count("\n") == 1
    code, out, _ = run(capsys, "--db", db, "list")
    assert code == 0
    assert out.count("food") == 4


def test_add_no_warning_when_equal_or_under(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "budget", "set", "food", "250")
    code, out, err = run(
        capsys, "--db", db, "add", "100", "food", "--date", "2026-12-01"
    )
    assert (code, err) == (0, "")
    code, out, err = run(
        capsys, "--db", db, "add", "150", "food", "--date", "2026-12-02"
    )
    assert (code, out, err) == (0, "Added #2: 2026-12-02 150.00 food\n", "")


def test_add_no_warning_without_budget(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "budget", "set", "rent", "10")
    code, out, err = run(capsys, "--db", db, "add", "999", "food")
    assert (code, out, err) == (0, "Added #1: 2026-03-15 999.00 food\n", "")


def test_add_no_warning_when_only_other_month_is_over(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _warn_setup(capsys, db)
    code, out, err = run(capsys, "--db", db, "add", "1", "food", "--date", "2026-10-01")
    assert (code, out, err) == (0, "Added #3: 2026-10-01 1.00 food\n", "")


def test_add_warning_defaults_to_current_month(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "budget", "set", "food", "10")
    code, out, err = run(capsys, "--db", db, "add", "12.5", "food")
    assert code == 0
    assert out == "Added #1: 2026-03-15 12.50 food\n"
    assert "food is over its 2026-03 budget: spent 12.50 of 10.00 (over by 2.50)" in err


def test_import_does_not_warn(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "budget", "set", "food", "1")
    src = tmp_path / "in.csv"
    src.write_text("date,amount,category,note\n2026-03-01,50,food,\n")
    code, _, err = run(capsys, "--db", db, "import", str(src))
    assert (code, err) == (0, "")


# -- recurring rules -------------------------------------------------------------


def test_recur_add_list_remove(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    code, out, err = run(
        capsys, "--db", db, "recur", "add", "Rent", "900", "--every", "monthly",
        "--start", "2026-01-31", "--note", "flat",
    )  # fmt: skip
    assert (code, err) == (0, "")
    assert out == "Added rule #1: rent 900.00 monthly from 2026-01-31 (flat)\n"
    code, out, _ = run(
        capsys, "--db", db, "recur", "add", "gym", "12.5", "--every", "weekly",
        "--start", "2026-02-01", "--end", "2026-03-01",
    )  # fmt: skip
    assert code == 0
    assert out == "Added rule #2: gym 12.50 weekly from 2026-02-01 to 2026-03-01\n"
    code, out, _ = run(capsys, "--db", db, "recur", "list")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].split() == [
        "ID",
        "Category",
        "Amount",
        "Every",
        "Start",
        "End",
        "Note",
    ]
    assert lines[2].split() == ["1", "rent", "900.00", "monthly", "2026-01-31", "flat"]
    assert lines[3].split() == [
        "2", "gym", "12.50", "weekly", "2026-02-01", "2026-03-01",
    ]  # fmt: skip
    code, out, _ = run(capsys, "--db", db, "recur", "remove", "1")
    assert code == 0
    assert out == "Removed rule #1: rent 900.00 monthly from 2026-01-31 (flat)\n"
    code, out, _ = run(capsys, "--db", db, "recur", "list")
    assert "rent" not in out
    assert "gym" in out


def test_recur_list_empty(capsys: pytest.CaptureFixture[str], db_path: Path) -> None:
    assert run(capsys, "--db", str(db_path), "recur", "list") == (
        0,
        "No recurring rules.\n",
        "",
    )


def test_recur_remove_keeps_expenses(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "add", "5", "food", "--date", "2026-01-01")
    run(
        capsys,
        "--db",
        db,
        "recur",
        "add",
        "rent",
        "9",
        "--every",
        "weekly",
        "--start",
        "2026-01-01",
    )
    _, before, _ = run(capsys, "--db", db, "list")
    assert run(capsys, "--db", db, "recur", "remove", "1")[0] == 0
    assert run(capsys, "--db", db, "list")[1] == before
    assert "recurring" not in json.loads(db_path.read_text(encoding="utf-8"))


def test_recur_remove_unknown_id(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    code, out, err = run(capsys, "--db", str(db_path), "recur", "remove", "4")
    assert (code, out) == (1, "")
    assert err.startswith("tally: error: ")


def test_recur_add_end_before_start_exits_1(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    code, out, err = run(
        capsys, "--db", str(db_path), "recur", "add", "rent", "9", "--every",
        "monthly", "--start", "2026-02-01", "--end", "2026-01-01",
    )  # fmt: skip
    assert (code, out) == (1, "")
    assert err.startswith("tally: error: ")
    assert not db_path.exists()


@pytest.mark.parametrize(
    "argv",
    [
        ["add", "rent", "9", "--every", "daily", "--start", "2026-01-01"],
        ["add", "rent", "9", "--start", "2026-01-01"],
        ["add", "rent", "9", "--every", "monthly"],
        ["add", "rent", "abc", "--every", "monthly", "--start", "2026-01-01"],
        ["add", "rent", "9", "--every", "monthly", "--start", "2026-13-01"],
        [
            "add",
            "rent",
            "9",
            "--every",
            "monthly",
            "--start",
            "2026-01-01",
            "--end",
            "x",
        ],
        ["add", "!!", "9", "--every", "monthly", "--start", "2026-01-01"],
        ["remove", "0"],
        ["remove", "x"],
        [],
    ],
)
def test_recur_usage_errors_exit_2(
    capsys: pytest.CaptureFixture[str], db_path: Path, argv: list[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--db", str(db_path), "recur", *argv])
    assert exc.value.code == 2
    assert not db_path.exists()


@pytest.mark.parametrize(
    "extra",
    [["--note", "x" * 201], ["--note", "a\nb"]],
)
def test_recur_add_bad_note_exits_1(
    capsys: pytest.CaptureFixture[str], db_path: Path, extra: list[str]
) -> None:
    code, _, err = run(
        capsys, "--db", str(db_path), "recur", "add", "rent", "9", "--every",
        "monthly", "--start", "2026-01-01", *extra,
    )  # fmt: skip
    assert code == 1
    assert err.startswith("tally: error: ")


def test_recur_amount_with_three_decimals_exits_1(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    code, _, err = run(
        capsys, "--db", str(db_path), "recur", "add", "rent", "9.999", "--every",
        "monthly", "--start", "2026-01-01",
    )  # fmt: skip
    assert code == 1
    assert "tally: error:" in err


def test_recur_corrupt_entry_is_reported(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db_path.parent.mkdir(parents=True)
    db_path.write_text(
        json.dumps(
            {"version": 1, "next_id": 1, "expenses": [], "recurring": [{"id": 1}]}
        ),
        encoding="utf-8",
    )
    code, _, err = run(capsys, "--db", str(db_path), "recur", "list")
    assert code == 1
    assert "corrupt database" in err


def test_rules_survive_budget_set_and_import_via_cli(
    capsys: pytest.CaptureFixture[str], db_path: Path, tmp_path: Path
) -> None:
    db = str(db_path)
    run(
        capsys,
        "--db",
        db,
        "recur",
        "add",
        "rent",
        "9",
        "--every",
        "weekly",
        "--start",
        "2026-01-01",
    )
    run(capsys, "--db", db, "budget", "set", "food", "50")
    csv_file = tmp_path / "in.csv"
    csv_file.write_text(
        "date,amount,category\n2026-01-03,2.00,food\n", encoding="utf-8"
    )
    assert run(capsys, "--db", db, "import", str(csv_file))[0] == 0
    assert "rent" in run(capsys, "--db", db, "recur", "list")[1]


# -- recur apply -------------------------------------------------------------------


def _rule_args(
    *extra: str, category: str = "rent", start: str = "2026-01-31"
) -> list[str]:
    return [
        "recur",
        "add",
        category,
        "100",
        "--every",
        "monthly",
        "--start",
        start,
        *extra,
    ]


def test_recur_apply_defaults_to_today_and_prints_lines(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, *_rule_args())
    code, out, err = run(capsys, "--db", db, "recur", "apply")
    assert code == 0
    assert out == (
        "#1: 2026-01-31 100.00 rent\n#2: 2026-02-28 100.00 rent\nCreated: 2\n"
    )
    assert err == ""
    assert "2026-02-28  100.00  rent" in run(capsys, "--db", db, "list")[1]


def test_recur_apply_twice_creates_nothing(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, *_rule_args())
    run(capsys, "--db", db, "recur", "apply", "--until", "2026-03-31")
    for until in ("2026-03-31", "2026-01-01"):
        assert run(capsys, "--db", db, "recur", "apply", "--until", until) == (
            0,
            "Created: 0\n",
            "",
        )


def test_recur_apply_nothing_due_prints_only_summary(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    assert run(capsys, "--db", db, "recur", "apply") == (0, "Created: 0\n", "")
    run(capsys, "--db", db, *_rule_args(start="2026-06-01"))
    assert run(capsys, "--db", db, "recur", "apply") == (0, "Created: 0\n", "")


def test_recur_apply_removed_expense_stays_removed_and_rule_removal_keeps_rest(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, *_rule_args(start="2026-01-01"))
    run(capsys, "--db", db, "recur", "apply", "--until", "2026-02-01")
    run(capsys, "--db", db, "remove", "1")
    out = run(capsys, "--db", db, "recur", "apply", "--until", "2026-03-01")[1]
    assert out == "#3: 2026-03-01 100.00 rent\nCreated: 1\n"
    run(capsys, "--db", db, "recur", "remove", "1")
    assert run(capsys, "--db", db, "list")[1].count("rent") == 2


def test_recur_apply_warns_once_per_category_and_month(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    run(capsys, "--db", db, "budget", "set", "gym", "150")
    run(capsys, "--db", db, "budget", "set", "rent", "100")
    run(
        capsys,
        "--db",
        db,
        "recur",
        "add",
        "gym",
        "100",
        "--every",
        "weekly",
        "--start",
        "2026-01-19",
    )
    run(capsys, "--db", db, *_rule_args(start="2026-01-05"))
    code, out, err = run(capsys, "--db", db, "recur", "apply", "--until", "2026-02-09")
    assert code == 0
    assert out.splitlines()[-1] == "Created: 6"
    lines = err.splitlines()
    assert all(line.startswith("tally: warning: ") for line in lines)
    assert [line.split(" is over")[0].split()[-1] for line in lines] == ["gym", "gym"]
    assert "2026-01 budget" in lines[0]
    assert "2026-02 budget" in lines[1]
    assert not any("rent" in line for line in lines)


def test_recur_apply_bad_until_exits_2(db_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--db", str(db_path), "recur", "apply", "--until", "tomorrow"])
    assert exc.value.code == 2
