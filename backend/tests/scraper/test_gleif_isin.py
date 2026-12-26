"""The securities bridge (findings item 71): CUSIP → US ISIN → GLEIF's LEI-ISIN
file → LEI. Identifiers, the file reader, the plan's classes and the gates; the
writes are in tests/integration/test_gleif_isin_it.py. Rows are real ones from
GLEIF's file of 2026-11-06."""
import zipfile
from datetime import date
from unittest.mock import patch

import pytest

from app.scraper import gleif_isin as gi
from app.scraper.cusip import cusip_valid

SIRIUS_LEI, SIRIUS_CUSIP, SIRIUS_ISIN = "54930055RWDMVXAGZK98", "829933100", "US8299331004"
NESTLE_LEI = "KY37LUS27QQX7BB93L28"
ROWS = [
    ("00EHHQ2ZHDCFXJCPCL46", "US92204Q1031"),
    (SIRIUS_LEI, SIRIUS_ISIN),
    (NESTLE_LEI, "US6410694060"),                  # Nestlé's ADR: the foreign issuer's LEI
    ("549300X7CW3B8850WA94", "US4642872000"),      # one iShares fund
    ("549300ZZZZZZZZZZZZ01", "US4642874329"),      # another fund of the same family
    ("029200038B4L4ZI1E579", "NGSDCBANCO00"),      # not a US ISIN
]


@pytest.fixture
def mapping(tmp_path):
    path = tmp_path / "isin-lei-20261106T081508.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("lei-isin-20261106T081508.csv", "LEI,ISIN\n" + "".join(f"{a},{b}\n" for a, b in ROWS))
    return gi.local_file(str(path))


class TestIdentifiers:
    @pytest.mark.parametrize("cusip,isin", [
        ("037833100", "US0378331005"),            # Apple
        (SIRIUS_CUSIP, SIRIUS_ISIN),
        ("641069406", "US6410694060"),            # Nestlé ADR
        ("92204Q103", "US92204Q1031"),            # a CUSIP with a letter
    ])
    def test_a_cusip_gives_its_us_isin(self, cusip, isin):
        assert gi.us_isin(cusip) == isin

    @pytest.mark.parametrize("bad", ["037833101", "03783310", "0378331000", "", None, "03783 3100"])
    def test_an_invalid_cusip_gives_none(self, bad):
        # a wrong check digit or length is no security: an ISIN from it could name another issuer
        assert cusip_valid(bad) is False and gi.us_isin(bad) is None

    def test_nine_zeros_are_no_security(self):
        # findings item 227: typed where an issuer has no CUSIP; its check digit is right
        assert cusip_valid("000000000") is False and gi.us_isin("000000000") is None
        assert cusip_valid(" 000000000 ") is False

    @pytest.mark.parametrize("real", ["000360206", "00081T108", "000375204", "02005N100", "000000018"])
    def test_zeros_inside_a_cusip_are_not_the_placeholder(self, real):
        # only the code that consists of zeros alone (the user, 2026-12-06)
        assert cusip_valid(real) is True

    def test_lower_case_is_read(self):
        assert gi.us_isin("92204q103") == "US92204Q1031"


class TestTheFile:
    def test_only_the_isins_asked_are_read(self, mapping):
        got = gi.leis_for(mapping.path, {SIRIUS_ISIN, "US0000000000"})
        assert got == {SIRIUS_ISIN: {SIRIUS_LEI}}

    def test_the_day_comes_from_gleifs_file_name(self, mapping):
        assert mapping.day == "2026-11-06"
        with pytest.raises(ValueError):
            gi.local_file("/tmp/whatever.zip")

    def test_an_unexpected_header_is_an_error_not_an_empty_answer(self, tmp_path):
        path = tmp_path / "isin-lei-20261106T081508.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("x.csv", "ISIN,LEI\nUS8299331004,54930055RWDMVXAGZK98\n")
        with pytest.raises(ValueError):
            gi.leis_for(str(path), {SIRIUS_ISIN})

    def test_the_newest_file_comes_from_gleifs_api(self):
        api = {"data": [{"attributes": {"fileName": "isin-lei-20261107T081500.zip",
                                        "uploadedAt": "2026-11-07T08:15:00Z",
                                        "downloadLink": "https://mapping.gleif.org/api/v2/isin-lei/x/download"}}]}
        with patch("app.scraper.gleif_incremental._api_json", return_value=api) as call:
            got = gi.latest_file()
        assert got == {"file_name": "isin-lei-20261107T081500.zip", "uploaded_at": "2026-11-07T08:15:00Z",
                       "url": "https://mapping.gleif.org/api/v2/isin-lei/x/download"}
        assert call.call_args.args[0] == gi.MAPPING_API

    def test_fetch_downloads_the_newest_and_drops_the_older_files(self, tmp_path):
        # the bridge runs daily after the GLEIF delta: each day's ~33 MB file must
        # not pile up; files that are not GLEIF's LEI-ISIN files are left alone
        for name in ("isin-lei-20261105T081500.zip", "isin-lei-20261106T081508.zip.part", "notes.txt",
                     "isin-lei.zip"):
            (tmp_path / name).write_bytes(b"x")
        meta = {"file_name": "isin-lei-20261107T081500.zip", "uploaded_at": "2026-11-07T08:15:00Z",
                "url": "https://mapping.gleif.org/x"}

        def download(url, dest):
            open(dest, "wb").write(b"zip")
        with patch.object(gi, "latest_file", return_value=meta), \
             patch("app.scraper.gleif_incremental._download", side_effect=download) as dl:
            got = gi.fetch(str(tmp_path))
        assert dl.call_count == 1
        assert got.day == "2026-11-07" and got.path == str(tmp_path / "isin-lei-20261107T081500.zip")
        assert sorted(p.name for p in tmp_path.iterdir()) == ["isin-lei-20261107T081500.zip", "isin-lei.zip", "notes.txt"]

    def test_fetch_reuses_todays_file(self, tmp_path):
        (tmp_path / "isin-lei-20261107T081500.zip").write_bytes(b"zip")
        meta = {"file_name": "isin-lei-20261107T081500.zip", "uploaded_at": "2026-11-07T08:15:00Z",
                "url": "https://mapping.gleif.org/x"}
        with patch.object(gi, "latest_file", return_value=meta), \
             patch("app.scraper.gleif_incremental._download") as dl:
            gi.fetch(str(tmp_path))
        assert dl.call_count == 0


