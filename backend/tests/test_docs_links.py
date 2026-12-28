"""Every relative link in docs/ and in the pages beside the README leads somewhere:
the file exists, and a heading anchor names a heading of it. The documentation is
split over folders (docs/lessons/, docs/sec-edgar/), and a moved section must not
leave a link that opens nothing. A test file that a page names is there as well."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "backend" / "tests"
PAGES = sorted([*(ROOT / "docs").rglob("*.md"), *ROOT.glob("*.md"), TESTS / "integration" / "README.md"])
LINK = re.compile(r"\]\((?!https?:|mailto:)([^)#\s]*)(?:#([^)\s]+))?\)")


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
