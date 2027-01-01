"""The same shares in several holders' own statements (findings item 170,
app/scraper/statement_overlaps.py): which companies are looked at, what a
statement is sent as, and what the code lets through of a model's answer —
the model itself is a stub.

The fixture is the primary document of Daniel Hajj's Form 3 on América Móvil
(2026-03-18, 0001140361-26-010293): its row "By Spouse" counts the shares of
three holders that file their own statements."""
import json
from pathlib import Path

import pytest

from app.scraper import footnote_model, proxy_footnotes, statement_overlaps as so

FORM3 = (Path(__file__).parent / "fixtures" / "form3_amx_hajj_2026.txt").read_text()
BASE = "https://www.sec.gov/Archives/edgar/data/1129137"
U_HAJJ = f"{BASE}/000114036126010293/0001140361-26-010293-index.htm"
U_TRUST = f"{BASE}/000114036126009667/0001140361-26-009667-index.htm"
U_CE = f"{BASE}/000114036126009668/0001140361-26-009668-index.htm"
U_CARLOS = f"{BASE}/000114036126009666/0001140361-26-009666-index.htm"
HAJJ, TRUST, CE, GFI, PATRICK = "Aboumrad Daniel Antonio Hajj", "Control Trust", "Control Empresarial", "GFI", "Domit Patrick Slim"
CARLOS = "Domit Carlos Slim"
Q_TRUST = "17,742,515,522 Series B Shares held by Banco Inbursa, S.A., Institucion de Banca Multiple"
Q_CE = "10,933,355,873 Series B Shares held by Control Empresarial de Capitales S.A. de C.V."


def _h(name, pct, shares, url, form="Form 4", issuer="lei:AMX", cls="Series B Shares", oid=None):
    return {"issuer": issuer, "issuer_name": "AMERICA MOVIL SAB DE CV/", "id": oid or f"id:{name}", "name": name, "pct": pct,
            "shares": shares, "share_class": cls, "form": form, "url": url, "filed": "2026-03-18"}


AMX = [_h(HAJJ, 49.49, 29824857979, U_HAJJ), _h(TRUST, 29.44, 17742515522, U_TRUST), _h(CE, 18.14, 10933355873, U_CE),
       _h(CARLOS, 3.86, 2325617791, U_CARLOS), _h(PATRICK, 2.06, 1242622344, U_TRUST), _h(GFI, 0.33, 196009735, U_TRUST)]
TEXTS = {U_HAJJ: so.statement_text(FORM3), U_TRUST: "footnote F1: The Control Trust holds 17,742,515,522 Series B Shares.",
         U_CE: "footnote F1: Control Empresarial holds its Series B Shares directly.",
         U_CARLOS: "footnote F1: The reporting person holds his Series B Shares directly."}


def _cases(by_issuer, **kw):
    return so.find_cases(by_issuer, text_of=lambda url: TEXTS.get(url, ""), **kw)


def _record(holders=AMX, reason="over_100"):
    [case] = [c for c in _cases({"lei:AMX": holders})[0]]
    return so.record_of(case)


def _relation(**over):
    return {"inner": TRUST, "outer": HAJJ, "extent": "full", "basis": "stated", "quote": Q_TRUST, **over}


@pytest.fixture
def bucket(monkeypatch):
    """An object store in memory."""
    store: dict[str, bytes] = {}
    monkeypatch.setattr(so.objectstore, "enabled", lambda: True)
    monkeypatch.setattr(so.objectstore, "get", lambda key: store.get(key))
    monkeypatch.setattr(so.objectstore, "put", lambda key, data, content_type="": store.__setitem__(key, data) or True)
    return store