def _plan(mapping, nodes, holders, kept=frozenset(), owners=(), stating=None, others=None, veto=None):
    """`plan` over fake nodes; ``holders``: LEI → the rows `SELECT … WHERE lei_id` answers;
    ``owners``: the pairs an OWNS edge joins; ``stating``: node id → how many holders'
    13D/G covers state the node's security; ``others``: node id → the ISINs of the other
    securities its holders state; ``veto``: what the name check says of such a security
    (one answer for every record, or LEI → answer)."""
    def sql(q, params=None):
        assert "lei_id = :l" in q
        return holders.get(params["l"], [])
    with patch.object(gi, "_nodes_with_cusips", return_value=nodes), \
         patch.object(gi, "_other_covers", side_effect=lambda asked: {
             k: v for k, v in (others or {}).items() if k in {n["id"] for n in asked}}), \
         patch.object(gi, "_names_the_registrant",
                      side_effect=lambda lei, cik: veto.get(lei) if isinstance(veto, dict) else veto), \
         patch.object(gi, "_holders_stating", side_effect=lambda node, cusip: (stating or {}).get(node, 0)), \
         patch("app.db.arcadedb.run_sql", side_effect=sql), \
         patch("app.scraper.maintenance.one_owns_the_other",
               side_effect=lambda a, b: frozenset((a, b)) in {frozenset(o) for o in owners}):
        return gi.plan(mapping, kept_separate=set(kept))


