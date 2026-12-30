"""
Unit tests for resolve_entity_id — the sequential, index-backed replacement for
the OR-based entity resolution that full-scans the Entity type on ArcadeDB.
"""
from app.entity_resolution import resolve_entity_id


def test_short_circuits_on_first_matching_field(fake_db):
    fake_db.queue([{"id": "e1"}])   # wikidata_id lookup hits immediately
    got = resolve_entity_id(fake_db, wikidata_id="Q1", sec_cik="0000320193", lei_id="HWUPKR0MPOU8FGXBT394")
    assert got == "e1"
    # only one lookup ran — it did NOT go on to the other ids
    assert len(fake_db.calls) == 1
    assert "e.wikidata_id = $v" in fake_db.calls[0][0]


def test_falls_through_to_next_field_on_miss(fake_db):
    fake_db.queue([])               # wikidata_id: no match
    fake_db.queue([{"id": "e2"}])   # lei_id: match
    got = resolve_entity_id(fake_db, wikidata_id="Q1", lei_id="HWUPKR0MPOU8FGXBT394")
    assert got == "e2"
    assert len(fake_db.calls) == 2
    assert "e.lei_id = $v" in fake_db.calls[1][0]


def test_skips_falsy_identifiers(fake_db):
    fake_db.queue([{"id": "e3"}])   # first non-empty field (register_id)
    got = resolve_entity_id(fake_db, wikidata_id=None, sec_cik="", register_id="RA000123:99")
    assert got == "e3"
    assert len(fake_db.calls) == 1
    assert "e.register_id = $v" in fake_db.calls[0][0]


def test_a_name_finds_nobody_here(fake_db):
    """A name can be several companies', and the first the database answered
    with was taken (findings item 430): whoever has only a name asks
    `graph_writer._resolve_by_name` or `register_pointer.companies_of_label`."""
    fake_db.queue([{"id": "whoever comes first"}])
    assert resolve_entity_id(fake_db, name="Acme", name_normalized="acme") is None
    assert not fake_db.calls


def test_returns_none_when_nothing_matches(fake_db):
    fake_db.queue([])
    fake_db.queue([])
    assert resolve_entity_id(fake_db, wikidata_id="Q1", lei_id="HWUPKR0MPOU8FGXBT394") is None


def test_honours_priority_order(fake_db):
    # the CIK is asked before the LEI, whatever the order they are given in
    fake_db.queue([{"id": "cik-hit"}])
    got = resolve_entity_id(fake_db, lei_id="HWUPKR0MPOU8FGXBT394", sec_cik="0000320193")
    assert got == "cik-hit"
    assert "e.sec_cik = $v" in fake_db.calls[0][0]


def test_custom_label(fake_db):
    fake_db.queue([{"id": "c1"}])
    resolve_entity_id(fake_db, label="Company", sec_cik="0000320193")
    assert "MATCH (e:Company)" in fake_db.calls[0][0]


def test_register_id_is_a_resolve_field_after_the_established_ids(fake_db):
    """The fifth hard identifier: checked after companies_house_id (established
    ids first)."""
    from app.entity_resolution import _RESOLVE_FIELDS
    fields = list(_RESOLVE_FIELDS)
    assert fields.index("register_id") == fields.index("companies_house_id") + 1

    fake_db.queue([{"id": "rid-hit"}])
    got = resolve_entity_id(fake_db, name="Acme", register_id="RA000585:07524813")
    assert got == "rid-hit"
    assert "e.register_id = $v" in fake_db.calls[0][0]
