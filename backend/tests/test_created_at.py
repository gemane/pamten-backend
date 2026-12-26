"""`created_at` on every Entity and Person (app.created_at, 2026-10-24).

Three guarantees: every creation site stamps it, an UPSERT and a merge keep
the earlier one, and the backfill dates old nodes only from what was recorded.
"""
import pathlib
import re
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

APP = pathlib.Path(__file__).resolve().parents[1] / "app"

#: Every CREATE of an Entity or Person in the application, as a regex over the
#: source. A new writer that creates nodes some other way must be added here —
#: and must stamp created_at.
_CREATE = re.compile(r"CREATE \((?:\w+)?:(?:Entity|Person)\s*\{(?P<props>.*?)\}\)", re.S)


def _creation_sites():
    for path in sorted(APP.rglob("*.py")):
        for m in _CREATE.finditer(path.read_text()):
            yield str(path.relative_to(APP)), m.group("props")


class TestEveryCreationSiteStampsIt:
    def test_the_list_is_not_empty(self):
        assert len(list(_creation_sites())) >= 8      # 2 graph_writer, 2 runner, 2 routers, 2 federation

    def test_every_literal_create_carries_created_at(self):
        missing = [f for f, props in _creation_sites() if "created_at" not in props]
        assert missing == []

    def test_every_node_upsert_coalesces_it(self):
        """The two UPSERT creators (the bulk writer, the GLEIF delta's placeholder)
        set it only where empty — a re-import is not a birth."""
        for rel in ("scraper/bulk_import.py", "scraper/gleif_incremental.py"):
            text = (APP / rel).read_text()
            assert "created_at = COALESCE(created_at, :" in text, rel


class TestScrapePathStampsIt:
    """The real writers, DB mocked on the new-node path, the CREATE captured."""

    def _create_query(self, module_name, invoke):
        session = MagicMock()
        run_mock = MagicMock()
        run_mock.single.return_value = None
        session.run.return_value = run_mock

        @contextmanager
        def _ctx():
            yield session
        with patch(f"app.scraper.{module_name}.db.get_session", _ctx):
            invoke()
        for call in session.run.call_args_list:
            if "CREATE (" in str(call.args[0]):
                return str(call.args[0]), call.kwargs
        pytest.fail("no CREATE issued")

    def test_wikidata_entity_and_person(self):
        from app.scraper import runner
        q, kw = self._create_query("runner", lambda: runner._upsert_entity("Acme", 2000, None, None, "Q1"))
        assert "created_at: $created_at" in q and kw["created_at"].endswith("+00:00")
        q, kw = self._create_query("runner", lambda: runner._upsert_person("Ada L", None, None, "Q2"))
        assert "created_at: $created_at" in q and kw["created_at"]

    def test_name_keyed_entity_and_person(self):
        from app.scraper import graph_writer
        # the name's third tier asks the full-text index outside the session (item 62)
        with patch("app.db.arcadedb.run_sql", return_value=[]):
            q, kw = self._create_query("graph_writer", lambda: graph_writer._upsert_entity_by_name("Acme Ltd"))
        assert "created_at: $created_at" in q and kw["created_at"]
        q, kw = self._create_query("graph_writer", lambda: graph_writer._upsert_person_by_name("Jane Doe"))
        assert "created_at: $created_at" in q and kw["created_at"]


class TestBulkWriter:
    @pytest.mark.usefixtures("fake_arcadedb")   # its helpers query past the mock (item 52)
    def test_every_node_flush_sets_it_once(self):
        from app.scraper.bulk_import import _BatchWriter
        flushes: list = []
        with patch("app.scraper.bulk_import.run_sqlscript",
                   side_effect=lambda script, params=None: flushes.append((script, params))):
            b = _BatchWriter(batch_size=100)
            b.entity("lei:1", {"name": "A"})
            b.entity("lei:2", {"name": "B"})
            b.person("p:1", {"full_name": "C"})
            b.flush()
        script = "\n".join(s for s, _ in flushes)
        assert script.count("created_at = COALESCE(created_at, :created_at__") == 3   # both labels
        entity_params = flushes[0][1]
        assert entity_params["created_at__0"] == entity_params["created_at__1"]
        assert "created_at = :" not in script            # never a plain overwrite


class TestMergeKeepsTheEarlier:
    def test_entity_merge_takes_the_older_birth(self):
        from app.scraper.maintenance import _merge_entity_props
        keep = {"id": "k", "name": "A", "created_at": "2026-03-01T00:00:00+00:00"}
        dead = {"id": "d", "name": "A", "created_at": "2025-01-01T00:00:00+00:00"}
        assert _merge_entity_props(keep, dead)["created_at"] == "2025-01-01T00:00:00+00:00"
        assert "created_at" not in _merge_entity_props(dead, keep)     # keep already the older
        assert _merge_entity_props({"id": "k", "name": "A"}, dead)["created_at"] == dead["created_at"]
        assert "created_at" not in _merge_entity_props(keep, {"id": "d", "name": "A"})

    def test_the_rule_is_decided_in_python_not_cypher(self):
        """ArcadeDB's Cypher coerces a datetime-looking string when it compares
        it (`$a < e.created_at` is null), so the earlier-of-two lives in Python
        and both merges call it."""
        import inspect
        from app.created_at import earliest
        from app import person_merge
        from app.scraper import maintenance
        assert earliest("2026-03-01T00:00:00+00:00", "2025-01-01T00:00:00+00:00") == "2025-01-01T00:00:00+00:00"
        assert earliest(None, "2025-01-01T00:00:00+00:00") == "2025-01-01T00:00:00+00:00"
        assert earliest(None, None) is None
        assert "earliest(" in inspect.getsource(person_merge._earliest_birth)
        assert "earliest(" in inspect.getsource(maintenance._merge_entity_props)
        assert "< keep.created_at" not in inspect.getsource(person_merge.merge_person_records)


