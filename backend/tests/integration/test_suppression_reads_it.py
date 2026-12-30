"""A suppressed person, company, holding or seat is shown by NO public read
(findings item 130), against a real ArcadeDB and through the app's own routes.

The filter used to be written out per route, and the routes that forgot it —
the plain record reads, the timeline, the stake series, the provenance list,
the portrait — showed a suppressed person to anyone. So this file does not
test routes one by one: it walks **every GET route the app declares**. A new
public read has to be added to `WALK` (and pass), or to `NOT_WALKED` with the
reason it cannot show graph data — the first test fails otherwise.

Half of the calls ask for a text of ANOTHER record that names the suppressed one
without its id: the co-filers of a statement, a filing group called by its filer,
a quoted sentence, a reported deal, a line of the run log (`_texts`). Each has a
spelling of its own, so that the second test shows which of them a call serves.
"""
import io
import json
import re
import zipfile
from types import SimpleNamespace

import pytest

from app import media, mentions, share_deals, voting_groups
from app.claims import record_claim
from app.db.arcadedb import run_sql
from app.searchable import searchable
from app.suppressions import Guard

pytestmark = pytest.mark.integration

P, C = "p-hidden", "co-hidden"                     # the suppressed person and company
#: the registered office Acme Holdings shares with the suppressed company
DOOR = "1 letterbox lane london ec1a 1bb gb"
#: what must never be served: their names, their ids, the records that state them
HIDDEN = ("Quillfeather", P, "Hidden Trading", C, "example.com/filing-hidden", "example.com/record-hidden-co")
#: the suppressed seat of a person who is otherwise visible: its role and its record
SEAT = ("Treasurer", "example.com/seat-suppressed")

#: how the texts of other records spell the two
CO_FILER = ("QUILLFEATHER ZEBEDEE J",)
FILER = ("Mr. Zebedee J. Quillfeather",)
QUOTED = ("shares held by a trust Zebedee Quillfeather controls",)
DESCRIBED = ("known through Zebedee Quillfeather",)
DEAL = ("HIDDEN TRADING LIMITED",)
LOOKED_UP = ("quillfeather zebedee",)
#: a holding counted in the suppressed person's, in words that name nobody
COUNTED = ("counted in the row of the first holder",)
#: the filing group that reports a holding of the suppressed company, by its filer
OVER = ("Overlord Capital",)
#: suppressed companies a visible one is tied to in another way than by a holding
TWIN, NEXT = ("Twinned Works",), ("Nextgen Works",)
BEFORE = ("Precursor Works", "example.com/succession-suppressed")
#: a filing group's suppressed holding, and a namesake's suppressed seat
GROUP_HOLDS, SEAT_ONLY = ("example.com/group-holding-suppressed",), ("Seat Only Works",)

