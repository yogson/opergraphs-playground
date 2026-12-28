# tally

A small command-line expense tracker. Expenses live in one JSON file, amounts
are exact decimals, and the only dependency is the Python standard library.

Requires Python 3.13 and [uv](https://docs.astral.sh/uv/).

## Install

```sh
uv sync            # create .venv and install tally with the dev tools
uv run tally --help
```

## Commands

```sh
tally add 12.50 food --note "lunch" --date 2026-03-14   # date defaults to today
tally list                                              # all expenses, oldest first
tally list --category food --month 2026-03 --limit 10
tally remove 3                                          # delete by id
tally report                                            # totals by category and month
tally report --month 2026-03
tally report --format json                              # or text (default), csv
```

| Command | What it does |
| --- | --- |
| `add AMOUNT CATEGORY [--note TEXT] [--date YYYY-MM-DD]` | Record an expense. Amounts are positive with at most 2 decimals. Categories are lower-cased. |
| `list [--category C] [--month YYYY-MM] [--limit N]` | Show expenses ordered by date, then id. `--limit` keeps the latest N. |
| `remove ID` | Delete one expense. Ids are never reused. |
| `report [--month YYYY-MM] [--format text\|json\|csv]` | Print the number of expenses, the grand total, and totals by category (with share) and by month. `--format` defaults to `text`. |

Exit codes: `0` success, `1` runtime error (unknown id, corrupt database),
`2` usage error.

## Report formats

`tally report --format json` prints one JSON object with the same figures as the
text report. Amounts are strings with two decimals and no thousands separators,
and `share` is the percentage without the `%` sign:

```sh
$ tally report --format json --month 2026-03
{
  "count": 2,
  "total": "1234.50",
  "by_category": [
    {"category": "rent", "total": "1000.00", "share": "81.0"},
    {"category": "food", "total": "234.50", "share": "19.0"}
  ],
  "by_month": [
    {"month": "2026-03", "total": "1234.50"}
  ]
}
```

`tally report --format csv` prints a single table: a header row, then one row
per category (with its share) and one row per month. There is no grand-total
row. With nothing to report, JSON has `count` 0, `total` `"0.00"` and empty
lists, and CSV has only the header row.

```sh
$ tally report --format csv --month 2026-03
section,name,total,share
category,rent,1000.00,81.0
category,food,234.50,19.0
month,2026-03,1234.50,
```

An unknown `--format` is a usage error (exit code 2).

## Where the data lives

The database path is chosen in this order:

1. `--db PATH` (given before the command: `tally --db ./my.json list`)
2. the `TALLY_DB` environment variable
3. `$XDG_DATA_HOME/tally/expenses.json`, or `~/.local/share/tally/expenses.json`

Writes are atomic (temporary file, `fsync`, rename). A corrupt database is
reported and never overwritten. There is no file locking, so run one `tally`
at a time per database.

## Development

```sh
uv sync
uv run ruff check
uv run ruff format --check
uv run mypy src
uv run pytest --cov=tally --cov-report=term-missing --cov-fail-under=85
```

Layout: `src/tally/models.py` (Expense and validation), `storage.py` (JSON
store), `report.py` (totals and tables), `cli.py` (argparse commands),
`tests/` (pytest). See `AGENTS.md` for the contribution workflow.
