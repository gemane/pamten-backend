"""The scrapers import no API router (`importlinter.toml`, findings item 403).
Import Linter checks the code in CI's Lint job, and refuses an exception that
matches nothing any more. These tests hold the rule itself: no new exception,
no way round it, and a job that runs it."""
import tomllib
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent

#: the imports that were there when the rule was made (2026-12-26)
KNOWN = {
    "app.scraper.ondemand -> app.routers.search",
    "app.scraper.proxy_write -> app.routers.search",
    "app.scraper.runner_sec -> app.routers.search",
    "app.scraper.runner_sec_filings -> app.routers.search",
    "app.scraper.runner -> app.routers.search",
    "app.scraper.statement_overlaps -> app.routers.search",
    "app.scraper.graph_writer -> app.routers.persons",
    "app.scraper.person_proof -> app.routers.persons",
    "app.person_evidence -> app.routers.persons",
    "app.person_evidence -> app.routers.search",
    "app.same_person -> app.routers.persons",
}


def _contract() -> dict:
    config = tomllib.loads((BACKEND / "importlinter.toml").read_text())
    [contract] = [c for c in config["contracts"] if c["id"] == "scraper-routers"]
    return contract


def test_no_exception_is_added():
    new = set(_contract()["ignored_imports"]) - KNOWN
    assert not new, "move the function out of the router instead (docs/development.md)"


def test_the_rule_covers_every_scraper_every_router_and_the_detours():
    contract = _contract()
    assert contract["type"] == "forbidden"
    assert contract["source_modules"] == ["app.scraper"] and contract["forbidden_modules"] == ["app.routers"]
    # each of these would let an import pass that is no exception on the list
    assert not {"allow_indirect_imports", "allowed_imports", "ignore_imports", "as_packages",
                "unmatched_ignored_imports_alerting"} & set(contract)


def test_the_lint_job_checks_the_rule_with_the_locked_linter():
    ci = (BACKEND.parent / ".github/workflows/ci.yml").read_text()
    lint = ci.split("\n  lint:\n")[1].split("\n  audit:\n")[0]
    assert "cd backend && lint-imports" in lint
    assert "pip install -c backend/requirements-dev.txt ruff import-linter" in lint
