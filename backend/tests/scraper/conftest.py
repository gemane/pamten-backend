
import pytest


@pytest.fixture(autouse=True)
def no_held_names(monkeypatch):
    """The bulk writers read, before a flush, which of their rows carry a name a
    more credible source gave (`bulk_import._held_names`, findings item 165) —
    a database read. None here; a test of the rule patches it itself."""
    from app.scraper import bulk_import
    monkeypatch.setattr(bulk_import, "_held_names", lambda ids, above: {})
