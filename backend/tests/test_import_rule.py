"""Which module may import which.

The scrapers import no API router (`importlinter.toml`, findings item 403): Import
Linter checks the code in CI's Lint job, the tests here hold the rule itself: no
exception, no way round it, and a job that runs it.

No module imports itself through others (findings item 409): that is checked here, on
the graph Import Linter builds. Its own contract against cycles compares packages, and
`app` and `app.scraper` use each other's modules by design."""
import tomllib
from pathlib import Path

import grimp

BACKEND = Path(__file__).resolve().parent.parent


def _contract() -> dict:
    config = tomllib.loads((BACKEND / "importlinter.toml").read_text())
    [contract] = [c for c in config["contracts"] if c["id"] == "scraper-routers"]
    return contract


def test_there_is_no_exception():
    # eleven when the rule was made; the last seven went when search and profile left the router (item 407)
    assert not _contract().get("ignored_imports"), "move the function out of the router instead (docs/development.md)"


def test_the_rule_covers_every_scraper_every_router_and_the_detours():
    contract = _contract()
    assert contract["type"] == "forbidden"
    assert contract["source_modules"] == ["app.scraper"] and contract["forbidden_modules"] == ["app.routers"]
    # each of these would let an import pass
    assert not {"allow_indirect_imports", "allowed_imports", "ignore_imports", "as_packages",
                "unmatched_ignored_imports_alerting"} & set(contract)


def test_the_lint_job_checks_the_rule_with_the_locked_linter():
    ci = (BACKEND.parent / ".github/workflows/ci.yml").read_text()
    lint = ci.split("\n  lint:\n")[1].split("\n  audit:\n")[0]
    assert "cd backend && lint-imports" in lint
    assert "pip install -c backend/requirements-dev.txt ruff import-linter" in lint


def _circles(package: str) -> list[str]:
    """Every import that closes a circle, each with its shortest way back; an import inside a function counts."""
    graph = grimp.build_graph(package, cache_dir=None)

    def step(importer: str, imported: str) -> str:
        lines = sorted({d["line_number"] for d in graph.get_import_details(importer=importer, imported=imported)})
        return f"{importer} (line {lines[0]})" if lines else importer

    found = {}
    for importer in graph.modules:
        for imported in graph.find_modules_directly_imported_by(importer):
            back = graph.find_shortest_chain(importer=imported, imported=importer)
            if back:
                chain = (importer, *back)
                found[frozenset(chain)] = " -> ".join([*(step(a, b) for a, b in zip(chain, chain[1:])), importer])
    return sorted(found.values(), key=lambda c: (c.count("->"), c))


def test_no_module_imports_itself_through_others():
    circles = _circles("app")
    assert not circles, ("move what both sides need into a module below them (docs/development.md); "
                         f"{len(circles)} circle(s), the shortest first:\n" + "\n".join(circles[:10]))


def test_the_check_sees_an_import_inside_a_function(tmp_path, monkeypatch):
    package = tmp_path / "circlesample"
    package.mkdir()
    for name, code in {"__init__": "", "low": "def f():\n    from circlesample.high import g\n    return g()\n",
                       "middle": "from circlesample import low\n", "high": "import circlesample.middle\ndef g(): ...\n",
                       "apart": "from circlesample import high\n"}.items():
        (package / f"{name}.py").write_text(code)
    monkeypatch.syspath_prepend(tmp_path)
    [circle] = _circles("circlesample")
    assert circle.count("->") == 3 and "circlesample.low (line 2)" in circle
    assert "apart" not in circle                      # it uses the circle, it is not in it
