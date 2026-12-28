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
tally budget set food 250                               # monthly budget per category
tally budget list
tally report --budgets                                  # budget vs spent, current month
tally report --budgets --month 2026-02
```

| Command | What it does |
| --- | --- |
| `add AMOUNT CATEGORY [--note TEXT] [--date YYYY-MM-DD]` | Record an expense. Amounts are positive with at most 2 decimals. Categories are lower-cased. |
| `list [--category C] [--month YYYY-MM] [--limit N]` | Show expenses ordered by date, then id. `--limit` keeps the latest N. |
| `remove ID` | Delete one expense. Ids are never reused. |
| `report [--month YYYY-MM]` | Print the number of expenses, the grand total, and totals by category (with share) and by month. |
| `report --budgets [--month YYYY-MM]` | Print only a table of budget, spent and remaining per budgeted category for the month (default: current). Overspent rows are marked `OVER`; the exit code stays `0`. |
| `budget set CATEGORY AMOUNT` | Set the monthly budget of a category (overwrites the old one). Stored in the optional `budgets` object of the JSON file. |
| `budget list` | Show the budgets sorted by category. |

Exit codes: `0` success, `1` runtime error (unknown id, corrupt database),
`2` usage error.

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