class TestThePlan:
    SIRIUS = {"id": "sec:0000908937", "name": "SIRIUS XM HOLDINGS INC.", "sec_cik": "0000908937",
              "lei_id": None, "cusips": [SIRIUS_CUSIP]}

    def test_an_lei_a_node_holds_is_a_join(self, mapping):
        p = _plan(mapping, [self.SIRIUS], {SIRIUS_LEI: [{"id": f"lei:{SIRIUS_LEI}", "name": "SIRIUS XM INC.", "sec_cik": None}]})
        [j] = p.joins
        assert (j["id"], j["lei"], j["isin"], j["lei_node"]) == ("sec:0000908937", SIRIUS_LEI, SIRIUS_ISIN, f"lei:{SIRIUS_LEI}")
        assert p.attaches == [] and p.counts()["joins"] == 1

    def test_a_filer_and_its_subsidiary_are_a_contradiction(self, mapping):
        # findings item 94: Sirius XM's own Exhibit 21 lists 'Sirius XM Inc.' —
        # the GLEIF node its old CUSIP maps to — as its subsidiary
        p = _plan(mapping, [self.SIRIUS], {SIRIUS_LEI: [{"id": f"lei:{SIRIUS_LEI}", "name": "SIRIUS XM INC.", "sec_cik": None}]},
                  owners=[("sec:0000908937", f"lei:{SIRIUS_LEI}")])
        assert p.joins == []
        assert [c["why"] for c in p.contradictions] == [f"lei:{SIRIUS_LEI} and the node own one another"]

    def test_an_lei_no_node_holds_is_an_attach(self, mapping):
        p = _plan(mapping, [self.SIRIUS], {})
        assert [a["lei"] for a in p.attaches] == [SIRIUS_LEI] and p.joins == []

    def test_cusips_of_several_issuers_are_an_umbrella(self, mapping):
        ishares = {"id": "sec:0000930667", "name": "iShares, Inc.", "sec_cik": "0000930667", "lei_id": None,
                   "cusips": ["464287200", "464287432"]}
        p = _plan(mapping, [ishares], {})
        assert [u["id"] for u in p.umbrellas] == ["sec:0000930667"] and p.attaches == [] and p.joins == []
        assert len(p.umbrellas[0]["leis"]) == 2

    def test_a_node_holding_another_lei_is_a_contradiction(self, mapping):
        node = {**self.SIRIUS, "lei_id": "549300MGJZCNMJLBAJ67"}
        p = _plan(mapping, [node], {})
        assert p.contradictions[0]["why"] == "the node holds LEI 549300MGJZCNMJLBAJ67"

    def test_a_node_holding_the_same_lei_is_confirmed(self, mapping):
        p = _plan(mapping, [{**self.SIRIUS, "lei_id": SIRIUS_LEI}], {})
        assert [c["id"] for c in p.confirmed] == ["sec:0000908937"] and not p.joins and not p.attaches

    def test_the_leis_node_with_another_cik_is_a_contradiction(self, mapping):
        p = _plan(mapping, [self.SIRIUS], {SIRIUS_LEI: [{"id": f"lei:{SIRIUS_LEI}", "name": "X", "sec_cik": "0000000001"}]})
        assert p.joins == [] and "holds LEI" in p.contradictions[0]["why"]

    def test_two_filers_claiming_one_lei_are_both_a_contradiction(self, mapping):
        # findings item 175: Orion Group Holdings carried Utah Medical's CUSIP; both were
        # stamped and folded into one node, and the survivor changed between rebuilds
        rival = {**self.SIRIUS, "id": "sec:0000000002", "name": "ANOTHER FILER", "sec_cik": "0000000002"}
        p = _plan(mapping, [self.SIRIUS, rival], {})
        assert p.attaches == [] and p.joins == []
        assert sorted(c["why"] for c in p.contradictions) == [
            f"CIK 0000000002 claims LEI {SIRIUS_LEI} too", f"CIK 0000908937 claims LEI {SIRIUS_LEI} too"]
        assert p.counts()["contradictions"] == 2

    def test_the_registrant_more_holders_covers_name_keeps_the_claim(self, mapping):
        # findings item 178: Utah Medical's CUSIP stands on five holders' covers, and on
        # Orion's node through one filer's typo
        rival = {**self.SIRIUS, "id": "sec:0000000002", "name": "ANOTHER FILER", "sec_cik": "0000000002"}
        p = _plan(mapping, [self.SIRIUS, rival], {}, stating={"sec:0000908937": 5, "sec:0000000002": 1})
        assert [a["id"] for a in p.attaches] == ["sec:0000908937"]
        [c] = p.contradictions
        assert c["id"] == "sec:0000000002" and c["why"].endswith("name its security (5 against 1)")

    def test_rivals_whose_covers_say_the_same_are_both_refused(self, mapping):
        rival = {**self.SIRIUS, "id": "sec:0000000002", "name": "ANOTHER FILER", "sec_cik": "0000000002"}
        p = _plan(mapping, [self.SIRIUS, rival], {}, stating={"sec:0000908937": 2, "sec:0000000002": 2})
        assert p.attaches == [] and len(p.contradictions) == 2

    def test_of_three_rivals_only_the_one_ahead_of_every_other_keeps_it(self, mapping):
        b = {**self.SIRIUS, "id": "sec:0000000002", "sec_cik": "0000000002"}
        c = {**self.SIRIUS, "id": "sec:0000000003", "sec_cik": "0000000003"}
        p = _plan(mapping, [self.SIRIUS, b, c], {}, stating={"sec:0000908937": 1, "sec:0000000002": 3, "sec:0000000003": 2})
        assert [a["id"] for a in p.attaches] == ["sec:0000000002"] and len(p.contradictions) == 2

    def test_two_filers_joining_one_lei_node_are_both_a_contradiction(self, mapping):
        rival = {**self.SIRIUS, "id": "sec:0000000002", "name": "ANOTHER FILER", "sec_cik": "0000000002"}
        holder = {SIRIUS_LEI: [{"id": f"lei:{SIRIUS_LEI}", "name": "SIRIUS XM INC.", "sec_cik": None}]}
        p = _plan(mapping, [self.SIRIUS, rival], holder)
        assert p.joins == [] and len(p.contradictions) == 2

    def test_one_filer_seen_as_two_nodes_is_no_rival_of_itself(self, mapping):
        # the same CIK twice (a twin the dedupe has not folded yet) and a node without a CIK
        twin = {**self.SIRIUS, "id": "uuid-twin"}
        no_cik = {**self.SIRIUS, "id": "uuid-plain", "sec_cik": None}
        p = _plan(mapping, [self.SIRIUS, twin, no_cik], {})
        assert len(p.attaches) == 3 and p.contradictions == []

    def test_a_rival_pair_leaves_the_other_leis_alone(self, mapping):
        rival = {**self.SIRIUS, "id": "sec:0000000002", "sec_cik": "0000000002"}
        other = {"id": "sec:0000930667", "name": "One fund", "sec_cik": "0000930667", "lei_id": None,
                 "cusips": ["464287200"]}
        p = _plan(mapping, [self.SIRIUS, other, rival], {})
        assert [a["id"] for a in p.attaches] == ["sec:0000930667"] and len(p.contradictions) == 2

    def test_two_nodes_holding_the_lei_are_a_contradiction(self, mapping):
        two = [{"id": "a", "name": "A", "sec_cik": None}, {"id": "b", "name": "B", "sec_cik": None}]
        p = _plan(mapping, [self.SIRIUS], {SIRIUS_LEI: two})
        assert p.joins == [] and p.contradictions[0]["why"] == f"2 nodes hold LEI {SIRIUS_LEI}"

    def test_a_pair_kept_apart_is_never_joined(self, mapping):
        holder = f"lei:{SIRIUS_LEI}"
        p = _plan(mapping, [self.SIRIUS], {SIRIUS_LEI: [{"id": holder, "name": "SIRIUS XM INC.", "sec_cik": None}]},
                  kept={frozenset(("sec:0000908937", holder))})
        assert p.joins == [] and [k["lei_node"] for k in p.kept_apart] == [holder]

    def test_an_unmapped_or_invalid_cusip_is_unmapped(self, mapping):
        nodes = [{"id": "u1", "name": "U", "lei_id": None, "cusips": ["037833100"]},       # not in the file
                 {"id": "u2", "name": "V", "lei_id": None, "cusips": ["BADCUSIP0"]}]
        p = _plan(mapping, nodes, {})
        assert p.unmapped == 2 and p.counts()["nodes"] == 2

    def test_the_scalar_cusip_counts_too(self, mapping):
        node = {**self.SIRIUS, "cusips": None, "cusip": SIRIUS_CUSIP}
        assert [a["lei"] for a in _plan(mapping, [node], {}).attaches] == [SIRIUS_LEI]


