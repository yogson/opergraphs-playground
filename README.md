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
tally report --format json                              # machine-readable report
tally report --format csv                               # flat CSV report
tally report --format json --output report.json         # write to a file instead of stdout
tally budget set food 250                               # monthly budget per category
tally budget list
tally report --budgets                                  # budget vs spent, current month
tally report --budgets --month 2026-02
tally budget report                                     # same as report --budgets
tally budget report --month 2026-02
tally recur add rent 900 --every monthly --start 2026-01-01 [--end DATE] [--note TEXT]
tally recur list
tally recur apply [--until DATE]
tally recur remove 1
tally import expenses.csv                               # add many expenses from a CSV file
```

| Command | What it does |
| --- | --- |
| `add AMOUNT CATEGORY [--note TEXT] [--date YYYY-MM-DD]` | Record an expense. Amounts are positive with at most 2 decimals. Categories are lower-cased. |
| `add ...` (budget warning) | After saving, if the category has a budget and its total for the expense's month (from `--date`, else today) is above the budget, one line is printed to stderr, e.g. `tally: warning: food is over its 2026-12 budget: spent 260.00 of 250.00 (over by 10.00)`. It is printed on every such add, not only the first; equal to the budget is not over. stdout (`Added #N: ...`), the exit code `0` and the saved expense are unchanged. `import` never warns. |
| `list [--category C] [--month YYYY-MM] [--limit N]` | Show expenses ordered by date, then id. `--limit` keeps the latest N. |
| `remove ID` | Delete one expense. Ids are never reused. |
| `report [--month YYYY-MM]` | Print the number of expenses, the grand total, and totals by category (with share) and by month. |
| `report [--month YYYY-MM] --format {text,json,csv}` | `text` (default) is the table above. `json` prints one JSON document and `csv` one CSV table (see below) to stdout. Not allowed together with `--budgets` (usage error, exit `2`). |
| `report [--month YYYY-MM] [--format F] --output PATH` | Write exactly what would go to stdout into `PATH`, replacing an existing file (the directory must exist). Stdout stays empty; on success `Wrote report to PATH` is printed to stderr and the exit code is `0`. An unwritable `PATH` gives `tally: error: ...` and exit `1`. Not allowed together with `--budgets` (usage error, exit `2`, no file created). |
| `report --budgets [--month YYYY-MM]` | Print only a table of budget, spent and remaining per budgeted category for the month (default: current). Overspent rows are marked `OVER`; the exit code stays `0`. |
| `budget set CATEGORY AMOUNT` | Set the monthly budget of a category (overwrites the old one). Stored in the optional `budgets` object of the JSON file. |
| `budget list` | Show the budgets sorted by category. |
| `budget report [--month YYYY-MM]` | Alias of `report --budgets [--month YYYY-MM]`: identical output and exit code (default month: current). An invalid month is a usage error (exit `2`). |
| `recur add CATEGORY AMOUNT --every monthly\|weekly --start DATE [--end DATE] [--note TEXT]` | Save a recurring rule in the optional `recurring` list of the JSON file and print it with its id. Same validation as `add`; `--end` before `--start` is an error (exit `1`). Rule ids are never reused (tracked by the optional `recurring_next_id`). |
| `recur list` | Show every rule (id, category, amount, frequency, start, end, note), or `No recurring rules.`. |
| `recur apply [--until DATE]` | Create the expenses due from every rule, from its start up to and including `--until` (default: today) and never after its `--end`. Weekly rules repeat every 7 days; monthly rules use the start's day of month, moved to the last day in shorter months (31 Jan, 28 Feb, 31 Mar). Each rule stores an `applied_through` watermark, saved in the same atomic write as the new expenses, so a repeat run creates nothing and an expense deleted with `remove` is not recreated. Prints one `#ID: DATE AMOUNT CATEGORY` line per expense (date, then id) and `Created: N`; prints `tally: warning: ...` on stderr once per over-budget category and month among the created expenses. |
| `recur remove ID` | Delete only the rule; expenses are not touched. An unknown id is an error (exit `1`). |
| `import PATH` | Add every row of a UTF-8 CSV file (header `date,amount,category[,note]`) as an expense, all or nothing (see below). |