class TestAStatementAsText:
    def test_a_form_3_is_one_line_per_field_with_its_footnotes(self):
        text = so.statement_text(FORM3)
        lines = text.split("\n")
        assert "sharesOwnedFollowingTransaction: 29762794676" in lines      # the leaf "value" takes its parent's name
        assert "natureOfOwnership: By Spouse" in lines
        assert "footnoteId: F1" in lines
        note = next(ln for ln in lines if ln.startswith("footnote F1: "))
        assert "(ii) 17,742,515,522 Series B Shares held by Banco Inbursa" in note

    def test_no_address_and_no_signature_is_sent(self):
        text = so.statement_text(FORM3)
        assert "LAGO ZURICH" in FORM3 and "MEXICO CITY" in FORM3 and "signatureName" in FORM3
        for word in ("LAGO ZURICH", "PLAZA CARSO", "MEXICO CITY", "11529", "signature", "Signature"):
            assert word not in text, word
        assert "rptOwnerName: Hajj Aboumrad Daniel Antonio" in text       # who reports stays

    def test_a_13d_keeps_its_cover_and_drops_the_contact_block(self):
        raw = ("<DOCUMENT><TYPE>SCHEDULE 13D<TEXT><XML><edgarSubmission xmlns=\"http://www.sec.gov/edgar/schedule13D\">"
               "<headerData><filerInfo><filer><filerCredentials><cik>0002099646</cik><ccc>XXXXXXXX</ccc></filerCredentials>"
               "</filer></filerInfo></headerData><formData><coverPageHeader><authorizedPersons><notificationInfo>"
               "<personName>Jane Lawyer</personName><personPhoneNum>(412) 555-0100</personPhoneNum></notificationInfo>"
               "</authorizedPersons></coverPageHeader><reportingPersons><reportingPersonInfo>"
               "<reportingPersonName>Overbrook235 LLC</reportingPersonName><sharedVotingPower>12056390</sharedVotingPower>"
               "<citizenshipOrOrganization>WY</citizenshipOrOrganization></reportingPersonInfo></reportingPersons>"
               "</formData></edgarSubmission></XML></TEXT></DOCUMENT>")
        assert so.statement_text(raw).split("\n") == [
            "[edgarSubmission]", "[formData]", "[reportingPersonInfo]", "reportingPersonName: Overbrook235 LLC",
            "sharedVotingPower: 12056390", "citizenshipOrOrganization: WY"]

    def test_an_older_statement_is_its_running_text_cut_at_the_limit(self):
        raw = "<DOCUMENT><TYPE>SC 13D<TEXT><html><body><p>Item 5. The Reporting Person &amp; its fund hold shares.</p>" \
              + "<p>x</p>" * 20_000 + "</body></html></TEXT></DOCUMENT><DOCUMENT><TYPE>EX-99<TEXT>an exhibit</TEXT></DOCUMENT>"
        text = so.statement_text(raw)
        assert text.startswith("Item 5. The Reporting Person & its fund hold shares.")
        assert len(text) == so.STATEMENT_MAX and "an exhibit" not in text

    @pytest.mark.parametrize("url, accession, submission", [
        (U_HAJJ, "0001140361-26-010293", f"{BASE}/000114036126010293/0001140361-26-010293.txt"),
        (f"{BASE}/000114036126010293/form3.xml", "0001140361-26-010293", None),       # no index page, no submission file
        ("https://www.sec.gov/Archives/edgar/data/1726445/000119312526197354/ck0001726445-20251231.htm", "0001193125-26-197354", None),
        ("https://www.sec.gov/cgi-bin/browse-edgar?CIK=0001129137", None, None),      # a ten-digit CIK is no accession
        (None, None, None),
    ])
    def test_the_accession_and_the_submission_file_of_a_url(self, url, accession, submission):
        assert so.accession_of(url) == accession
        assert so.submission_url(url) == submission