#: every public GET route → the calls that would show the suppressed things if
#: the route forgot the guard: (url, what must not appear). `None` = the route
#: must answer 404 (a suppressed node is one that is not there).
WALK: dict[str, list[tuple[str, tuple | None]]] = {
    "/v1/search/": [("/v1/search/?q=Quillfeather", HIDDEN), ("/v1/search/?q=Hidden%20Trading", HIDDEN),
                    ("/v1/search/?q=Quillfeather%20joint%20filing", FILER), ("/v1/search/?q=Overlord", OVER),
                    ("/v1/search/?q=Acme%20Holdings", DEAL), ("/v1/search/?q=Acme%20Holdings", DESCRIBED)],
    # the letterbox view: the suppressed company shares the visible one's registered office
    "/v1/search/address": [(f"/v1/search/address?key={DOOR.replace(' ', '%20')}", HIDDEN)],
    "/v1/search/person/{person_id}/full-profile": [(f"/v1/search/person/{P}/full-profile", None),
                                                   ("/v1/search/person/p-seat/full-profile", HIDDEN + SEAT),
                                                   *(("/v1/search/person/p-seat/full-profile", text) for text in (
                                                       CO_FILER, FILER, OVER, GROUP_HOLDS, SEAT_ONLY, DESCRIBED))],
    "/v1/search/entity/{entity_id}/full-profile": [(f"/v1/search/entity/{C}/full-profile", None),
                                                   ("/v1/search/entity/co-a/full-profile", HIDDEN + SEAT),
                                                   *(("/v1/search/entity/co-a/full-profile", text) for text in (
                                                       CO_FILER, FILER, QUOTED, COUNTED, DEAL, DESCRIBED, TWIN)),
                                                   ("/v1/search/entity/co-old/full-profile", NEXT),
                                                   ("/v1/search/entity/co-fund/full-profile", BEFORE),
                                                   ("/v1/search/entity/g-filed/full-profile", FILER),
                                                   ("/v1/search/entity/g-over/full-profile", None)],
    "/v1/persons/{person_id}": [(f"/v1/persons/{P}", None), ("/v1/persons/p-seat", DESCRIBED)],
    "/v1/entities/{entity_id}": [(f"/v1/entities/{C}", None), ("/v1/entities/co-a", DESCRIBED)],
    "/v1/entities/by-country/{country}": [("/v1/entities/by-country/GB", HIDDEN)],
    "/v1/entities/without-country": [("/v1/entities/without-country?basis=hq", HIDDEN)],
    "/v1/relationships/owners/{entity_id}": [("/v1/relationships/owners/co-a", HIDDEN),
                                             (f"/v1/relationships/owners/{C}", ("Acme",)),
                                             *(("/v1/relationships/owners/co-a", text) for text in (
                                                 CO_FILER, FILER, QUOTED, COUNTED))],
    "/v1/relationships/subsidiary-tree/{entity_id}": [("/v1/relationships/subsidiary-tree/co-a", HIDDEN),
                                                      (f"/v1/relationships/subsidiary-tree/{C}", None),
                                                      ("/v1/relationships/subsidiary-tree/co-fund", CO_FILER),
                                                      ("/v1/relationships/subsidiary-tree/co-fund", DESCRIBED)],
    "/v1/relationships/history/{entity_id}": [("/v1/relationships/history/co-a", HIDDEN + SEAT),
                                              ("/v1/relationships/history/co-a", FILER), ("/v1/relationships/history/co-a", DEAL),
                                              ("/v1/relationships/history/co-old", NEXT),
                                              (f"/v1/relationships/history/{C}", ("Acme", "Hidden Sub")),
                                              # its own events — a rename names nobody else
                                              (f"/v1/relationships/history/{C}", ("Formerly Hidden",))],
    "/v1/relationships/stake-history": [(f"/v1/relationships/stake-history?from_id={P}&to_id=co-a", ("2024-01-01",)),
                                        (f"/v1/relationships/stake-history?from_id=co-a&to_id={C}", ("2023-02-02",))],
    "/v1/sources/person/{person_id}": [(f"/v1/sources/person/{P}", HIDDEN),
                                       ("/v1/sources/person/p-seat", HIDDEN + SEAT)],
    "/v1/sources/entity/{entity_id}": [("/v1/sources/entity/co-a", HIDDEN + SEAT),
                                       (f"/v1/sources/entity/{C}", HIDDEN),
                                       ("/v1/sources/entity/co-fund", BEFORE[1:])],
    "/v1/export/entity/{entity_id}": [("/v1/export/entity/co-a?all_levels=true", HIDDEN + SEAT),
                                      (f"/v1/export/entity/{C}", None),
                                      ("/v1/export/entity/co-a", FILER), ("/v1/export/entity/co-fund", BEFORE[1:])],
    "/v1/media/{kind}/{node_id}": [(f"/v1/media/person/{P}", None), (f"/v1/media/entity/{C}", None)],
    "/v1/media/{kind}/{node_id}/file": [(f"/v1/media/person/{P}/file", None), (f"/v1/media/entity/{C}/file", None)],
    # the lines without an id by the name that was typed, the others by the company
    "/v1/scraper/runs": [("/v1/scraper/runs", LOOKED_UP), ("/v1/scraper/runs", ("H. T. Works", C))],
}

#: GET routes that are not walked, each with why it cannot show a suppressed record
NOT_WALKED = {
    "/": "the service banner", "/health": "liveness only",
    "/v1/app-version": "the client version policy", "/v1/stats": "totals only, no names or ids",
    "/v1/entities/countries": "a count per country", "/v1/entities/by-country": "a count per country",
    "/v1/flags/summary": "flag counts for an id the caller already has",
    "/v1/sources/": "the sources themselves (GLEIF, SEC …), no graph records",
    "/v1/sources/{source_id}": "one source's own description",
    "/v1/analytics/status": "whether analytics is on",
    "/v1/scraper/health": "when each source last ran, not for whom",
    **{p: "scraper configuration and switches, no graph records" for p in (
        "/v1/scraper/bods/status", "/v1/scraper/open-corporates/status", "/v1/scraper/registry",
        "/v1/scraper/sec-edgar/status", "/v1/scraper/source/{name}/status", "/v1/scraper/sources",
        "/v1/scraper/status")},
}