class TestTheOtherSecuritiesAHolderStates:
    """findings item 228: the node keeps the first cover CUSIP read; a company
    that changed its security is linked through the one its holders state now."""
    #: Booking Holdings, on dev still under its 2002 name and security
    OLD = {"id": "sec:0001075531", "name": "PRICELINE COM INC", "sec_cik": "0001075531", "lei_id": None,
           "cusip": "741503106"}

    def test_a_node_whose_own_cusip_maps_to_nothing_is_asked_about_the_others(self, mapping):
        p = _plan(mapping, [self.OLD], {}, others={self.OLD["id"]: [SIRIUS_ISIN]})
        [a] = p.attaches
        assert (a["id"], a["lei"], a["isin"], a["through"]) == (self.OLD["id"], SIRIUS_LEI, SIRIUS_ISIN, "a holder's cover")
        assert p.unmapped == 0

    def test_a_record_that_does_not_carry_the_registrants_name_is_reported(self, mapping):
        p = _plan(mapping, [self.OLD], {}, others={self.OLD["id"]: [SIRIUS_ISIN]}, veto="GLEIF's record … is named …")
        assert p.attaches == [] and p.joins == []
        [c] = p.contradictions
        assert c["why"] == "GLEIF's record … is named …" and c["through"] == "a holder's cover"

    def test_a_node_whose_own_cusip_maps_is_not_asked_about_the_others(self, mapping):
        # Barclays, Core Scientific: one cover names a subsidiary's security — two LEIs, a link lost
        node = {**self.OLD, "cusip": SIRIUS_CUSIP}
        p = _plan(mapping, [node], {}, others={node["id"]: ["US6410694060"]})
        [a] = p.attaches
        assert a["lei"] == SIRIUS_LEI and "through" not in a

    def test_others_that_name_several_leis_are_an_umbrella(self, mapping):
        p = _plan(mapping, [self.OLD], {}, others={self.OLD["id"]: [SIRIUS_ISIN, "US6410694060"]})
        assert p.attaches == [] and [u["id"] for u in p.umbrellas] == [self.OLD["id"]]

    def test_of_several_leis_the_one_record_that_is_the_registrants_is_taken(self, mapping):
        # findings item 299: Armistice typed Rekor Systems' CUSIP on a statement about Kartoon Studios
        p = _plan(mapping, [self.OLD], {}, others={self.OLD["id"]: [SIRIUS_ISIN, "US6410694060"]},
                  veto={NESTLE_LEI: "GLEIF's record … is named …"})
        assert p.umbrellas == [] and p.contradictions == []
        [a] = p.attaches
        assert (a["lei"], a["isin"], a["isins"], a["leis"], a["through"]) == (
            SIRIUS_LEI, SIRIUS_ISIN, [SIRIUS_ISIN], [SIRIUS_LEI], "a holder's cover")

    def test_several_leis_none_of_them_the_registrants_stay_an_umbrella(self, mapping):
        p = _plan(mapping, [self.OLD], {}, others={self.OLD["id"]: [SIRIUS_ISIN, "US6410694060"]}, veto="not its name")
        assert p.attaches == [] and p.contradictions == [] and [u["id"] for u in p.umbrellas] == [self.OLD["id"]]
        assert p.umbrellas[0]["leis"] == sorted([SIRIUS_LEI, NESTLE_LEI])

    def test_two_records_that_are_the_registrants_stay_an_umbrella_of_everything_named(self, mapping):
        p = _plan(mapping, [self.OLD], {}, others={self.OLD["id"]: [SIRIUS_ISIN, "US6410694060", "US4642872000"]},
                  veto={"549300X7CW3B8850WA94": "not its name"})
        assert p.attaches == []
        assert p.umbrellas[0]["leis"] == sorted([SIRIUS_LEI, NESTLE_LEI, "549300X7CW3B8850WA94"])

    def test_the_nodes_own_cusips_naming_several_leis_are_not_asked_by_name(self, mapping):
        # a fund family's own CUSIPs (iShares): an umbrella, whatever a record is called
        node = {**self.OLD, "cusip": None, "cusips": [SIRIUS_CUSIP, "641069406"]}
        p = _plan(mapping, [node], {}, veto={NESTLE_LEI: "not its name"})
        assert p.attaches == [] and [u["id"] for u in p.umbrellas] == [node["id"]]

    def test_others_that_map_to_nothing_leave_the_node_unmapped(self, mapping):
        p = _plan(mapping, [self.OLD], {}, others={self.OLD["id"]: ["US0000000000"]})
        assert p.unmapped == 1 and p.attaches == []

    def test_only_a_registrant_without_an_lei_is_asked_about(self, mapping):
        held = {**self.OLD, "id": "lei:X", "lei_id": NESTLE_LEI}
        no_cik = {**self.OLD, "id": "u-1", "sec_cik": None}
        with patch.object(gi, "_nodes_with_cusips", return_value=[self.OLD, held, no_cik]), \
             patch.object(gi, "_other_covers", return_value={}) as asked, \
             patch("app.db.arcadedb.run_sql", return_value=[]):
            gi.plan(mapping, kept_separate=set())
        assert [n["id"] for n in asked.call_args.args[0]] == [self.OLD["id"]]

    # ── which covers count ──

    EDGES = [   # node, cusip, holder, until
        ("sec:1", "09857L108", "h1", None),             # its newer security, still stated
        ("sec:1", "741503106", "h2", "2010-01-01"),     # an old one, on a closed statement alone
        ("sec:1", "917488108", "h3", None),             # another company's, by a typo …
        ("sec:2", "917488108", "h4", None), ("sec:2", "917488108", "h5", "2020-01-01"),   # … whose own holders state it twice
        ("sec:3", "829933100", "h6", None),             # nobody asked about sec:3
        ("sec:1", "NOTACUSIP", "h7", None),
    ]

    def _covers(self, wanted, sec_on=True):
        rows = [{"node": n, "cusip": c, "holder": h, "until": u} for n, c, h, u in self.EDGES]
        with patch("app.db.arcadedb.run_query", return_value=rows) as asked, \
             patch("app.scraper.register_pointer._sec_enabled", return_value=sec_on):
            return gi._other_covers([{"id": i} for i in wanted]), asked

    def test_the_covers_of_a_nodes_own_open_statements(self):
        got, _ = self._covers(["sec:1", "sec:2"])
        assert got == {"sec:1": [gi.us_isin("09857L108")], "sec:2": [gi.us_isin("917488108")]}

    def test_without_edgar_nothing_is_asked(self):
        got, asked = self._covers(["sec:1"], sec_on=False)
        assert got == {} and asked.call_count == 0

    def test_nobody_to_ask_about_reads_nothing(self):
        got, asked = self._covers([])
        assert got == {} and asked.call_count == 0

    # ── the name ──

    @pytest.mark.parametrize("a, b, same", [
        ("Alight, Inc. / Delaware", "ALIGHT, INC.", True),
        ("LAMAR ADVERTISING CO/NEW", "LAMAR ADVERTISING COMPANY", True),
        ("LAM RESEARCH CORP", "LAM RESEARCH CORPORATION", True),
        ("Atlassian Corp Plc", "ATLASSIAN CORPORATION PLC", True),
        ("Core Scientific, Inc./tx", "Core Scientific, Inc..", True),
        ("The Trade Desk, Inc.", "Trade Desk Inc", True),
        ("AT&T INC.", "AT and T Inc", True),
        # EDGAR's conformed spellings (49 of dev's 608 own-CUSIP links differed, half by these alone)
        ("PRICE T ROWE GROUP INC", "T. ROWE PRICE GROUP, INC.", True),
        ("DOMINOS PIZZA INC", "Domino's Pizza, Inc.", True),
        ("ONEOK Partners LP", "ONEOK PARTNERS, L.P.", True),
        ("NESTLE SA", "NESTLÉ S.A.", True),
        ("RYANAIR HOLDINGS PLC", "Ryanair Holdings Public Limited Company", True),
        ("BARD C R INC /NJ/", "C. R. Bard, Inc.", True),
        # … but a subsidiary is a subsidiary
        ("Wendy's Co", "WENDY'S INTERNATIONAL, LLC", False),
        ("Mid Penn Bancorp, Inc.", "Mid Penn Bank", False),
        ("SPLUNK INC", "SPLUNK LLC", False),
        ("Anheuser-Busch InBev SA/NV", "ANHEUSER-BUSCH INBEV SA/NV", True),
        # a parent and the subsidiary its record was renamed to
        ("SIRIUS XM HOLDINGS INC.", "SIRIUS XM INC.", False),
        ("Core Scientific, Inc./tx", "CORE SCIENTIFIC OPERATING COMPANY", False),
        ("BARCLAYS PLC", "BARCLAYS BANK PLC", False),
        # EDGAR's own additions (item 240): the state behind the form, a group's "ET AL"
        ("RENT A CENTER INC DE", "Rent-A-Center, Inc.", True),
        ("GAMCO INVESTORS, INC. ET AL", "GAMCO INVESTORS, INC.", True),
        ("BANK OF DE", "Bank of", False),                       # a state is read only behind a form
        ("FIRST CO", "First", False),                           # "co" behind no form is the form itself
        ("ET AL", "", False),
    ])
    def test_a_registered_name_across_the_two_registers(self, a, b, same):
        assert (gi._registered_key(a) == gi._registered_key(b)) is same

    @staticmethod
    def _record(names, previous=(), renamed=None):
        from app.scraper.register_pointer import golden_copy_record
        if not names:
            return None
        return golden_copy_record({
            "lei": "LEI",
            "entity": {"legalName": {"name": names[0]}, "jurisdiction": "US-DE", "status": "ACTIVE",
                       "legalAddress": {"addressLines": ["1 Main St"], "city": "X", "country": "US", "postalCode": "1"},
                       "otherNames": [*[{"name": n, "type": "ALTERNATIVE_LANGUAGE_LEGAL_NAME"} for n in names[1:]],
                                      *[{"name": n, "type": "PREVIOUS_LEGAL_NAME"} for n in previous]],
                       "eventGroups": [{"groupType": "STANDALONE", "events": [
                           {"type": "CHANGE_LEGAL_NAME", "status": "COMPLETED", "effectiveDate": f"{renamed}T00:00:00Z"}]}]
                       if renamed else []},
            "registration": {"status": "ISSUED", "corroborationLevel": "FULLY_CORROBORATED",
                             "lastUpdateDate": "2026-02-11T00:00:00Z", "initialRegistrationDate": "2013-10-25T00:00:00Z"}})

    def _veto(self, edgar, gleif, previous=(), renamed=None):
        def sub(cik):
            if isinstance(edgar, Exception):
                raise edgar
            return edgar
        with patch("app.scraper.sec_client._submissions", side_effect=sub), \
             patch.object(gi, "_gleif_record", return_value=self._record(gleif, previous, renamed)):
            return gi._names_the_registrant("LEI", "0001075531")

    def test_the_record_carries_the_registrants_current_name(self):
        assert self._veto({"name": "Booking Holdings Inc.", "formerNames": [{"name": "PRICELINE COM INC"}]},
                          ["BOOKING HOLDINGS INC."]) is None

    def test_or_a_name_it_had(self):
        # Kartoon Studios: GLEIF's lapsed record still says Genius Brands
        assert self._veto({"name": "Kartoon Studios, Inc.", "formerNames": [{"name": "Genius Brands International, Inc."}]},
                          ["GENIUS BRANDS INTERNATIONAL, INC."]) is None

    def test_or_another_current_name_of_the_record(self):
        assert self._veto({"name": "Tencent Holdings Ltd"}, ["騰訊控股有限公司", "Tencent Holdings Limited"]) is None

    def test_a_record_renamed_to_the_subsidiary_is_refused(self):
        why = self._veto({"name": "SIRIUS XM HOLDINGS INC.", "formerNames": [{"name": "SIRIUS XM RADIO INC."}]},
                         ["SIRIUS XM INC."])
        assert "is named 'SIRIUS XM INC.'" in why and "0001075531" in why

    def test_a_parents_share_mapped_to_its_subsidiary_is_refused(self):
        # findings item 240: the two never shared a name
        why = self._veto({"name": "Wendy's Co", "formerNames": [{"name": "WENDY'S/ARBY'S GROUP, INC."}]},
                         ["WENDY'S INTERNATIONAL, LLC"], previous=["WENDY'S INTERNATIONAL, INC."])
        assert "no name CIK 0001075531 has or had on EDGAR" in why

    #: Splunk's filings as EDGAR lists them: its own Form 15, then a holder's statement about it
    SPLUNK = {"name": "SPLUNK INC", "formerNames": [],
              "filings": {"recent": {"form": ["SC 13G/A", "15-12G", "4", "8-K"],
                                     "filingDate": ["2024-11-12", "2024-03-28", "2024-03-20", "2024-03-18"]}}}

    def test_the_company_itself_renamed_after_it_left_edgar_is_the_registrant(self):
        # the record's PREVIOUS name is the registrant's, and it was renamed after the registrant's own last filing
        assert self._veto(self.SPLUNK, ["SPLUNK LLC"], previous=["SPLUNK INC."], renamed="2024-09-23") is None

    def test_renamed_on_the_day_of_its_last_filing_is_still_the_registrant(self):
        assert self._veto(self.SPLUNK, ["SPLUNK LLC"], previous=["SPLUNK INC."], renamed="2024-03-28") is None

    def test_a_registrant_with_no_filing_of_its_own_listed_left_before_the_rename(self):
        edgar = {"name": "SPLUNK INC", "filings": {"recent": {"form": ["SC 13G/A"], "filingDate": ["2024-11-12"]}}}
        assert self._veto(edgar, ["SPLUNK LLC"], previous=["SPLUNK INC."], renamed="2024-09-23") is None

    def test_a_registrant_that_files_on_under_the_name_the_record_lost_is_another_entity(self):
        # Sirius XM Holdings: a new parent took the name; the record is its subsidiary now
        edgar = {"name": "SIRIUS XM HOLDINGS INC.",
                 "filings": {"recent": {"form": ["4", "8-K"], "filingDate": ["2026-12-09", "2026-10-30"]}}}
        why = self._veto(edgar, ["SIRIUS XM INC."], previous=["Sirius XM Holdings Inc."], renamed="2024-09-09")
        assert "was renamed 'SIRIUS XM INC.' on 2024-09-09" in why and "its own 8-K on 2026-10-30, after it" in why

    def test_a_rename_gleif_does_not_date_proves_nothing(self):
        # the last update moves with every renewal: it is not the day of the rename
        why = self._veto(self.SPLUNK, ["SPLUNK LLC"], previous=["SPLUNK INC."])
        assert "bore the registrant's name before, GLEIF does not say until when" in why

    @pytest.mark.parametrize("forms, days, own", [
        (["SC 13G/A", "15-12G"], ["2024-11-12", "2024-03-28"], ("2024-03-28", "15-12G")),
        (["SCHEDULE 13D/A", "4", "144", "3/A", "SC TO-T", "10-K"],
         ["2026-06-01", "2026-05-01", "2026-04-01", "2026-03-01", "2026-02-01", "2026-01-15"], ("2026-01-15", "10-K")),
        (["8-K", "10-Q"], ["2026-01-02", "2026-03-04"], ("2026-03-04", "10-Q")),     # the newest, not the first row
        (["SC 14D9", "425"], ["2026-02-02", "2026-01-01"], ("2026-02-02", "SC 14D9")),   # the target's own answer
        (["4", "SC 13G"], ["2026-01-02", "2026-01-01"], None),
        ([], [], None),
    ])
    def test_the_registrants_own_newest_filing(self, forms, days, own):
        assert gi._own_last_filed({"filings": {"recent": {"form": forms, "filingDate": days}}}) == own
        assert gi._own_last_filed({}) is None

    def test_a_register_that_cannot_be_asked_proves_nothing(self):
        assert "could not be read" in self._veto(RuntimeError("503"), ["X INC"])
        assert self._veto({"name": "X INC"}, []) == "GLEIF does not know the LEI LEI"
        with patch("app.scraper.sec_client._submissions", return_value={"name": "X INC"}), \
             patch.object(gi, "_gleif_record", side_effect=RuntimeError("502")):
            assert "could not be read" in gi._names_the_registrant("LEI", "1")

    def test_a_record_is_asked_for_once_a_run(self):
        gi._RECORDS.clear()
        with patch("app.scraper.register_pointer.fetch_gleif_record", return_value={"Entity": {}}) as fetch:
            assert gi._gleif_record("A") == gi._gleif_record("A") == {"Entity": {}}
        fetch.assert_called_once_with("A")
        gi._RECORDS.clear()