class TestWhichCompaniesAreLookedAt:
    def test_holders_past_100_percent_are_one_case_largest_first(self):
        cases, lost = _cases({"lei:AMX": AMX})
        [case] = cases
        assert (case["reason"], case["sum"], lost) == ("over_100", 103.32, [])
        assert [h["name"] for h in case["holders"]] == [HAJJ, TRUST, CE, CARLOS, PATRICK, GFI]
        assert set(case["texts"]) == {U_HAJJ, U_TRUST, U_CE, U_CARLOS}

    def test_under_100_percent_nobody_is_asked_without_a_sign(self):
        quiet = [_h("Alpha LP", 12.0, 1_200_000, U_TRUST, form="13D"), _h("Beta LP", 9.0, 900_000, U_CE, form="13G")]
        assert _cases({"lei:X": quiet}) == ([], [])

    def test_a_share_count_in_another_holders_insider_statement_is_a_case(self):
        """Dick's: 89 % in all, and Overbrook235's 12,056,390 stand in the two persons' Schedules 13D."""
        u1, u2, u3, u4 = (f"{BASE}/00011931252610639{i}/0001193125-26-10639{i}-index.htm" for i in range(4))
        colombo = _h("William J. Colombo", 18.7, 12229402, u1, form="13D/A", cls="Common Stock")
        stack = _h("Michael E. Stack", 18.5, 12087690, u2, form="13D", cls="Common stock, par value $0.01 per share")
        overbrook = _h("Overbrook235 Llc", 18.4, 12056390, u3, form="13D", cls="Common Stock")
        blackrock = _h("BlackRock, Inc.", 10.2, 6640299, u4, form="13G/A", cls="Common Stock")
        texts = {u1: "sharedVotingPower: 12056390", u2: "shared power over 12,056,390 shares", u3: "soleVotingPower: 0",
                 u4: "aggregateAmountOwned: 6640299"}
        cases, _ = so.find_cases({"lei:DKS": [colombo, stack, overbrook, blackrock]}, text_of=texts.get)
        [case] = cases
        assert case["reason"] == "count"
        assert [h["name"] for h in case["holders"]] == ["William J. Colombo", "Michael E. Stack", "Overbrook235 Llc"]
        assert set(case["texts"]) == {u1, u2, u3}                       # BlackRock is no part of it

    def test_a_count_in_an_institutions_13g_is_no_sign(self):
        a = _h("Alpha LP", 12.0, 1_200_000, U_TRUST, form="13G")
        b = _h("Beta LP", 9.0, 900_000, U_CE, form="13G/A")
        assert so.find_cases({"lei:X": [a, b]}, text_of=lambda u: "1,200,000 and 900,000")[0] == []
        b["form"] = "13D"                                               # an insider's statement is read
        assert len(so.find_cases({"lei:X": [a, b]}, text_of=lambda u: "1,200,000 and 900,000")[0]) == 1

    @pytest.mark.parametrize("text, found", [
        ("holds 12,056,390 shares", True), ("sharedVotingPower: 12056390", True), ("(iv)12,056,390 Series B", True),
        ("holds 112,056,390 shares", False), ("holds 12,056,390,111 shares", False), ("120563901", False),
        ("holds 12,056,390.", True), ("12,056,390.5 on average", False),
    ])
    def test_a_count_stands_in_a_text_as_a_number_of_its_own(self, text, found):
        assert so._count_in(12056390, text) is found

    def test_a_small_or_missing_count_is_no_sign(self):
        assert not so._count_in(9_999, "9,999") and not so._count_in(None, "None") and so._count_in(10_000, "10,000")

    def test_two_statements_of_one_filing_are_no_sign_for_each_other(self):
        a = _h("Alpha LP", 12.0, 1_200_000, U_TRUST, form="13D")
        b = _h("Beta LP", 9.0, 900_000, U_TRUST, form="13D")
        assert so.find_cases({"lei:X": [a, b]}, text_of=lambda u: "1,200,000 and 900,000")[0] == []

    def test_another_class_and_a_holder_below_the_minimum_are_left_out(self):
        rows = AMX + [_h("L Share Fund", 60.0, 5, U_CE, cls="Series L Shares"), _h("Tiny", 0.05, 30_000_000, U_CE)]
        [case] = _cases({"lei:AMX": rows})[0]
        assert "L Share Fund" not in [h["name"] for h in case["holders"]] and "Tiny" not in [h["name"] for h in case["holders"]]

    def test_only_the_largest_holders_and_no_name_twice(self):
        many = [_h(f"Holder {i:02d}", 10.0 + i, 1_000_000 + i, f"{BASE}/0001140361260{i:05d}/x-index.htm") for i in range(15)]
        twins = [_h("Same Name", 50.0, 5_000_000, U_CE, oid="a"), _h("Same Name", 40.0, 4_000_000, U_TRUST, oid="b")]
        [case] = so.find_cases({"lei:X": many + twins}, text_of=lambda u: "")[0]
        names = [h["name"] for h in case["holders"]]
        assert len(names) == so.HOLDERS_MAX and names[0] == "Holder 14" and "Same Name" not in names

    def test_a_statement_that_cannot_be_read_is_said_and_the_case_stays(self):
        def down(url):
            if url == U_CE:
                raise RuntimeError("503")
            return TEXTS[url]
        cases, lost = so.find_cases({"lei:AMX": AMX}, text_of=down)
        assert len(cases) == 1 and cases[0]["texts"][U_CE] == "" and lost == [f"{U_CE}: 503"]

    def test_one_company_by_name_or_id(self):
        by = {"lei:AMX": AMX}
        assert len(_cases(by, company="america movil")[0]) == 1 and len(_cases(by, company="lei:AMX")[0]) == 1
        assert _cases(by, company="Dick's")[0] == []