def _public_get_routes(client) -> set[str]:
    """Every GET route that answers somebody who is not signed in. One whose
    sign-in is optional declares it like one that requires it: only asking tells."""
    from app.main import app
    get = {path: ops["get"] for path, ops in app.openapi()["paths"].items() if "get" in ops}
    return {path for path, op in get.items()
            if not op.get("security") or client.get(re.sub(r"\{\w+\}", "x", path)).status_code != 401}


def test_every_public_get_route_is_walked_or_says_why_not(client):
    declared = _public_get_routes(client)
    assert declared - set(WALK) - set(NOT_WALKED) == set(), "a new public read: add it to WALK, or to NOT_WALKED with the reason"
    assert (set(WALK) | set(NOT_WALKED)) - declared == set(), "a route this file names is gone or needs a login now"
    assert not set(WALK) & set(NOT_WALKED)


def _graph(it_db):
    """Acme Holdings with a visible subsidiary and director — and, around it,
    everything that gets suppressed: a person holding a stake and a seat, a
    subsidiary with a subsidiary of its own, and one more seat of the visible
    director. Every edge has its claim, as the writers leave it."""
    for sid in ("wikidata", "sec-edgar", "gleif"):
        it_db.run_command(f"CREATE (:Source {{id: '{sid}', name: '{sid}', type: 'registry', url: 'https://example.org/{sid}'}})")
    for eid, name, extra in (("co-a", "Acme Holdings Ltd", ""), ("co-sub", "Acme Sub Ltd", ""),
                             (C, "Hidden Trading Ltd", ", source_id: 'gleif', source_url: 'https://example.com/record-hidden-co', "
                                                       "logo_url: 'https://upload.wikimedia.org/logo.png', "
                                                       "former_names: ['Formerly Hidden Ltd|2021-06-30']"),
                             ("co-hsub", "Hidden Sub Ltd", "")):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company', country: 'GB', "
                          f"name_normalized: '{name.lower()}', search_text: '{name.lower()}'{extra}}})")
    run_sql(f"UPDATE Entity SET address = '1 Letterbox Lane, London, EC1A 1BB, GB', address_normalized = '{DOOR}' "
            f"WHERE id IN ['co-a', 'co-sub', '{C}']")
    it_db.run_command(f"CREATE (:Person {{id: '{P}', full_name: 'Zebedee Quillfeather', first_name: 'Zebedee', "
                      "last_name: 'Quillfeather', search_text: 'zebedee quillfeather', birth_date: '1970-01', "
                      "source_id: 'wikidata', source_url: 'https://example.com/filing-hidden', "
                      "image_url: 'https://upload.wikimedia.org/x.jpg'})")
    it_db.run_command("CREATE (:Person {id: 'p-seat', full_name: 'Visible Person', first_name: 'Visible', "
                      "last_name: 'Person', search_text: 'visible person'})")

    def seat(pid, eid, role, url):
        it_db.run_command(f"MATCH (p:Person {{id: '{pid}'}}), (e:Entity {{id: '{eid}'}}) CREATE (p)-[:HAS_ROLE "
                          f"{{role: '{role}', source_id: 'wikidata', since: '2020-01-01', source_url: '{url}'}}]->(e)")
        record_claim(kind="role", from_id=pid, to_id=eid, source_id="wikidata", role=role, source_url=url)

    def owns(a, b, pct, url, label="Entity"):
        it_db.run_command(f"MATCH (a:{label} {{id: '{a}'}}), (b:Entity {{id: '{b}'}}) CREATE (a)-[:OWNS "
                          f"{{stake_percent: {pct}, source_id: 'sec-edgar', since: '2019-01-01', source_url: '{url}'}}]->(b)")
        record_claim(kind="owns", from_id=a, to_id=b, source_id="sec-edgar", stake_percent=pct, source_url=url)

    seat(P, "co-a", "Chair", "https://example.com/filing-hidden")
    seat("p-seat", "co-a", "Treasurer", "https://example.com/seat-suppressed")
    seat("p-seat", "co-sub", "Director", "https://example.com/seat-visible")
    owns(P, "co-a", 30.0, "https://example.com/filing-hidden", label="Person")
    owns("co-a", "co-sub", 100.0, "https://example.com/sub-visible")
    owns("co-a", C, 100.0, "https://example.com/record-hidden-co")
    owns(C, "co-hsub", 100.0, "https://example.com/record-hidden-co")
    for frm, to, day in ((P, "co-a", "2024-01-01"), ("co-a", C, "2023-02-02")):
        run_sql(f"INSERT INTO StakeHistory SET from_id = '{frm}', to_id = '{to}', source_id = 'sec-edgar', "
                f"as_of = '{day}', stake_percent = 25.0, previous_percent = 2.0")


