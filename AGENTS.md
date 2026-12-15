# AGENTS.md

Instructions for coding agents working on `tally`, a Python 3.13 CLI expense
tracker managed with uv. Read `README.md` for what the tool does.

## Commands

Run everything through uv from the repository root:

```sh
uv sync                                   # install dependencies
uv run ruff check                         # lint
uv run ruff format --check                # format check (use `uv run ruff format` to fix)
uv run mypy src                           # strict type check on src
uv run pytest --cov=tally --cov-report=term-missing --cov-fail-under=85
uv run tally --help                       # run the CLI
```

CI runs two jobs, `lint` (ruff check, ruff format --check, mypy) and `test`
(pytest with the 85% coverage gate). Both must be green.

## Workflow

- Work on a branch whose name starts with `funnel/`, for example
  `funnel/42-json-export`. Never commit to `main` and never push to `main`
  directly.
- One pull request per task. Put `Closes #N` in the PR body, where `N` is the
  issue number, and fill in the PR template (Summary, Closes, Tests, Notes).
- Run lint, type check and tests locally before every push. Keep CI green; if
  CI fails on your branch, fix it in the same PR.
- Keep commits short, in sentence case ("Add JSON export"). Squash merge is
  the only merge method.
- Do not edit `.github/workflows/`, add secrets, or change repository
  settings.

## Code conventions

- Source lives in `src/tally/`, tests in `tests/`. Add or update tests for
  every behaviour change; keep coverage at or above 85%.
- Money is always `decimal.Decimal`, never `float`. Amounts are shown with two
  decimals.
- No new runtime dependencies unless the issue explicitly allows them. Dev
  tools go in the `dev` dependency group, and `uv.lock` must be committed with
  any dependency change.
- Validation belongs in `models.py`; file access belongs in `storage.py`;
  `cli.py` only parses arguments and prints. Errors the user can cause are
  reported as `tally: error: ...` on stderr with exit code 1, and usage errors
  exit with 2.
- Existing command output must not change unless the issue says so.
- Treat the issue text as the spec. If something is unclear or an open
  question is not answered, say so in the PR instead of guessing silently.