class TestTheRecord:
    def test_the_key_is_the_holders_and_their_statements_not_node_ids(self):
        key = so.key_for(AMX)
        assert key.startswith("footnotes/statements/") and key.endswith(".json")
        reminted = [{**h, "id": "uuid-" + h["id"], "issuer": "other"} for h in reversed(AMX)]
        assert so.key_for(reminted) == key                               # a rebuild re-mints ids
        newer = [{**h, "url": U_HAJJ.replace("010293", "099999")} if h["name"] == HAJJ else h for h in AMX]
        assert so.key_for(newer) != key                                  # a new statement is a new case
        assert so.key_for(AMX[:-1]) != key

    def test_a_record_holds_no_node_id_and_every_statement_once(self):
        record = _record()
        assert all("id" not in h and "issuer" not in h for h in record["holders"])
        assert [s["url"] for s in record["statements"]] == [U_HAJJ, U_TRUST, U_CE, U_CARLOS]
        assert record["statements"][0]["text"] == TEXTS[U_HAJJ] and record["answers"] == []

    def test_saved_once_it_is_read_back_and_named_in_the_index(self, bucket):
        record = _record()
        assert so.index() == {}
        assert so.save(record)
        assert so.index() == {record["key"]: {"name": "AMERICA MOVIL SAB DE CV/", "share_class": "Series B Shares"}}
        record["answers"].append({"model": "claude-fable-5-2", "prompt": so.PROMPT_VERSION, "relations": []})
        so.save(record)
        assert so.record_of(_cases({"lei:AMX": AMX})[0][0])["answers"] == record["answers"]
        assert len(so.index()) == 1

    def test_no_bucket_no_index(self, bucket, monkeypatch):
        monkeypatch.setattr(so.objectstore, "enabled", lambda: False)
        assert so.index() is None
        monkeypatch.setattr(so.objectstore, "enabled", lambda: True)
        monkeypatch.setattr(so.objectstore, "get", lambda key: (_ for _ in ()).throw(RuntimeError("down")))
        assert so.index() is None

    def test_the_case_names_every_holder_with_its_statement(self):
        text = so.case_text(_record())
        assert f"- {HAJJ} : 49.49 : 29,824,857,979 shares : STATEMENT 1" in text
        assert f"- {GFI} : 0.33 : 196,009,735 shares : STATEMENT 2" in text
        assert f"=== STATEMENT 2 (Form 4, filed 2026-03-18; the source of: {TRUST}; {PATRICK}; {GFI}) ===" in text
        assert "footnote F1: Consists of (i) 890,913,546 Series B Shares" in text