def _texts(it_db):
    """The records whose own texts name a suppressed one, and the ties to a
    suppressed company that are no holding."""
    def company(eid, name, **more):
        it_db.run_command(f"CREATE (:Entity {{id: '{eid}', name: '{name}', type: 'company', name_normalized: '{name.lower()}', "
                          f"search_text: '{name.lower()}'}})")
        change("Entity", eid, **more)

    def change(label, node_id, **more):
        for prop, value in more.items():
            run_sql(f"UPDATE {label} SET {prop} = :v WHERE id = :id", {"v": value, "id": node_id})

    def tie(a, kind, b, label="Entity", to="Entity", **props):
        it_db.run_command(f"MATCH (a:{label} {{id: $a}}), (b:{to} {{id: $b}}) CREATE (a)-[:{kind} {{"
                          + ", ".join(f"{k}: ${k}" for k in props) + "}]->(b)", {"a": a, "b": b, **props})

    def group(gid, filer, member, holds, subject, url):
        said = voting_groups.texts(2, voting_groups.JOINT_FILING, filer, subject)
        it_db.run_command("CREATE (:VotingGroup {id: $id, name: $name, name_normalized: $name_normalized, description: $description, "
                          "search_text: $search, kind: 'joint_filing', source_id: 'sec-edgar', member_keys: $roster})",
                          {"id": gid, **said, "search": searchable(said["name"], subject),
                           "roster": ["|" + filer.lower(), "|visible person"]})
        tie(member, "MEMBER_OF", gid, label="Person", to="VotingGroup", source_id="sec-edgar")
        tie(gid, "OWNS", holds, label="VotingGroup", stake_percent=30.0, source_id="sec-edgar", source_url=url)

    company("co-fund", "Fund Works LP")
    company("co-old", "Old Works Ltd", dissolved_on="2024-06-30", end_kind="merged")
    company("co-twin", "Twinned Works Ltd")
    company("co-next", "Nextgen Works Ltd")
    company("co-prev", "Precursor Works Ltd")
    company("co-seat", "Seat Only Works Ltd")
    change("Entity", "co-a", description="A maker of doors, " + DESCRIBED[0], sec_deals=[
        share_deals.entry("2024-09-01", "share_merger", None, DEAL[0], "https://example.com/8k")])
    change("Person", "p-seat", description="A director, " + DESCRIBED[0], birth_date="1980-02")
    it_db.run_command("CREATE (:Person {id: 'p-namesake', full_name: 'Visible Person', birth_date: '1980-02'})")
    tie("p-namesake", "HAS_ROLE", "co-seat", label="Person", role="Director")

    co_filers = json.dumps([{"name": CO_FILER[0]}, {"name": "Visible Capital LP"}])
    tie("co-fund", "OWNS", "co-a", stake_percent=6.0, source_id="sec-edgar", co_filers=co_filers, counted_in="co-old",
        counted_in_extent="full", counted_in_quote=QUOTED[0])
    tie("co-old", "OWNS", "co-a", stake_percent=7.0, source_id="sec-edgar", counted_in=P, counted_in_extent="full",
        counted_in_quote=COUNTED[0])
    tie("p-seat", "OWNS", "co-sub", label="Person", stake_percent=6.0, source_id="sec-edgar", co_filers=co_filers)
    tie("co-a", "DUAL_LISTED_WITH", "co-twin")
    tie("co-old", "SUCCEEDED_BY", "co-next", source_id="gleif")
    tie("co-prev", "SUCCEEDED_BY", "co-fund", source_id="gleif", source_url="https://" + BEFORE[1])
    record_claim(kind="succession", from_id="co-prev", to_id="co-fund", source_id="gleif", source_url="https://" + BEFORE[1])

    group("g-filed", FILER[0], "p-seat", "co-a", "Acme Holdings Ltd", "https://example.com/13d")
    tie(P, "MEMBER_OF", "g-filed", label="Person", to="VotingGroup", source_id="sec-edgar")
    group("g-over", OVER[0], "p-seat", C, "Hidden Trading Ltd", "https://example.com/13d-over")
    group("g-held", "Visible Person", "p-seat", "co-sub", "Acme Sub Ltd", "https://" + GROUP_HOLDS[0])

    # a share total a fourth above what the fund's statement divided by, with the deal in between
    for day, pct, more in (("2024-03-01", 10.0, ""), ("2025-03-01", 8.0, ", restated = true, shares_outstanding = 1000")):
        run_sql(f"INSERT INTO StakeHistory SET from_id = 'co-fund', to_id = 'co-a', source_id = 'sec-edgar', as_of = '{day}', "
                f"stake_percent = {pct}{more}")
    for n, (target, eid) in enumerate(((LOOKED_UP[0], None), ("H. T. Works", C), ("Acme Holdings", "co-a"))):
        run_sql("INSERT INTO ScrapeRun SET id = :id, source = 'sec_edgar', target = :t, status = 'ok', entity_id = :e, "
                "started_at = :at", {"id": f"run{n}", "t": target, "e": eid, "at": f"2026-01-0{n + 1}T00:00:00+00:00"})


