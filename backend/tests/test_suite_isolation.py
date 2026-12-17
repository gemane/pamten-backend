"""The suite's own guards against one test's stub reaching another (findings item 293)."""
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.conftest import APP_MODULES, stubs_left_in


def test_every_module_of_the_app_is_imported_before_the_first_test():
    root = Path(__file__).resolve().parents[1] / "app"
    on_disk = set()
    for path in root.rglob("*.py"):
        parts = ("app", *path.relative_to(root).with_suffix("").parts)
        on_disk.add(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    on_disk.discard("app")
    assert on_disk and on_disk <= set(APP_MODULES)
    assert not [name for name in on_disk if name not in sys.modules]


def test_a_module_that_binds_the_database_call_keeps_the_real_one_under_a_patch():
    # the case: `maintenance` first imported while app.db.arcadedb.run_sql was patched
    import app.db.arcadedb as db
    import app.db.paging as paging
    import app.scraper.maintenance as maintenance
    with patch("app.db.arcadedb.run_sql", return_value=[]):
        import app.scraper.maintenance as again          # what `plan` does inside its patch
        assert again.run_sql is not db.run_sql           # the patch is on the defining module only
    assert maintenance.run_sql is db.run_sql and paging.run_sql is db.run_sql


def test_a_stub_left_in_a_module_is_named():
    clean, dirty = types.ModuleType("app.clean"), types.ModuleType("app.dirty")
    clean.run_sql = lambda q: []
    dirty.run_sql, dirty.other = MagicMock(), 1
    assert stubs_left_in([clean, dirty]) == ["app.dirty.run_sql"]
    assert stubs_left_in([clean]) == []