class TestTheNodesOwnSecurity:
    """findings item 240: the name check is asked for every link the bridge
    would write, the node's own CUSIP included."""
    WENDYS = {"id": "sec:0000030697", "name": "Wendy's Co", "sec_cik": "0000030697", "lei_id": None,
              "cusips": [SIRIUS_CUSIP]}

    def _asked(self, mapping, nodes, holders, veto=None):
        with patch.object(gi, "_names_the_registrant", return_value=veto) as check:
            def sql(q, params=None):
                return holders.get(params["l"], [])
            with patch.object(gi, "_nodes_with_cusips", return_value=nodes), \
                 patch.object(gi, "_other_covers", return_value={}), \
                 patch.object(gi, "_holders_stating", return_value=0), \
                 patch("app.db.arcadedb.run_sql", side_effect=sql), \
                 patch("app.scraper.maintenance.one_owns_the_other", return_value=False):
                return gi.plan(mapping, kept_separate=set()), check

    def test_a_record_that_is_not_the_registrants_is_reported_not_attached(self, mapping):
        p, check = self._asked(mapping, [self.WENDYS], {}, veto="GLEIF's record … is named …")
        assert p.attaches == [] and p.joins == []
        [c] = p.contradictions
        assert c["why"] == "GLEIF's record … is named …" and "through" not in c
        check.assert_called_once_with(SIRIUS_LEI, "0000030697")

    def test_nor_joined_to_the_records_node(self, mapping):
        p, _ = self._asked(mapping, [self.WENDYS], {SIRIUS_LEI: [{"id": f"lei:{SIRIUS_LEI}", "name": "X", "sec_cik": None}]},
                           veto="no")
        assert p.joins == [] and [c["why"] for c in p.contradictions] == ["no"]

    def test_a_record_that_is_the_registrants_is_attached(self, mapping):
        p, check = self._asked(mapping, [self.WENDYS], {})
        assert [a["lei"] for a in p.attaches] == [SIRIUS_LEI]
        check.assert_called_once()

    def test_a_node_that_holds_the_lei_already_is_not_asked(self, mapping):
        p, check = self._asked(mapping, [{**self.WENDYS, "lei_id": SIRIUS_LEI}], {}, veto="no")
        assert len(p.confirmed) == 1 and p.contradictions == []
        check.assert_not_called()

    def test_a_node_without_a_cik_has_no_registrant_to_ask_about(self, mapping):
        p, check = self._asked(mapping, [{**self.WENDYS, "sec_cik": None}], {}, veto="no")
        assert len(p.attaches) == 1
        check.assert_not_called()

    def test_the_attach_writes_from_the_record_the_check_read(self, mapping):
        p, _ = self._asked(mapping, [self.WENDYS], {})
        record = {"Entity": {"LegalName": {"$": "Wendy's Co"}}}
        with patch.dict(gi._RECORDS, {SIRIUS_LEI: record}, clear=True), \
             patch.object(gi, "_another_registrant_holds", return_value=None), \
             patch("app.scraper.register_pointer.write_from_gleif", return_value=f"lei:{SIRIUS_LEI}") as write, \
             patch.object(gi, "_stamp", return_value=True), patch.object(gi, "_merge_lei_group", return_value=[]):
            gi.apply(p, kept_separate=set())
        write.assert_called_once_with(SIRIUS_LEI, by_name=False, record=record)