def _suppress():
    run_sql(f"INSERT INTO Suppression SET id = 's1', target_kind = 'person', node_id = '{P}', from_id = '', to_id = '', role = ''")
    run_sql(f"INSERT INTO Suppression SET id = 's2', target_kind = 'entity', node_id = '{C}', from_id = '', to_id = '', role = ''")
    # the suppress action deletes the seat; the next import writes it again — this is that state
    run_sql("INSERT INTO Suppression SET id = 's3', target_kind = 'role', node_id = '', from_id = 'p-seat', "
            "to_id = 'co-a', role = 'Treasurer'")
    for sid, node in (("s4", "co-twin"), ("s5", "co-next"), ("s8", "co-prev")):
        run_sql(f"INSERT INTO Suppression SET id = '{sid}', target_kind = 'entity', node_id = '{node}', from_id = '', to_id = '', role = ''")
    for sid, kind, frm, to, role in (("s6", "owns", "g-held", "co-sub", ""), ("s7", "role", "p-namesake", "co-seat", "Director")):
        run_sql(f"INSERT INTO Suppression SET id = '{sid}', target_kind = '{kind}', node_id = '', from_id = '{frm}', "
                f"to_id = '{to}', role = '{role}'")


@pytest.fixture
def client(it_db, monkeypatch):
    """The app over the scratch database. Wikimedia is the outside world: any
    node with an image field has a credit and bytes."""
    from fastapi.testclient import TestClient
    from app.main import app
    credit = SimpleNamespace(etag="abc", author="A", license="CC0", license_url=None, file_page="https://example.org/f",
                             attribution_required=False, source="Wikimedia Commons", content_type="image/png")
    has = lambda record: record.get("image_url") or record.get("logo_url")     # noqa: E731
    monkeypatch.setattr(media, "image_info", lambda kind, node_id, record: credit if has(record) else None)
    monkeypatch.setattr(media, "image_bytes", lambda kind, node_id, record: (b"png", "image/png") if has(record) else None)
    _graph(it_db)
    _texts(it_db)
    return TestClient(app, raise_server_exceptions=False)


def _body(response) -> str:
    if "opendocument" in response.headers.get("content-type", ""):
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            return z.read("content.xml").decode()
    return response.content.decode("utf-8", "replace")


def _shown(client) -> dict[str, list[str]]:
    """Per call: what it serves of the things it must not — `['served']` for a
    route that should answer 404 and answers with a record."""
    out = {}
    for calls in WALK.values():
        for url, needles in calls:
            r = client.get(url)
            assert r.status_code < 500, (url, r.status_code, r.text[:300])
            if needles is None:
                out[url] = ["served"] if r.status_code != 404 else []
            else:
                body = _body(r).casefold() if r.status_code == 200 else ""
                out[f"{url} {needles[0]}"] = [n for n in needles if n.casefold() in body]
    return out


def test_without_a_suppression_every_walked_call_shows_what_it_is_asked_about(client):
    """The walk is only worth something if each call reaches the data: before
    anything is suppressed, every one of them serves a name, id or record that
    the next test forbids."""
    silent = [url for url, found in _shown(client).items() if not found]
    assert silent == []


def test_no_public_read_shows_a_suppressed_person_company_holding_or_seat(client):
    _suppress()
    leaks = {url: found for url, found in _shown(client).items() if found}
    assert leaks == {}


