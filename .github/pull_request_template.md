<!-- One topic, against `develop`. The rules: CONTRIBUTING.md -->

## What was wrong or missing, and how one can tell

## What changes, and what stays on purpose

## Checked

- [ ] `python -m pytest tests -n auto`, `ruff check .` and `lint-imports --no-cache` pass
- [ ] a test fails without this change
- [ ] a new or changed statement, or a write to the graph, has a test in `tests/integration`
- [ ] the page under `docs/` says what is true now
