"""The modules everybody imports import none of them (findings item 402).

`mapper.py` took one helper from `sec_ex21.py`, inside a function, and that line
closed a circle: 67 of 164 modules imported each other, the readers, the writers
and the API's routers among them. An import inside a function is an import all
the same, so every one counts here, at any depth."""
import ast
from pathlib import Path

import pytest

import app

BACKEND = Path(app.__file__).parent.parent

#: what each may import of the app; a helper that needs more stands above them
ALLOWED = {
    "app.share_class": set(),
    "app.scraper.countries": set(),
    "app.scraper.cusip": set(),
    "app.scraper.mapper": {"app.models.relationship"},
    "app.scraper.officer_title": set(),
    "app.scraper.group_members": {"app.scraper.mapper", "app.scraper.sec_client"},
}


def _file(module):
    return BACKEND / (module.replace(".", "/") + ".py")


def _imports(source):
    """The app's modules a source text imports, inside its functions too."""
    out = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names if a.name.split(".")[0] == "app"}
        elif isinstance(node, ast.ImportFrom):
            assert not node.level, "a relative import: name the module"
            if node.module.split(".")[0] == "app":
                out |= {full if _file(full := f"{node.module}.{a.name}").exists() else node.module for a in node.names}
    return out


@pytest.mark.parametrize("module", ALLOWED)
def test_a_module_at_the_bottom_imports_nothing_above_it(module):
    assert _imports(_file(module).read_text()) == ALLOWED[module]


def test_an_import_inside_a_function_counts():
    source = "def key(name):\n    from app.scraper import sec_ex21\n    from app.scraper.runner import db\n    import app.claims\n"
    assert _imports(source) == {"app.scraper.sec_ex21", "app.scraper.runner", "app.claims"}