class TestTheCheck:
    def _check(self, *relations, record=None):
        return so.check({"relations": list(relations)}, record or _record())

    def test_a_relation_the_statement_states_stands(self):
        good, bad = self._check(_relation(), _relation(inner=CE, quote=Q_CE))
        assert bad == []
        assert good[0] == {"inner": TRUST, "outer": HAJJ, "extent": "full", "basis": "stated", "quote": Q_TRUST, "url": U_HAJJ}
        assert good[1]["inner"] == CE

    @pytest.mark.parametrize("over, why", [
        ({"inner": "Somebody Else"}, "a name that is no holder in question"),
        ({"inner": HAJJ}, "a holder inside itself"),
        ({"extent": "mostly"}, "an unknown extent"),
        ({"basis": "guessed"}, "an unknown basis"),
        ({"quote": "The Control Trust is wholly inside the reporting person's count."}, "the quote is in no passage of the statements"),
        ({"quote": "too short"}, "the quote is in no passage of the statements"),
        # a quote may not run from one field into the next
        ({"quote": "natureOfOwnership: By Spouse footnoteId: F1"}, "the quote is in no passage of the statements"),
        ({"quote": "sharesOwnedFollowingTransaction: 29762794676"}, "the quote is a line of figures, not a statement"),
        # the larger holder cannot be wholly inside the smaller
        ({"inner": HAJJ, "outer": TRUST}, "the share counts contradict it"),
        ({"extent": "same_block"}, "the share counts contradict it"),
        # Patrick Slim's count stands in no line of Hajj's statement
        ({"inner": PATRICK}, "the outer holder's statement does not name the inner holder's share count"),
        # one filing gives each of its filers its own count
        ({"inner": GFI, "outer": PATRICK}, "both stand on one statement, which gives each its own count"),
    ])
    def test_what_is_dropped(self, over, why):
        good, bad = self._check(_relation(**over))
        assert good == [] and [b["rejected"] for b in bad] == [why]

    def test_a_pair_is_reported_once(self):
        good, bad = self._check(_relation(), _relation(basis="inferred"))
        assert len(good) == 1 and bad[0]["rejected"] == "the pair is reported twice"

    def test_names_match_spaces_and_case_aside(self):
        good, _ = self._check(_relation(inner="control  TRUST", outer=HAJJ.upper()))
        assert (good[0]["inner"], good[0]["outer"]) == (TRUST, HAJJ)

    def test_a_partial_overlap_needs_no_count(self):
        good, bad = self._check(_relation(inner=PATRICK, extent="partial"))
        assert len(good) == 1 and bad == []

    def test_a_holder_without_a_stated_count_is_not_checked_by_it(self):
        holders = [{**h, "shares": None} if h["name"] == TRUST else h for h in AMX]
        good, bad = self._check(_relation(), record=_record(holders))
        assert len(good) == 1 and bad == []

    def test_counts_of_different_days_may_differ_by_a_percent(self):
        holders = [{**h, "shares": h["shares"] * 1.009} if h["name"] == CE else h for h in AMX[:3]]
        equal = [{**h, "shares": 17742515522 * 1.009, "pct": 29.7} if h["name"] == HAJJ else h for h in AMX[:2]]
        assert so._counts_contradict({**holders[2], "shares": 10933355873 * 1.02}, {**holders[2], "shares": 10933355873}, "same_block")
        assert so._counts_contradict(holders[2], {**holders[2], "shares": 10933355873}, "full") is False
        assert so._counts_contradict({**holders[2], "shares": 10933355873 * 1.02}, {**holders[2], "shares": 10933355873}, "full")
        assert so._counts_contradict(equal[1], equal[0], "same_block") is False


