from __future__ import annotations

import json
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


def _seed(capsys: pytest.CaptureFixture[str], db: str) -> None:
    run(capsys, "--db", db, "add", "10", "food", "-d", "2026-01-05")
    run(capsys, "--db", db, "add", "1230.50", "rent", "-d", "2026-02-05")


def test_report_format_text_is_the_default(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    _seed(capsys, db)
    _, default, _ = run(capsys, "--db", db, "report")
    _, text, _ = run(capsys, "--db", db, "report", "--format", "text")
    assert default == text
    _, default_m, _ = run(capsys, "--db", db, "report", "-m", "2026-01")
    _, text_m, _ = run(
        capsys, "--db", db, "report", "-m", "2026-01", "--format", "text"
    )
    assert default_m == text_m


def test_report_format_json(capsys: pytest.CaptureFixture[str], db_path: Path) -> None:
    db = str(db_path)
    _seed(capsys, db)
    code, out, _ = run(capsys, "--db", db, "report", "--format", "json")
    assert code == 0
    data = json.loads(out)
    assert data["count"] == 2
    assert data["total"] == "1240.50"
    assert [c["category"] for c in data["by_category"]] == ["rent", "food"]
    assert data["by_category"][0] == {
        "category": "rent",
        "total": "1230.50",
        "share": "99.2",
    }
    _, out, _ = run(capsys, "--db", db, "report", "--format", "json", "-m", "2026-01")
    data = json.loads(out)
    assert (data["count"], data["total"]) == (1, "10.00")
    assert data["by_month"] == [{"month": "2026-01", "total": "10.00"}]


def test_report_format_csv(capsys: pytest.CaptureFixture[str], db_path: Path) -> None:
    db = str(db_path)
    _seed(capsys, db)
    code, out, _ = run(capsys, "--db", db, "report", "--format", "csv")
    assert code == 0
    assert out.splitlines() == [
        "section,name,total,share",
        "category,rent,1230.50,99.2",
        "category,food,10.00,0.8",
        "month,2026-01,10.00,",
        "month,2026-02,1230.50,",
    ]
    _, out, _ = run(capsys, "--db", db, "report", "--format", "csv", "-m", "2026-01")
    assert out.splitlines() == [
        "section,name,total,share",
        "category,food,10.00,100.0",
        "month,2026-01,10.00,",
    ]


def test_report_json_and_csv_when_nothing_to_report(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    db = str(db_path)
    code, out, _ = run(capsys, "--db", db, "report", "--format", "json")
    assert code == 0
    assert json.loads(out) == {
        "count": 0,
        "total": "0.00",
        "by_category": [],
        "by_month": [],
    }
    code, out, _ = run(capsys, "--db", db, "report", "--format", "csv")
    assert (code, out.splitlines()) == (0, ["section,name,total,share"])
    _seed(capsys, db)
    code, out, _ = run(
        capsys, "--db", db, "report", "--format", "json", "-m", "2030-01"
    )
    assert (code, json.loads(out)["count"]) == (0, 0)
    code, out, _ = run(capsys, "--db", db, "report", "--format", "csv", "-m", "2030-01")
    assert (code, out.splitlines()) == (0, ["section,name,total,share"])


def test_report_unknown_format_is_a_usage_error(
    capsys: pytest.CaptureFixture[str], db_path: Path
) -> None:
    with pytest.raises(SystemExit) as info:
        main(["--db", str(db_path), "report", "--format", "xml"])
    assert info.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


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
