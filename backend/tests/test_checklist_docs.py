"""The new-source checklist stays a checklist: short enough to walk, with every
rule's case one working link away (docs/new-source-checklist.md, docs/lessons/).

It had grown to 289 boxes and 35,000 words in one file — a record of lessons,
no longer something anybody could tick. The rules now live in the checklist,
their cases in twelve topic files; these tests keep the two layers honest."""
import re
from pathlib import Path

import pytest

DOCS = Path(__file__).resolve().parents[2] / "docs"
CHECKLIST = DOCS / "new-source-checklist.md"
LESSONS = sorted((DOCS / "lessons").glob("*.md"))
LINK = re.compile(r"\]\((?!https?:)([^)#\s]*)(?:#([^)\s]+))?\)")


def _anchors(path: Path) -> set[str]:
    heads = re.findall(r"^#{1,6} (.+)$", path.read_text(), flags=re.M)
    return {re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", h.lower())) for h in heads}


def test_the_checklist_is_short_enough_to_walk():
    boxes = re.findall(r"^- \[ \]", CHECKLIST.read_text(), flags=re.M)
    assert 30 <= len(boxes) < 80, "a new case of an existing rule goes to docs/lessons/, not here"


def test_every_box_of_the_checklist_points_at_its_lessons():
    for box in re.split(r"\n(?=- \[ \])", CHECKLIST.read_text())[1:]:
        box = box.split("\n\n")[0]
        assert "](lessons/" in box, box[:80]


def test_every_lessons_file_is_named_by_the_checklist():
    text = CHECKLIST.read_text()
    assert len(LESSONS) >= 12
    for path in LESSONS:
        assert f"](lessons/{path.name}" in text, path.name


@pytest.mark.parametrize("path", [CHECKLIST, *LESSONS], ids=lambda p: p.name)
def test_every_link_resolves_file_and_heading(path):
    for target, anchor in LINK.findall(path.read_text()):
        if target.endswith("/"):
            assert (path.parent / target).is_dir(), target
            continue
        dest = (path.parent / target).resolve() if target else path
        assert dest.is_file(), f"{path.name}: {target}"
        if anchor and dest.suffix == ".md":
            assert anchor in _anchors(dest), f"{path.name}: {target}#{anchor}"


@pytest.mark.parametrize("path", LESSONS, ids=lambda p: p.name)
def test_a_lessons_file_lists_its_headings_and_holds_lessons(path):
    text = path.read_text()
    assert text.startswith("# Lessons: ")
    assert "](../new-source-checklist.md)" in text
    for head in re.findall(r"^## (.+)$", text, flags=re.M):
        assert f"[{head}](#" in text, head
    # how many lessons a heading holds stood beside it, kept by hand: wrong in ten of twelve files (findings item 405)
    assert not re.search(r"\]\(#[^)]*\) — \d", text)
    assert re.search(r"^- \[ \] \*\*", text, flags=re.M)