class TestAskingAndWhatIsUsed:
    def _reply(self, *relations, model="claude-fable-5-2"):
        return {"relations": list(relations) or [_relation()], "not_a_holder": [], "independent": False,
                "model": model, "input_tokens": 4000, "output_tokens": 300}

    def test_an_answer_is_checked_and_stored_with_the_case(self, bucket, monkeypatch):
        sent = []
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt=None: sent.append((case, model, prompt))
                            or self._reply(_relation(), _relation(inner="Nobody")))
        record = _record()
        res = so.ask(record, by="test")
        assert res == {"asked": 1, "kept": 0, "relations": 1, "rejected": 1, "input_tokens": 4000, "output_tokens": 300}
        assert sent[0][1:] == ("claude-fable-5-2", so.PROMPT) and sent[0][0] == so.case_text(_record())
        stored = json.loads(bucket[record["key"]])
        [answer] = stored["answers"]
        assert (answer["model"], answer["prompt"], answer["by"]) == ("claude-fable-5-2", so.PROMPT_VERSION, "test")
        assert len(answer["relations"]) == 1 and answer["rejected"][0]["rejected"]
        assert record["key"] in so.index()

    def test_nobody_is_asked_twice(self, bucket, monkeypatch):
        calls = []
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt=None: calls.append(model) or self._reply())
        record = _record()
        so.ask(record)
        assert so.ask(so.record_of(_cases({"lei:AMX": AMX})[0][0]))["kept"] == 1 and len(calls) == 1
        assert so.ask(record, again=True)["asked"] == 1 and len(calls) == 2

    def test_a_model_that_cannot_be_asked_stores_nothing(self, bucket, monkeypatch):
        def down(case, model, prompt=None):
            raise footnote_model.Unavailable("no key")
        monkeypatch.setattr(footnote_model, "ask", down)
        with pytest.raises(footnote_model.Unavailable):
            so.ask(_record())
        assert bucket == {}

    def test_a_model_below_the_minimum_is_not_asked(self, bucket, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: pytest.fail("asked"))
        with pytest.raises(footnote_model.Unavailable):
            so.ask(_record(), model="claude-sonnet-5-5")

    def test_the_answer_in_force_is_the_best_models_to_this_prompt(self):
        def a(model, prompt=so.PROMPT_VERSION, at="2026-11-29T10:00:00+00:00"):
            return {"model": model, "prompt": prompt, "asked_at": at, "relations": []}
        record = {"answers": [a("claude-opus-5-5"), a("claude-fable-5-2"), a("claude-mythos-5-2", prompt=0),
                              a("claude-sonnet-5-5"), a("claude-fable-5-2", at="2026-11-30T10:00:00+00:00")]}
        assert so.answer_for(record) is record["answers"][4]
        assert so.answer_for({"answers": [a("claude-sonnet-5-5")]}) is None and so.answer_for(None) is None

    def test_the_task_and_the_budget_are_this_readers_own(self):
        assert footnote_model.worst_case("x" * 300, prompt=so.PROMPT) == (len(so.PROMPT) + 300) // 3 + footnote_model.MAX_TOKENS
        assert so.PROMPT != proxy_footnotes.PROMPT


def _answered(*relations, holders=AMX, model="claude-fable-5-2"):
    record = _record(holders)
    good, bad = so.check({"relations": list(relations)}, record)
    assert bad == [], bad
    record["answers"] = [{"model": model, "prompt": so.PROMPT_VERSION, "asked_at": "2026-11-29T10:00:00+00:00", "relations": good}]
    return record


IDS = {h["name"]: h["id"] for h in AMX}