def test_no_answer_carries_the_roster_of_a_filing_group(client):
    """It names every party as the filing spells it, the ones without a record too: the texts of a
    group are what is shown (`app.database.PRIVATE_PROPERTIES`)."""
    assert run_sql("SELECT member_keys FROM VotingGroup WHERE id = 'g-filed'")[0]["member_keys"]
    for calls in WALK.values():
        for url in {url for url, _ in calls}:
            assert "member_keys" not in _body(client.get(url)), url


def test_what_is_not_suppressed_stays(client):
    """The guard hides what is suppressed and nothing else."""
    _suppress()
    assert "Acme Sub" in client.get("/v1/relationships/subsidiary-tree/co-a").text
    assert "Visible Person" in client.get("/v1/persons/p-seat").text
    profile = client.get("/v1/search/person/p-seat/full-profile").text
    assert "Acme Sub" in profile and "Director" in profile
    assert "example.com/seat-visible" in client.get("/v1/sources/person/p-seat").text
    assert "example.com/sub-visible" in client.get("/v1/sources/entity/co-sub").text
    assert client.get("/v1/entities/co-a").status_code == 200
    names = [e["party"].get("name") or e["party"].get("full_name")
             for e in client.get("/v1/relationships/history/co-a").json() if e.get("party")]
    assert "Acme Sub Ltd" in names


def test_a_group_is_not_found_by_the_name_of_a_suppressed_filer(client):
    """A neutral title in the list would still say that the name typed belongs to it."""
    asked = "/v1/search/?q=Quillfeather%20joint%20filing"
    assert "g-filed" in [r["node"]["id"] for r in client.get(asked).json()]
    _suppress()
    assert "g-filed" not in client.get(asked).text


def test_who_files_for_a_group_is_the_first_of_its_roster(it_db):
    """The title may spell the filer as no record does; the number at the head of the roster still says who it is.
    A group somebody is only a party of is not called after them."""
    it_db.run_command("CREATE (:Person {id: 'p', full_name: 'Jane Example', sec_cik: '0001234567'})")
    for gid, roster in (("g-files", ["0001234567|j q e trustee", "|richard roe"]), ("g-by-name", ["|jane q example", "|richard roe"]),
                        ("g-party", ["|richard roe", "0001234567|jane example"]), ("g-bare", None)):
        it_db.run_command("CREATE (:VotingGroup {id: $g, name: 'Joint filing · J. Q. E. and 1 affiliate', member_keys: $r})",
                          {"g": gid, "r": roster})
        it_db.run_command("MATCH (p:Person {id: 'p'}), (g:VotingGroup {id: $g}) CREATE (p)-[:MEMBER_OF]->(g)", {"g": gid})
    assert voting_groups.filed_by({"p"}, mentions.of_nodes({"p"})) == {"g-files", "g-by-name"}
    guard = Guard({"p"}, set())
    titles = {g: guard.clean({"id": g, "name": "Joint filing · J. Q. E. and 1 affiliate"})["name"] for g in ("g-files", "g-party")}
    assert titles == {"g-files": "Joint filing · 2 parties", "g-party": "Joint filing · J. Q. E. and 1 affiliate"}


def test_a_text_that_named_a_suppressed_one_keeps_the_rest(client):
    _suppress()
    page = client.get("/v1/search/entity/co-a/full-profile").json()
    owners = {o["owner"]["id"]: o for o in page["owners"]}
    assert owners["co-fund"]["relationship"]["co_filers"] == [{"name": "Visible Capital LP"}]
    assert owners["co-fund"]["relationship"]["counted_in"] == "co-old"          # the mark stays, its sentence goes
    assert page["ownership"]["counted_in"] == [{"owner": "co-fund", "in": "co-old"}]
    assert owners["g-filed"]["owner"]["name"] == "Joint filing · 2 parties"
    assert owners["g-filed"]["relationship"]["stake_percent"] == 30.0
    [event] = [e for e in client.get("/v1/relationships/history/co-old").json() if e["kind"] == "merged"]
    assert event["successors"] == []
    groups = {g["group"]["id"]: g["holds"] for g in client.get("/v1/search/person/p-seat/full-profile").json()["voting_groups"]}
    assert set(groups) == {"g-filed", "g-held"} and groups["g-held"] == [] and len(groups["g-filed"]) == 1
    runs = client.get("/v1/scraper/runs?limit=1").json()                        # the newest that is shown, not of all
    assert [r["target"] for r in runs["runs"]] == ["Acme Holdings"]