### JSON report

`tally report --format json` prints one document. Every amount is a string with
two decimals and no thousands separators (never a float); `share` is the
percentage of the grand total with one decimal, as a string (as in the text
report, without the `%`).

```json
{
  "count": 3,
  "total": "1264.50",
  "by_category": [{"category": "food", "total": "1234.50", "share": "97.6"}],
  "by_month": [{"month": "2026-01", "total": "1234.50"}],
  "by_month_category": [
    {"month": "2026-01", "category": "food", "total": "1234.50"}
  ]
}
```

`by_category` is ordered by total (largest first), `by_month` chronologically
and `by_month_category` by month, then category. With no expenses (or a
`--month` without any) the output is still valid: `count` 0, `total` `"0.00"`
and empty lists.

### CSV report

`tally report --format csv` prints one header row followed by data rows, written
with Python's `csv` module (cells with commas or quotes are escaped, so the
output round-trips through any CSV reader). The columns are
`section,month,category,count,total,share`. Amounts are strings with two
decimals and no thousands separators (e.g. `1234.50`); `share` is the
percentage with one decimal, as in the JSON report. Cells that do not apply to
a section are empty.

| `section` | Filled columns | Rows |
| --- | --- | --- |
| `total` | `count`, `total` | exactly one, always first |
| `category` | `category`, `total`, `share` | by total, largest first |
| `month` | `month`, `total` | chronological |
| `month_category` | `month`, `category`, `total` | by month, then category |

```csv
section,month,category,count,total,share
total,,,3,1264.50,
category,,food,,1234.50,97.6
month,2026-01,,,1234.50,
month_category,2026-01,food,,1234.50,
```

With no expenses (or a `--month` without any) the output is the header plus the
total row `total,,,0,0.00,` and the exit code is `0`. `--format csv` together
with `--budgets` is a usage error (exit `2`).

### Importing a CSV file

`tally import PATH` reads a UTF-8 CSV file and adds one expense per row, with
the same rules as `tally add`. The first line must be exactly
`date,amount,category` or `date,amount,category,note`; any other header
(missing, renamed, extra or reordered columns) is an error.

```csv
date,amount,category,note
2026-03-01,12.50,food,lunch
2026-03-02,800,rent,
2026-03-03,4.2,Transport,"bus, tram"
```

Accepted formats:

- `date`: ISO `YYYY-MM-DD` only (`01.03.2026` is rejected).
- `amount`: positive, dot as decimal separator, at most 2 decimals, no
  thousands separators (`1234.50`, not `1,234.50`). It is stored as a
  two-decimal string, like `tally add`.
- `category`: lower-cased and trimmed, same rules as `tally add`.
- `note`: optional (empty or the whole column left out), single line, at most
  200 characters.

The import is all or nothing. If every row is valid, all of them are added
(ids continue from the next free id) and the summary is printed, exit `0`:

```
Rows read: 3
Imported: 3
Skipped: 0
```

If any row is invalid, nothing is imported and the database file is left
untouched. The summary shows `Imported: 0` plus one line per bad row with its
line number in the file (the header is line 1) and the reason, for example
`row 3: invalid date '01.03.2026': expected YYYY-MM-DD`, and the exit code is
`1`. A blank line or a row with the wrong number of cells counts as a bad row.
Rows that look like duplicates of existing expenses are imported normally,
without a warning. A header-only file imports nothing and exits `0`. A missing
or unreadable file, invalid UTF-8 or a wrong header gives `tally: error: ...`
and exit `1`. There is no `--dry-run` and no column mapping.

Exit codes: `0` success, `1` runtime error (unknown id, corrupt database,
bad CSV file), `2` usage error.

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
