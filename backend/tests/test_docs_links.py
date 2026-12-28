"""Every relative link in docs/ and in the pages beside the README leads somewhere:
the file exists, and a heading anchor names a heading of it. The documentation is
split over folders (docs/lessons/, docs/sec-edgar/), and a moved section must not
leave a link that opens nothing. A test file that a page names is there as well, and so
is a function it names behind a link to its file."""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "backend" / "tests"
PAGES = sorted([*(ROOT / "docs").rglob("*.md"), *ROOT.glob("*.md"), TESTS / "integration" / "README.md"])
LINK = re.compile(r"\]\((?!https?:|mailto:)([^)#\s]*)(?:#([^)\s]+))?\)")
#: [`file.py`](its path) (`function`, `another`): what to look at in a file
IN_FILE = re.compile(r"\]\(([^)\s]+\.py)\)\s+\((`\w+`(?:,\s+`\w+`)*)\)")


def _prose(text: str) -> str:
    """The page without its code blocks and inline code — a `](` there is an example."""
    return re.sub(r"`[^`\n]*`", "", re.sub(r"```.*?```", "", text, flags=re.S))


def _anchors(path: Path) -> set[str]:
    heads = re.findall(r"^#{1,6} (.+)$", re.sub(r"```.*?```", "", path.read_text(), flags=re.S), flags=re.M)
    return {re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", h.strip().lower())) for h in heads}


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_relative_link_resolves(page):
    for target, anchor in LINK.findall(_prose(page.read_text())):
        dest = (page.parent / target).resolve() if target else page
        assert dest.exists(), f"{target} (from {page.name})"
        if anchor and dest.suffix == ".md":
            assert anchor in _anchors(dest), f"{target}#{anchor} (from {page.name})"


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_test_file_it_names_is_there(page):
    named = set(re.findall(r"\btest_\w+\.py\b", page.read_text()))
    assert named <= {path.name for path in TESTS.rglob("test_*.py")}


def _defined_in(path: Path) -> set[str]:
    """The functions, classes and constants of a file."""
    names = set()
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {t.id for t in targets if isinstance(t, ast.Name)}
    return names


@pytest.mark.parametrize("page", PAGES, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_function_it_names_is_in_that_file(page):
    missing = [f"{name} in {file}" for file, names in IN_FILE.findall(page.read_text())
               for name in re.findall(r"\w+", names) if name not in _defined_in((page.parent / file).resolve())]
    assert missing == []


def test_the_overview_says_what_to_look_at_in_every_file():
    """docs/overview.md is the way into the code: a bare file name would leave a newcomer in 2,000 lines,
    and names in another form than `IN_FILE` would be checked by nobody."""
    page = (ROOT / "docs" / "overview.md").read_text()
    files = re.findall(r"\]\((\.\./backend/app/[^)\s]+)\)", page)
    assert len(files) > 10 and [file for file, _ in IN_FILE.findall(page)] == files