class TestTheGates:
    def test_off_unless_switched_on(self, mapping):
        with patch.object(gi, "enabled", return_value=False):
            with pytest.raises(PermissionError):
                gi.run(path=mapping.path)

    def test_the_gleif_catalogue_switch_decides(self):
        # no environment flag of its own (the conformance rule for GLEIF's bulk paths)
        with patch("app.scraper.register_pointer._gleif_enabled", return_value=False):
            assert gi.enabled() is False
        with patch("app.scraper.register_pointer._gleif_enabled", return_value=True):
            assert gi.enabled() is True

    def test_a_stale_file_is_refused(self, mapping):
        with patch.object(gi, "enabled", return_value=True):
            with pytest.raises(ValueError, match="days old"):
                gi.run(path=mapping.path, today=date(2026, 11, 20))

    def test_a_dry_run_writes_nothing_and_logs_the_run(self, mapping):
        import contextlib
        rows = []

        @contextlib.contextmanager
        def fake_run(source, target, reason=None):
            row = {}
            rows.append((source, target, reason, row))
            yield row
        with patch.object(gi, "enabled", return_value=True), \
             patch("app.scraper.run_log.record_run", fake_run), \
             patch.object(gi, "_nodes_with_cusips", return_value=[TestThePlan.SIRIUS]), \
             patch.object(gi, "_other_covers", return_value={}), \
             patch.object(gi, "_names_the_registrant", return_value=None), \
             patch("app.db.arcadedb.run_sql", return_value=[]), \
             patch("app.scraper.maintenance._not_duplicate_pairs", return_value=set()), \
             patch.object(gi, "apply") as write:
            res = gi.run(path=mapping.path, today=date(2026, 11, 7))
        write.assert_not_called()
        assert res["attaches"] == 1 and res["applied"] is False
        assert rows[0][:3] == ("gleif-isin", "all", "dry-run") and "(dry run)" in rows[0][3]["note"]