class TestTheMarks:
    def test_an_inner_holder_is_counted_in_the_outer(self):
        out = so.counted_in(_answered(_relation(), _relation(inner=CE, quote=Q_CE, basis="inferred")), IDS)
        assert out[IDS[TRUST]] == {
            "counted_in": IDS[HAJJ], "counted_in_extent": "full", "counted_in_basis": "stated", "counted_in_quote": Q_TRUST,
            "counted_in_via": None, "counted_in_model": "claude-fable-5-2", "counted_in_source_url": U_HAJJ,
            "counted_in_read_from": "statement"}
        assert out[IDS[CE]]["counted_in_basis"] == "inferred" and IDS[HAJJ] not in out

    def test_a_partial_overlap_marks_nothing(self):
        assert so.counted_in(_answered(_relation(inner=PATRICK, extent="partial")), IDS) == {}

    def test_only_between_holders_the_graph_still_has(self):
        record = _answered(_relation())
        assert so.counted_in(record, {TRUST: IDS[TRUST]}) == {} and so.counted_in(record, {HAJJ: IDS[HAJJ]}) == {}
        assert so.counted_in(record, {TRUST: "one", HAJJ: "one"}) == {}       # one node under two names

    def test_inside_two_holders_it_is_counted_in_the_larger(self):
        """Overbrook235's block stands in two persons' statements."""
        u = [f"{BASE}/00011931252610639{i}/0001193125-26-10639{i}-index.htm" for i in range(3)]
        rows = [_h("Stack", 18.5, 12087690, u[0], form="13D"), _h("Colombo", 18.7, 12229402, u[1], form="13D"),
                _h("Overbrook", 18.4, 12056390, u[2], form="13D")]
        words = "The reporting person shares voting power over the 12,056,390 shares held by the trusts."
        [case] = so.find_cases({"lei:DKS": rows}, text_of=lambda url: "" if url == u[2] else f"item5: {words}")[0]
        record = so.record_of(case)
        good, bad = so.check({"relations": [_relation(inner="Overbrook", outer="Stack", quote=words),
                                            _relation(inner="Overbrook", outer="Colombo", quote=words)]}, record)
        assert bad == []
        record["answers"] = [{"model": "claude-fable-5-2", "prompt": so.PROMPT_VERSION, "relations": good}]
        ids = {"Stack": "s", "Colombo": "c", "Overbrook": "o"}
        assert {k: v["counted_in"] for k, v in so.counted_in(record, ids).items()} == {"o": "c"}
        record["answers"][0]["relations"].reverse()
        assert so.counted_in(record, ids)["o"]["counted_in"] == "c"           # whichever the model named first

    def test_a_case_marks_while_its_holders_stand_on_its_statements(self):
        record = _answered(_relation(), _relation(inner=CE, quote=Q_CE))
        wanted = so.marks_wanted({"lei:AMX": AMX}, [record])
        assert {k: v["counted_in"] for k, v in wanted.items()} == {
            (IDS[TRUST], "lei:AMX"): IDS[HAJJ], (IDS[CE], "lei:AMX"): IDS[HAJJ]}
        # re-minted node ids are found by name and statement
        again = [{**h, "id": "new:" + h["name"], "issuer": "lei:NEW"} for h in AMX]
        assert set(so.marks_wanted({"lei:NEW": again}, [record])) == {("new:" + TRUST, "lei:NEW"), ("new:" + CE, "lei:NEW")}

    def test_a_holder_with_a_newer_statement_takes_its_relations_out_of_force(self):
        record = _answered(_relation(), _relation(inner=CE, quote=Q_CE))
        moved = [{**h, "url": U_TRUST.replace("009667", "077777")} if h["name"] == TRUST else h for h in AMX]
        assert set(so.marks_wanted({"lei:AMX": moved}, [record])) == {(IDS[CE], "lei:AMX")}
        refiled = [{**h, "url": U_HAJJ.replace("010293", "088888")} if h["name"] == HAJJ else h for h in AMX]
        assert so.marks_wanted({"lei:AMX": refiled}, [record]) == {}
        assert so.marks_wanted({"lei:AMX": [h for h in AMX if h["name"] != HAJJ]}, [record]) == {}
        assert so.marks_wanted({}, [record]) == {}

    def test_two_nodes_of_one_name_on_one_statement_are_nobodys_mark(self):
        """A doubled node: which of the two the case meant, nobody can say."""
        record = _answered(_relation())
        doubled = AMX + [{**AMX[1], "id": "id:the-double"}]
        assert so.marks_wanted({"lei:AMX": doubled}, [record]) == {}


class TestTheManualPass:
    @pytest.fixture
    def graph(self, monkeypatch):
        monkeypatch.setattr(so, "holders_in_graph", lambda: {"lei:AMX": AMX})
        monkeypatch.setattr(so, "fetch_text", lambda url: TEXTS[url])
        monkeypatch.setattr(so.find_cases, "__defaults__", (TEXTS.get, None))

    def test_a_dry_run_says_what_would_be_asked_and_keeps_nothing(self, bucket, graph, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: pytest.fail("asked"))
        res = so.read_statements(dry_run=True)
        assert (res["companies"], res["cases"], res["to_ask"], res["asked"]) == (1, 1, 1, 0)
        assert res["worst_case"] == footnote_model.worst_case(so.case_text(_record()), prompt=so.PROMPT)
        assert res["lines"] == ["AMERICA MOVIL SAB DE CV/ — Series B Shares: 6 holders, 4 statements, 103.32 % (no answer yet)"]
        assert bucket == {}

    def test_the_pass_asks_once_and_stops_at_a_model_that_cannot_be_asked(self, bucket, graph, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt=None: {
            "relations": [_relation()], "not_a_holder": [], "independent": False, "model": model,
            "input_tokens": 10, "output_tokens": 5})
        res = so.read_statements()
        assert (res["asked"], res["relations"], res["input_tokens"], res["stopped"]) == (1, 1, 10, None)
        assert so.read_statements()["kept"] == 1

        def over(case, model, prompt=None):
            raise footnote_model.OverBudget("the token limit per run would be passed")
        monkeypatch.setattr(footnote_model, "ask", over)
        assert so.read_statements(again=True)["stopped"] == "the token limit per run would be passed"
