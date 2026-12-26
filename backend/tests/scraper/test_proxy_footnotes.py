"""The footnote reader's storage, checks and model gate (app/scraper/proxy_footnotes.py).

The model proposes, code checks: every test here is about what the code lets
through — the model itself is a stub.
"""
import json

import pytest

from app.scraper import footnote_model, proxy_footnotes as pf

URL = "https://www.sec.gov/Archives/edgar/data/1319161/000119312526012345/d1def14a.htm"

HTML = """<html><body>
<p>The following table sets forth beneficial ownership as of January 6, 2026.</p>
<table>
<tr><th>Name of Beneficial Owner</th><th>Shares of Class B Common Stock</th><th>Percent of Class B</th></tr>
<tr><td>AI Entertainment Holdings LLC (2)</td><td>372,000,000</td><td>99.3%</td></tr>
<tr><td>Entertainment Holdings II LLC (2)</td><td>125,000,000</td><td>33.3%</td></tr>
<tr><td>Len Blavatnik (12)</td><td>374,000,000</td><td>99.8%</td></tr>
<tr><td>Small Holder LP</td><td>1,000</td><td>1.0%</td></tr>
</table>
<p>(2) EH is a wholly-owned subsidiary of AIEH. Shares of Class B Common Stock directly owned by EH are
included in the number of shares of Class B Common Stock beneficially owned by AIEH.</p>
<p>(12) Represents shares held by entities over which Len Blavatnik either exercises or may be deemed to
exercise direct or indirect control as of the date of this proxy statement.</p>
</body></html>"""

ROWS = [{"name": "AI Entertainment Holdings LLC", "stake_pct": 99.3, "share_class": "Class B"},
        {"name": "Entertainment Holdings II LLC", "stake_pct": 33.3, "share_class": "Class B"},
        {"name": "Len Blavatnik", "stake_pct": 99.8, "share_class": "Class B"},
        {"name": "Small Holder LP", "stake_pct": 1.0, "share_class": "Class B"}]
QUOTE = ("Shares of Class B Common Stock directly owned by EH are included in the number of shares of "
         "Class B Common Stock beneficially owned by AIEH.")
CONTROL = "Represents shares held by entities over which Len Blavatnik either exercises or may be deemed to exercise"


@pytest.fixture
def bucket(monkeypatch):
    """An object store in memory."""
    store: dict[str, bytes] = {}
    monkeypatch.setattr(pf.objectstore, "enabled", lambda: True)
    monkeypatch.setattr(pf.objectstore, "get", lambda key: store.get(key))
    monkeypatch.setattr(pf.objectstore, "put", lambda key, data, content_type="": store.__setitem__(key, data) or True)
    monkeypatch.setattr(pf.objectstore, "keys", lambda prefix: sorted(k for k in store if k.startswith(prefix)))
    monkeypatch.setattr(pf.objectstore, "delete", lambda key: store.pop(key, None) is not None or True)
    monkeypatch.setattr(pf, "_kept", set())
    return store


def _record(**over):
    tables, notes = pf.extract(HTML)
    return {"v": pf.RECORD_VERSION, "url": URL, "rows": ROWS, "tables": tables, "notes": notes, "answers": [], **over}


def _group():
    [g] = pf.over_100(ROWS)
    return g


def _relation(**over):
    return {"inner": "Entertainment Holdings II LLC", "outer": "AI Entertainment Holdings LLC", "extent": "full",
            "basis": "stated", "quote": QUOTE, **over}


class TestWhichModelMaySpeak:
    @pytest.mark.parametrize("model, ok", [
        ("claude-fable-5-2", True), ("claude-mythos-5-2", True), ("claude-opus-5-5", True),
        ("claude-opus-5", False), ("claude-opus-4-8", False), ("claude-sonnet-5-5", False), ("claude-haiku-5-5", False),
        ("gpt-9", False), ("claude-opus-5-5-20260401", False), ("", False), (None, False),
    ])
    def test_the_minimum_is_opus_5_5(self, model, ok):
        assert pf.meets_minimum(model, "claude-opus-5-5") is ok

    def test_a_family_outranks_a_version(self):
        assert pf.model_rank("claude-fable-5") > pf.model_rank("claude-opus-5-5") > pf.model_rank("claude-sonnet-5-5")

    def test_a_minimum_that_is_no_model_admits_nobody(self):
        assert pf.meets_minimum("claude-fable-5-2", "the-best-one") is False


class TestTheRecord:
    def test_the_key_is_the_filing(self):
        assert pf.key_for(URL) == "footnotes/0001319161/000119312526012345.json"
        assert pf.key_for("https://example.com/x.htm") is None and pf.key_for(None) is None

    def test_the_tables_and_the_text_after_them_are_kept_apart(self):
        tables, notes = pf.extract(HTML)
        assert "AI Entertainment Holdings LLC (2) | 372,000,000 | 99.3%" in tables
        assert "wholly-owned subsidiary of AIEH" in notes and "372,000,000" not in notes
        assert "wholly-owned" not in tables

    def test_a_filing_without_a_table_keeps_nothing(self, bucket):
        assert pf.extract("<html><body><p>No table here.</p></body></html>") == ("", "")
        assert pf.keep({"url": URL}, "<html><body><p>No table here.</p></body></html>") is None and not bucket

    def test_every_table_is_kept_once(self, bucket):
        rec = pf.keep({"url": URL, "form": "DEF 14A", "date": "2026-01-20"}, HTML)
        assert rec["form"] == "DEF 14A" and rec["filed"] == "2026-01-20" and rec["answers"] == []
        assert [r["name"] for r in rec["rows"]][:2] == ["AI Entertainment Holdings LLC", "Entertainment Holdings II LLC"]
        stored = json.loads(bucket[pf.key_for(URL)])
        assert "wholly-owned subsidiary of AIEH" in stored["notes"]
        before = dict(bucket)
        assert pf.keep({"url": URL}, HTML) is None and bucket == before       # the same process: not even read again

    def test_a_record_in_the_bucket_is_not_rewritten(self, bucket):
        bucket[pf.key_for(URL)] = json.dumps(_record(answers=[{"model": "claude-opus-5-5"}])).encode()
        before = dict(bucket)
        assert pf.keep({"url": URL}, HTML)["answers"] == [{"model": "claude-opus-5-5"}] and bucket == before

    def test_a_new_record_version_keeps_the_answers(self, bucket):
        bucket[pf.key_for(URL)] = json.dumps({"v": 0, "url": URL, "answers": [{"model": "claude-opus-5-5"}]}).encode()
        rec = pf.keep({"url": URL}, HTML)
        assert rec["v"] == pf.RECORD_VERSION and rec["answers"] == [{"model": "claude-opus-5-5"}] and rec["notes"]

    def test_the_store_off_keeps_nothing(self, bucket, monkeypatch):
        monkeypatch.setattr(pf.objectstore, "enabled", lambda: False)
        assert pf.keep({"url": URL}, HTML) is None and not bucket

    def test_the_table_pass_survives_a_failing_copy(self, monkeypatch):
        from app.scraper import table_pass
        monkeypatch.setattr(pf, "keep", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("bucket down")))
        table_pass._keep_footnotes({"url": URL}, HTML)                        # no raise


class TestOver100:
    def test_a_class_over_100_is_asked_about_largest_row_first(self):
        assert pf.over_100(ROWS) == [{"share_class": "Class B", "sum": 232.4, "trigger": "over_100", "rows": [
            ("Len Blavatnik", 99.8), ("AI Entertainment Holdings LLC", 99.3), ("Entertainment Holdings II LLC", 33.3)]}]

    def test_under_100_a_single_row_and_other_classes_are_not(self):
        assert pf.over_100([{"name": "A", "stake_pct": 60.0, "share_class": None},
                            {"name": "B", "stake_pct": 30.0, "share_class": None}]) == []
        assert pf.over_100([{"name": "A", "stake_pct": 100.0, "share_class": "Class A"},
                            {"name": "B", "stake_pct": 90.0, "share_class": "Class B"}]) == []

    def test_rows_of_one_percent_are_the_writers_block_already(self):
        # Molson's two family companies, 50.0 each beside 30: the writer leaves both out
        rows = [{"name": "X Corp", "stake_pct": 60.0, "share_class": None}, {"name": "Y Corp", "stake_pct": 60.0, "share_class": None},
                {"name": "Z Corp", "stake_pct": 30.0, "share_class": None}]
        assert pf.over_100(rows) == []
        # … one company among people (Skydance): the company's row is written, and is one row under 100
        rows[1]["name"] = "David Ellison"
        assert pf.over_100(rows) == []


SIGN_HTML = """<html><body>
<table>
<tr><th>Name of Beneficial Owner</th><th>Shares</th><th>Percent</th></tr>
<tr><td>Eric S. Yuan (1)</td><td>22,500,000</td><td>10.0%</td></tr>
<tr><td>Yuan Family Trust (1)</td><td>22,500,000</td><td>10.0%</td></tr>
<tr><td>The Vanguard Group (2)</td><td>13,000,000</td><td>5.8%</td></tr>
<tr><td>BlackRock, Inc. (3)</td><td>13,050,000</td><td>5.8%</td></tr>
<tr><td>Emergence Capital Partners LP (4)</td><td>18,000,000</td><td>8.0%</td></tr>
<tr><td>Santiago Subotovsky (4)</td><td>18,100,000</td><td>8.1%</td></tr>
<tr><td>Round Number LLC (5)</td><td>5,000</td><td>6.0%</td></tr>
<tr><td>Other Round LLC (6)</td><td>5,000</td><td>6.1%</td></tr>
</table>
<p>(1) Consists of shares held of record by the Yuan Family Trust, of which Mr. Yuan is trustee.</p>
<p>(2) Based on a Schedule 13G/A filed by The Vanguard Group.</p>
<p>(3) Based on a Schedule 13G/A filed by BlackRock, Inc.</p>
<p>(4) Mr. Subotovsky is a managing member of the general partner of Emergence Capital Partners LP and may
be deemed to share voting power over the shares it holds.</p>
<p>(5) The address of Round Number LLC is 1 Main Street.</p>
<p>(6) The address of Other Round LLC is 2 Main Street.</p>
</body></html>"""
YUAN, TRUST_ROW, EMERGENCE, SANTIAGO = "Eric S. Yuan", "Yuan Family Trust", "Emergence Capital Partners LP", "Santiago Subotovsky"
SIGN_ROWS = [{"name": n, "stake_pct": p, "share_class": None} for n, p in (
    (YUAN, 10.0), (TRUST_ROW, 10.0), ("The Vanguard Group", 5.8), ("BlackRock, Inc.", 5.8),
    (EMERGENCE, 8.0), (SANTIAGO, 8.1), ("Round Number LLC", 6.0), ("Other Round LLC", 6.1))]


def _sign_record(rows=None, html=SIGN_HTML, **over):
    tables, notes = pf.extract(html)
    return {"v": pf.RECORD_VERSION, "url": URL, "rows": SIGN_ROWS if rows is None else rows, "tables": tables, "notes": notes,
            "answers": [], **over}


class TestASignOfOverlapUnder100:
    """Findings item 174: a class under 100 % is asked about when two of its
    rows show a sign of being one block."""

    def test_the_same_share_count_and_one_footnote_naming_both(self):
        [g] = pf.signs(_sign_record())
        assert (g["share_class"], g["sum"], g["trigger"]) == (None, 59.8, "sign")
        assert g["signs"] == [(YUAN, TRUST_ROW, "count"), (EMERGENCE, SANTIAGO, "footnote")]
        # the rows of the pairs, largest first — not the table's other holders
        assert g["rows"] == [(YUAN, 10.0), (TRUST_ROW, 10.0), (SANTIAGO, 8.1), (EMERGENCE, 8.0)]

    def test_the_same_percent_is_no_sign(self):
        rows = [r for r in SIGN_ROWS if r["name"] in ("The Vanguard Group", "BlackRock, Inc.")]
        assert pf.signs(_sign_record(rows)) == []

    def test_a_small_equal_count_is_a_round_number(self):
        rows = [r for r in SIGN_ROWS if "Round" in r["name"]]
        assert pf.signs(_sign_record(rows)) == []

    def test_a_footnote_names_a_person_by_title_and_surname_and_a_company_by_its_first_two_words(self):
        html = SIGN_HTML.replace("Emergence Capital Partners LP and may", "Emergence Capital and may")
        rows = [r for r in SIGN_ROWS if r["name"] in (EMERGENCE, SANTIAGO)]
        assert [g["signs"] for g in pf.signs(_sign_record(rows, html))] == [[(EMERGENCE, SANTIAGO, "footnote")]]
        # … and one word of a name names nobody
        html = SIGN_HTML.replace("Emergence Capital Partners LP and may", "Emergence and may")
        assert pf.signs(_sign_record(rows, html)) == []

    def test_two_footnotes_each_naming_one_are_no_sign(self):
        html = SIGN_HTML.replace("general partner of Emergence Capital Partners LP and may",
                                 "general partner.</p><p>(7) Emergence Capital Partners LP may")
        rows = [r for r in SIGN_ROWS if r["name"] in (EMERGENCE, SANTIAGO)]
        assert pf.signs(_sign_record(rows, html)) == []

    def test_rows_under_five_percent_and_other_classes_are_not_paired(self):
        rows = [{**r, "stake_pct": 4.9} if r["name"] == TRUST_ROW else r for r in SIGN_ROWS[:2]]
        assert pf.signs(_sign_record(rows)) == []
        rows = [{**r, "share_class": "Class B"} if r["name"] == TRUST_ROW else {**r, "share_class": "Class A"}
                for r in SIGN_ROWS[:2]]
        assert pf.signs(_sign_record(rows)) == []

    def test_a_row_the_tables_text_does_not_show_has_no_count(self):
        rec = _sign_record(SIGN_ROWS[:2], tables="Somebody Else | 22,500,000 | 10.0%\n", notes="")
        assert pf.signs(rec) == []

    def test_a_class_over_100_is_asked_as_before_not_for_a_sign(self):
        rec = _record()
        assert pf.signs(rec) == [] and [g["trigger"] for g in pf.in_question(rec)] == ["over_100"]
        both = _sign_record(SIGN_ROWS + ROWS, tables=pf.extract(SIGN_HTML)[0] + pf.extract(HTML)[0],
                            notes=pf.extract(SIGN_HTML)[1])
        assert [(g["share_class"], g["trigger"]) for g in pf.in_question(both)] == [("Class B", "over_100"), (None, "sign")]

    def test_a_class_over_100_with_equal_counts_is_one_question_not_two(self):
        rows = [{**SIGN_ROWS[0], "stake_pct": 60.0}, {**SIGN_ROWS[1], "stake_pct": 60.1}]
        rec = _sign_record(rows)
        assert pf.signs(rec) == [] and [g["trigger"] for g in pf.in_question(rec)] == ["over_100"]

    def test_no_record_no_sign(self):
        assert pf.signs(None) == [] and pf.in_question(None) == [] and pf.signs({"rows": SIGN_ROWS}) == []

    def test_the_model_is_told_which_rows_and_why_with_the_prompt_for_a_sign(self, bucket, monkeypatch):
        sent = []
        reply = {"relations": [{"inner": TRUST_ROW, "outer": YUAN, "extent": "full", "basis": "stated",
                                "quote": "Consists of shares held of record by the Yuan Family Trust, of which Mr. Yuan is trustee."}],
                 "not_a_holder": [], "independent": False, "model": "claude-fable-5-2", "input_tokens": 4000, "output_tokens": 200}
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt: sent.append((case, prompt)) or reply)
        rec = _sign_record()
        assert pf.ask("Zoom Communications Inc", rec)["relations"] == 1
        [(case, prompt)] = sent
        assert prompt == pf.SIGN_PROMPT and "more than 100 %" not in prompt and "The sign is a reason to look" in prompt
        assert f"THE SIGNS:\n- {YUAN} / {TRUST_ROW}: the same share count\n- {EMERGENCE} / {SANTIAGO}: one footnote names both" in case
        assert "- The Vanguard Group" not in case.split("=== OWNERSHIP TABLE")[0]
        [a] = json.loads(bucket[pf.key_for(URL)])["answers"]
        assert (a["trigger"], a["prompt"], a["signs"][0]) == ("sign", pf.SIGN_PROMPT_VERSION, [YUAN, TRUST_ROW, "count"])
        [r] = pf.relations_for(rec)
        assert (r["inner"], r["outer"], r["share_class"]) == (TRUST_ROW, YUAN, None)
        assert pf.counted_in(rec, {TRUST_ROW: "t", YUAN: "p"})["t"]["counted_in"] == "p"
        assert pf.ask("Zoom Communications Inc", rec) == {**dict.fromkeys(("asked", "relations", "rejected", "input_tokens", "output_tokens"), 0), "kept": 1}

    def test_an_answer_to_the_other_question_is_not_in_force(self):
        g = pf.signs(_sign_record())[0]
        old = {"model": "claude-fable-5-2", "prompt": pf.PROMPT_VERSION, "share_class": None, "relations": []}
        assert pf.answer_for(_sign_record(answers=[old]), g) is None              # asked when the class was "over 100"
        # … whatever the two prompts' version counts happen to be
        assert pf.answer_for(_sign_record(answers=[{**old, "prompt": pf.SIGN_PROMPT_VERSION}]), g) is None
        assert pf.answer_for(_record(answers=[{**old, "share_class": "Class B", "trigger": "sign"}]), "Class B") is None
        mine = {**old, "trigger": "sign", "prompt": pf.SIGN_PROMPT_VERSION}
        assert pf.answer_for(_sign_record(answers=[mine]), g) == mine
        assert pf.answer_for(_sign_record(answers=[{**mine, "prompt": pf.SIGN_PROMPT_VERSION + 1}]), g) is None
        assert pf.answer_for(_record(answers=[{**mine, "share_class": "Class B"}]), "Class B") is None
        assert pf.prompt_of(g) == (pf.SIGN_PROMPT_VERSION, pf.SIGN_PROMPT) and pf.prompt_of(_group()) == (pf.PROMPT_VERSION, pf.PROMPT)

    def test_the_manual_pass_lists_them_apart_and_counts_their_tokens_with_their_prompt(self, monkeypatch):
        monkeypatch.setattr(pf, "tables_in_graph", lambda: [{"id": "sec:1", "name": "Warner", "url": "w"},
                                                            {"id": "sec:2", "name": "Zoom", "url": "z"},
                                                            {"id": "sec:3", "name": "Plain", "url": "p"}])
        records = {"w": _record(), "z": _sign_record(), "p": _sign_record(SIGN_ROWS[2:4])}
        monkeypatch.setattr(pf, "_record_of", lambda url: records[url])
        res = pf.read_tables(dry_run=True)
        assert (res["tables"], res["over_100"], res["signs"], res["to_ask"]) == (3, 1, 1, 2)
        assert res["lines"][1] == (f"Zoom — class not named: 4 rows, 59.8 %, a sign of overlap: {YUAN} / {TRUST_ROW} (same share count); "
                                   f"{EMERGENCE} / {SANTIAGO} (one footnote names both) (no answer yet)")
        g = pf.signs(records["z"])[0]
        assert res["worst_case"] == (footnote_model.worst_case(pf.case_text("Warner", _group(), records["w"]), pf.PROMPT)
                                     + footnote_model.worst_case(pf.case_text("Zoom", g, records["z"]), pf.SIGN_PROMPT))
        assert pf.read_tables(dry_run=True, limit=1)["signs"] == 0                # the limit counts both kinds
        monkeypatch.setattr(pf, "tables_in_graph", lambda: [{"id": "sec:2", "name": "Zoom", "url": "z"},
                                                            {"id": "sec:1", "name": "Warner", "url": "w"}])
        res = pf.read_tables(dry_run=True, limit=1)
        assert (res["signs"], res["over_100"]) == (1, 0)


class TestTheCheck:
    def test_a_quoted_relation_between_two_rows_stands(self):
        good, bad = pf.check({"relations": [_relation()]}, _group(), _record())
        assert bad == [] and good == [{"inner": "Entertainment Holdings II LLC", "outer": "AI Entertainment Holdings LLC",
                                       "extent": "full", "basis": "stated", "quote": QUOTE}]

    def test_a_quote_may_break_lines_where_the_filing_does(self):
        good, _ = pf.check({"relations": [_relation(quote=QUOTE.replace("included in", "included\n  in"))]}, _group(), _record())
        assert len(good) == 1

    @pytest.mark.parametrize("change, why", [
        ({"quote": "AI Entertainment Holdings LLC (2) | 372,000,000 | 99.3%"}, "quote"),      # a table row proves nothing
        ({"quote": "Shares directly owned by EH are included in AIEH's number."}, "quote"),   # a paraphrase
        ({"quote": "EH is a"}, "quote"),                                                      # too short to mean anything
        ({"inner": "Access Industries"}, "no row"),
        ({"outer": "Small Holder LP"}, "no row"),                                             # a row, but not one in question
        ({"outer": "Entertainment Holdings II LLC"}, "itself"),
        ({"extent": "mostly"}, "extent"),
        ({"basis": "guessed"}, "basis"),
    ])
    def test_what_does_not_stand(self, change, why):
        good, bad = pf.check({"relations": [_relation(**change)]}, _group(), _record())
        assert good == [] and why in bad[0]["rejected"]

    def test_a_pair_is_reported_once(self):
        good, bad = pf.check({"relations": [_relation(), _relation(inner="AI Entertainment Holdings LLC",
                                                                   outer="Entertainment Holdings II LLC")]}, _group(), _record())
        assert len(good) == 1 and "twice" in bad[0]["rejected"]

    def test_a_name_is_matched_spaces_and_case_aside(self):
        good, _ = pf.check({"relations": [_relation(inner="entertainment holdings II  LLC ")]}, _group(), _record())
        assert good[0]["inner"] == "Entertainment Holdings II LLC"

    def test_an_inferred_relation_is_kept_as_inferred(self):
        good, _ = pf.check({"relations": [_relation(inner="AI Entertainment Holdings LLC", outer="Len Blavatnik",
                                                    basis="inferred", quote=CONTROL)]}, _group(), _record())
        assert good[0]["basis"] == "inferred"


def _answer(model="claude-fable-5-2", at="2026-11-28T10:00:00+00:00", prompt=None, cls="Class B", relations=None):
    return {"model": model, "asked_at": at, "prompt": pf.PROMPT_VERSION if prompt is None else prompt, "share_class": cls,
            "relations": [_relation()] if relations is None else relations}


class TestTheAnswerInForce:
    def test_nobody_asked_no_answer(self):
        assert pf.answer_for(_record(), "Class B") is None and pf.relations_for(_record()) == []

    def test_a_model_below_the_minimum_is_not_used(self):
        assert pf.answer_for(_record(answers=[_answer("claude-sonnet-5-5")]), "Class B") is None

    def test_an_answer_to_an_older_prompt_is_not_used(self):
        assert pf.answer_for(_record(answers=[_answer(prompt=pf.PROMPT_VERSION - 1)]), "Class B") is None

    def test_the_most_capable_model_then_the_newest(self):
        rec = _record(answers=[_answer("claude-fable-5-2", "2026-11-28T10:00:00+00:00"),
                               _answer("claude-opus-5-5", "2026-11-29T10:00:00+00:00", relations=[]),
                               _answer("claude-fable-5-2", "2026-11-28T12:00:00+00:00")])
        assert pf.answer_for(rec, "Class B")["asked_at"] == "2026-11-28T12:00:00+00:00"

    def test_another_class_s_answer_is_another_s(self):
        assert pf.answer_for(_record(answers=[_answer(cls="Class A")]), "Class B") is None

    def test_the_relations_name_their_model_and_filing(self):
        [r] = pf.relations_for(_record(answers=[_answer()]))
        assert (r["model"], r["url"], r["share_class"], r["basis"]) == ("claude-fable-5-2", URL, "Class B", "stated")


class TestAsking:
    def _reply(self, **over):
        return {"relations": [_relation(), _relation(inner="Small Holder LP")], "not_a_holder": [], "independent": False,
                "model": "claude-fable-5-2", "input_tokens": 5000, "output_tokens": 300, **over}

    def test_an_answer_is_checked_and_stored(self, bucket, monkeypatch):
        cases = []
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt: cases.append((case, model, prompt)) or self._reply())
        rec = _record()
        res = pf.ask("Warner Music Group Corp.", rec)
        assert res == {"asked": 1, "kept": 0, "relations": 1, "rejected": 1, "input_tokens": 5000, "output_tokens": 300}
        [(case, model, prompt)] = cases
        assert (model, prompt) == ("claude-fable-5-2", pf.PROMPT) and case.startswith("COMPANY: Warner Music Group Corp.\nSHARE CLASS IN QUESTION: Class B")
        assert "- Len Blavatnik : 99.8" in case and "=== TEXT AFTER THE TABLE (footnotes) ===" in case
        [a] = json.loads(bucket[pf.key_for(URL)])["answers"]
        assert (a["model"], a["prompt"], a["by"], a["share_class"]) == ("claude-fable-5-2", pf.PROMPT_VERSION, "operator", "Class B")
        assert len(a["relations"]) == 1 and a["rejected"][0]["inner"] == "Small Holder LP"       # what was dropped is kept too
        assert pf.relations_for(rec)[0]["quote"] == QUOTE

    def test_nobody_is_asked_twice(self, bucket, monkeypatch):
        calls = []
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt: calls.append(model) or self._reply())
        rec = _record()
        pf.ask("W", rec)
        assert pf.ask("W", rec)["asked"] == 0 and pf.ask("W", rec)["kept"] == 1 and calls == ["claude-fable-5-2"]
        assert pf.ask("W", rec, again=True)["asked"] == 1                              # unless told to
        assert pf.ask("W", rec, model="claude-opus-5-5")["asked"] == 1                 # another model is another answer
        assert len(rec["answers"]) == 3

    def test_the_answer_ranks_by_the_model_asked_for(self, bucket, monkeypatch):
        # the API may report a dated id; the answer must still rank
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt: self._reply(model="claude-fable-5-2-20261101"))
        rec = _record()
        pf.ask("W", rec)
        assert rec["answers"][0]["model"] == "claude-fable-5-2" and rec["answers"][0]["served_by"] == "claude-fable-5-2-20261101"
        assert pf.answer_for(rec, "Class B") is not None

    def test_a_model_that_cannot_be_asked_stores_nothing(self, bucket, monkeypatch):
        def down(case, model, prompt):
            raise footnote_model.Unavailable("HTTP 529")
        monkeypatch.setattr(footnote_model, "ask", down)
        rec = _record()
        with pytest.raises(footnote_model.Unavailable):
            pf.ask("W", rec)
        assert rec["answers"] == [] and not bucket

    def test_a_model_below_the_minimum_is_not_asked(self, bucket, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt: pytest.fail("asked"))
        with pytest.raises(footnote_model.Unavailable, match="below the minimum"):
            pf.ask("W", _record(), model="claude-sonnet-5-5")

    def test_a_table_under_100_asks_nobody(self, bucket, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt: pytest.fail("asked"))
        assert pf.ask("W", _record(rows=ROWS[1:2]))["asked"] == 0


class _Usage:
    input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens = 100, 40, 900, 0


class _Text:
    type = "text"

    def __init__(self, text):
        self.text = text


class _Response:
    stop_reason, model = "end_turn", "claude-fable-5-2"

    def __init__(self, **over):
        self.usage = _Usage()
        self.content = [_Text(json.dumps({"relations": [_relation()], "not_a_holder": [], "independent": False}))]
        self.__dict__.update(over)


#: what the API counts for the request's text, and the worst case `ask` then reserves:
#: the count, its slack (2 %, at least 16) and the longest answer
COUNTED = 1000
NEED = COUNTED + 20 + footnote_model.MAX_TOKENS


def _ledger(store):
    """The month's entries, without the path and the request's id."""
    return sorted(k.split(".", 1)[1] for k in store if k.startswith(footnote_model._entries()))


@pytest.fixture
def budget(monkeypatch, bucket):
    """A fresh run, the default limits, the ledger in the in-memory bucket."""
    monkeypatch.setattr(footnote_model, "_run", {"tokens": 0, "unrecorded": False, "requests": 0})
    monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_RUN", 500_000)
    monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_MONTH", 2_000_000)
    return bucket


class TestTheModelCall:
    def _client(self, monkeypatch, result, count=COUNTED):
        import anthropic
        sent = {}

        class Messages:
            def count_tokens(self, **kwargs):
                sent["counted"] = kwargs
                if isinstance(count, Exception):
                    raise count
                return type("Count", (), {"input_tokens": count})()

            def create(self, **kwargs):
                sent.update(kwargs)
                if isinstance(result, Exception):
                    raise result
                return result

        class Client:
            def __init__(self, api_key=None):
                sent["api_key"] = api_key
            messages = Messages()
        monkeypatch.setattr(anthropic, "Anthropic", Client)
        monkeypatch.setattr(footnote_model.settings, "ANTHROPIC_API_KEY", "k" * 12)
        counted = []
        monkeypatch.setattr(footnote_model.source_calls, "count", lambda source, kind, n=1, what="": counted.append((source, kind, what)))
        return sent, counted

    def test_one_request_the_task_as_the_cached_system_prompt(self, monkeypatch, budget):
        sent, counted = self._client(monkeypatch, _Response())
        out = footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert sent["model"] == "claude-fable-5-2" and sent["messages"] == [{"role": "user", "content": "THE CASE"}]
        assert sent["system"] == [{"type": "text", "text": pf.PROMPT, "cache_control": {"type": "ephemeral"}}]
        fmt = sent["output_config"]["format"]
        assert fmt["type"] == "json_schema" and set(fmt["schema"]["properties"]) == {"relations", "not_a_holder", "independent"}
        assert "thinking" not in sent and "temperature" not in sent        # Fable rejects both
        assert out["relations"][0]["quote"] == QUOTE and (out["input_tokens"], out["output_tokens"]) == (1000, 40)
        assert counted == [("anthropic", "ok", "claude-fable-5-2")]

    @pytest.mark.parametrize("over", [{"stop_reason": "refusal"}, {"stop_reason": "max_tokens"},
                                      {"content": [_Text('{"relations": [{"inner": "cut o')]},
                                      {"content": [_Text('{"relations": [], "not_a_holder": []}')]}])
    def test_a_refusal_or_a_cut_off_answer_is_no_answer_and_still_counted(self, monkeypatch, budget, over):
        self._client(monkeypatch, _Response(**over))
        with pytest.raises(footnote_model.NoAnswer, match="no answer") as exc:
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        # what it cost goes with it, for a reader that keeps it with its case (item 258)
        assert (exc.value.model, exc.value.input_tokens, exc.value.output_tokens) == ("claude-fable-5-2", 1000, 40)
        assert isinstance(exc.value, footnote_model.Unavailable)        # the table reader still stops at it
        assert footnote_model.usage() == {"requests": 1, "input_tokens": 1000, "output_tokens": 40, "reserved": 0}   # it was paid for

    def test_no_key_nobody_is_asked(self, monkeypatch, budget):
        sent, _ = self._client(monkeypatch, _Response())
        monkeypatch.setattr(footnote_model.settings, "ANTHROPIC_API_KEY", "")
        with pytest.raises(footnote_model.Unavailable, match="ANTHROPIC_API_KEY"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "model" not in sent

    def test_an_api_error_is_counted_and_unavailable(self, monkeypatch, budget):
        import anthropic
        import httpx2
        response = httpx2.Response(401, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
        err = anthropic.AuthenticationError("invalid x-api-key", response=response, body=None)
        _, counted = self._client(monkeypatch, err)
        with pytest.raises(footnote_model.Unavailable, match="HTTP 401"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert counted == [("anthropic", "refused", "claude-fable-5-2")]
        assert footnote_model.usage() == {"requests": 0, "input_tokens": 0, "output_tokens": 0, "reserved": 0}   # refused: nothing spent, nothing held


class TestTheTokenBudget:
    """Every request is paid for: none is sent that could pass a limit — one
    budget for every reader, whoever asks and from how many processes."""
    _client = TestTheModelCall._client

    def test_every_request_is_an_entry_of_its_own_in_the_months_ledger(self, monkeypatch, budget):
        self._client(monkeypatch, _Response())
        footnote_model.ask("A", "claude-fable-5-2", pf.PROMPT)
        footnote_model.ask("B", "claude-fable-5-2", pf.PROMPT)
        assert _ledger(budget) == ["spent-1000-40.json", "spent-1000-40.json"]          # the reservations are gone
        assert len({k for k in budget if k.startswith(footnote_model._entries())}) == 2
        assert footnote_model.usage() == {"requests": 2, "input_tokens": 2000, "output_tokens": 80, "reserved": 0}
        assert footnote_model._run["tokens"] == 2080

    def test_the_text_is_counted_by_the_api_before_it_is_sent(self, monkeypatch, budget):
        sent, _ = self._client(monkeypatch, _Response(), count=30_000)
        monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_RUN", 30_000 + 600 + footnote_model.MAX_TOKENS - 1)
        with pytest.raises(footnote_model.OverBudget, match=f"the next request may take {30_600 + footnote_model.MAX_TOKENS:,}"):
            footnote_model.ask("x", "claude-fable-5-2", pf.PROMPT)         # three characters: the estimate would have let it through
        assert "max_tokens" not in sent and _ledger(budget) == []
        assert sent["counted"]["messages"] == [{"role": "user", "content": "x"}] and sent["counted"]["system"][0]["text"] == pf.PROMPT
        assert set(sent["counted"]) == {"model", "system", "messages", "output_config"}   # the schema is text sent too

    def test_a_count_the_api_cannot_give_sends_nothing(self, monkeypatch, budget):
        import anthropic
        import httpx2
        err = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages/count_tokens"))
        sent, counted = self._client(monkeypatch, _Response(), count=err)
        with pytest.raises(footnote_model.Unavailable, match="not reached"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "max_tokens" not in sent and _ledger(budget) == []
        assert counted == [("anthropic", "error", "claude-fable-5-2 (count)")]

    def test_the_worst_case_is_reserved_while_the_request_is_on_its_way(self, monkeypatch, budget):
        seen = []

        class Watching(_Response):
            @property
            def usage(self):                       # read by `_spend`, after the request and before the entry is replaced
                seen.append(_ledger(budget))
                return _Usage()

            @usage.setter
            def usage(self, value):
                pass
        self._client(monkeypatch, Watching())
        footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert seen == [[f"reserved-{NEED}.json"]]
        assert _ledger(budget) == ["spent-1000-40.json"]

    def test_the_estimate_of_a_dry_run_is_the_text_and_the_longest_answer(self):
        assert footnote_model.worst_case("x" * 3000, pf.PROMPT) == (len(pf.PROMPT) + 3000) // 3 + footnote_model.MAX_TOKENS
        assert footnote_model.worst_case("x" * 3000, "y" * 300, max_tokens=2000) == 1100 + 2000

    @pytest.mark.parametrize("limit", ["FOOTNOTE_TOKENS_PER_RUN", "FOOTNOTE_TOKENS_PER_MONTH"])
    def test_a_request_whose_worst_case_passes_a_limit_is_not_sent(self, monkeypatch, budget, limit):
        sent, counted = self._client(monkeypatch, _Response())
        monkeypatch.setattr(footnote_model.settings, limit, NEED + 1039)      # one token short of a second request
        footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        sent.pop("max_tokens")
        with pytest.raises(footnote_model.OverBudget, match=f"token limit per (run|month) would be passed: {NEED - 1:,} left"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "max_tokens" not in sent and len(counted) == 1
        assert _ledger(budget) == ["spent-1000-40.json"]                     # no reservation left behind

    def test_a_request_that_just_fits_is_sent(self, monkeypatch, budget):
        sent, _ = self._client(monkeypatch, _Response())
        monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_RUN", NEED)
        monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_MONTH", NEED)
        assert footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)["relations"]

    def test_the_readers_share_the_one_budget(self, monkeypatch, budget):
        """Another reader — its own task, schema and longest answer — spends from the same ledger."""
        from pydantic import BaseModel

        class Other(BaseModel):
            held: int
        sent, _ = self._client(monkeypatch, _Response(content=[_Text('{"held": 42507}')]))
        budget[f"{footnote_model._entries()}20261213T230000-host-7-00001.spent-1000-40.json"] = b"{}"   # the table reader's request
        monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_MONTH", 1040 + 1020 + 2000 - 1)
        with pytest.raises(footnote_model.OverBudget, match="per month"):   # one token short for the other reader
            footnote_model.ask("A STATEMENT", "claude-fable-5-2", "ANOTHER TASK", schema=Other, max_tokens=2000)
        assert "max_tokens" not in sent
        monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_MONTH", 1040 + 1020 + 2000)
        out = footnote_model.ask("A STATEMENT", "claude-fable-5-2", "ANOTHER TASK", schema=Other, max_tokens=2000)
        assert out == {"held": 42507, "model": "claude-fable-5-2", "input_tokens": 1000, "output_tokens": 40}
        assert sent["max_tokens"] == 2000 and sent["system"][0]["text"] == "ANOTHER TASK"
        assert set(sent["output_config"]["format"]["schema"]["properties"]) == {"held"}
        assert footnote_model.usage()["requests"] == 2

    def test_another_process_reservation_counts_against_the_month(self, monkeypatch, budget):
        sent, _ = self._client(monkeypatch, _Response())
        monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_MONTH", 2 * NEED - 1)
        budget[f"{footnote_model._entries()}20261213T230000-otherhost-77-00001.reserved-{NEED}.json"] = b"{}"
        with pytest.raises(footnote_model.OverBudget, match="per month"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "max_tokens" not in sent and _ledger(budget) == [f"reserved-{NEED}.json"]    # only the other's

    def test_two_at_the_same_moment_cannot_both_pass(self, monkeypatch, budget):
        """The other process's entry appears between this one's first look and its own entry:
        the second look, after writing, sees it."""
        sent, _ = self._client(monkeypatch, _Response())
        monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_MONTH", 2 * NEED - 1)
        put = pf.objectstore.put

        def racing(key, data, content_type=""):
            budget[f"{footnote_model._entries()}20261213T230000-otherhost-77-00001.reserved-{NEED}.json"] = b"{}"
            return put(key, data, content_type)
        monkeypatch.setattr(pf.objectstore, "put", racing)
        with pytest.raises(footnote_model.OverBudget, match=f"per month would be passed: {NEED - 1:,} left"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "max_tokens" not in sent and _ledger(budget) == [f"reserved-{NEED}.json"]    # this one's is removed

    def test_the_month_counts_what_earlier_runs_spent(self, monkeypatch, budget):
        sent, _ = self._client(monkeypatch, _Response())
        budget[footnote_model._usage_key()] = json.dumps({"requests": 90, "input_tokens": 1_900_000, "output_tokens": 95_000}).encode()
        with pytest.raises(footnote_model.OverBudget, match="per month"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "max_tokens" not in sent

    def test_the_one_file_ledger_of_before_and_the_entries_add_up(self, monkeypatch, budget):
        self._client(monkeypatch, _Response())
        budget[footnote_model._usage_key()] = json.dumps({"requests": 4, "input_tokens": 60_000, "output_tokens": 1_500}).encode()
        footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert footnote_model.usage() == {"requests": 5, "input_tokens": 61_000, "output_tokens": 1_540, "reserved": 0}
        assert footnote_model.left()["month"] == 2_000_000 - 62_540

    def test_zero_is_no_limit(self, monkeypatch, budget):
        self._client(monkeypatch, _Response())
        monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_RUN", 0)
        monkeypatch.setattr(footnote_model.settings, "FOOTNOTE_TOKENS_PER_MONTH", 0)
        budget[footnote_model._usage_key()] = json.dumps({"requests": 1, "input_tokens": 10**9, "output_tokens": 0}).encode()
        assert footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)["relations"]
        assert footnote_model.left() == {"run": None, "month": None}

    def test_without_the_bucket_nobody_is_asked(self, monkeypatch, budget):
        sent, _ = self._client(monkeypatch, _Response())
        monkeypatch.setattr(pf.objectstore, "enabled", lambda: False)
        with pytest.raises(footnote_model.Unavailable, match="object store is off"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "counted" not in sent and "max_tokens" not in sent

    def test_a_reservation_that_cannot_be_written_sends_nothing(self, monkeypatch, budget):
        sent, _ = self._client(monkeypatch, _Response())
        monkeypatch.setattr(pf.objectstore, "put", lambda key, data, content_type="": False)
        with pytest.raises(footnote_model.Unavailable, match="could not be written: nothing was sent"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "max_tokens" not in sent

    def test_a_ledger_that_cannot_be_written_stops_the_run(self, monkeypatch, budget):
        sent, _ = self._client(monkeypatch, _Response())
        put = pf.objectstore.put
        monkeypatch.setattr(pf.objectstore, "put", lambda key, data, content_type="": ".reserved-" in key and put(key, data, content_type))
        assert footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)["relations"]     # this answer was paid for: it is used
        assert _ledger(budget) == [f"reserved-{NEED}.json"]                         # and the month counts its worst case
        sent.pop("max_tokens")
        with pytest.raises(footnote_model.Unavailable, match="ledger could not be written"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "max_tokens" not in sent

    def test_an_answer_that_never_arrived_keeps_its_reservation(self, monkeypatch, budget):
        """A lost connection does not say nothing was answered and paid for."""
        import anthropic
        import httpx2
        err = anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
        self._client(monkeypatch, err)
        with pytest.raises(footnote_model.Unavailable, match="not reached"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert _ledger(budget) == [f"reserved-{NEED}.json"]
        assert footnote_model.left()["month"] == 2_000_000 - NEED

    def test_a_ledger_nobody_can_read_is_not_an_empty_one(self, monkeypatch, budget):
        sent, _ = self._client(monkeypatch, _Response())
        budget[footnote_model._usage_key()] = b"not json"
        with pytest.raises(footnote_model.Unavailable, match="not JSON"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "max_tokens" not in sent

    @pytest.mark.parametrize("broken", ["unlisted", "strange entry"])
    def test_entries_nobody_can_count_are_not_an_empty_ledger(self, monkeypatch, budget, broken):
        sent, _ = self._client(monkeypatch, _Response())
        if broken == "unlisted":
            monkeypatch.setattr(pf.objectstore, "keys", lambda prefix: None)
        else:
            budget[f"{footnote_model._entries()}notes.txt"] = b"?"
        with pytest.raises(footnote_model.Unavailable, match="could not be listed|an entry nobody can read"):
            footnote_model.ask("THE CASE", "claude-fable-5-2", pf.PROMPT)
        assert "max_tokens" not in sent

    def test_only_this_module_talks_to_the_model(self):
        """One door, one budget: no other module of the app imports the SDK."""
        import pathlib
        import re
        app = pathlib.Path(footnote_model.__file__).parents[1]
        others = [str(p.relative_to(app)) for p in app.rglob("*.py")
                  if p.name != "footnote_model.py" and re.search(r"^\s*(?:import|from)\s+anthropic\b", p.read_text(), re.M)]
        assert others == []

    def test_the_classes_answered_before_a_limit_are_kept(self, bucket, monkeypatch):
        rows = ROWS + [{**r, "share_class": "Class A"} for r in ROWS]
        replies = iter([{"relations": [_relation()], "not_a_holder": [], "independent": False, "model": "claude-fable-5-2",
                         "input_tokens": 1000, "output_tokens": 40}])

        def ask(case, model, prompt):
            try:
                return next(replies)
            except StopIteration:
                raise footnote_model.OverBudget("the token limit per run would be passed") from None
        monkeypatch.setattr(footnote_model, "ask", ask)
        rec = _record(rows=rows)
        with pytest.raises(footnote_model.OverBudget):
            pf.ask("Warner Music Group Corp.", rec)
        assert len(json.loads(bucket[pf.key_for(URL)])["answers"]) == 1


class TestTheManualPass:
    def _graph(self, monkeypatch, records):
        monkeypatch.setattr(pf, "tables_in_graph", lambda: [{"id": f"sec:{i}", "name": n, "url": URL + str(i)}
                                                            for i, n in enumerate(records)])
        by_url = {URL + str(i): r for i, r in enumerate(records.values())}
        monkeypatch.setattr(pf, "_record_of", lambda url: by_url[url])

    def test_a_dry_run_lists_and_asks_nobody(self, monkeypatch):
        self._graph(monkeypatch, {"Warner Music Group Corp.": _record(), "Under Ltd": _record(rows=ROWS[1:2])})
        monkeypatch.setattr(pf, "ask", lambda *a, **k: pytest.fail("asked"))
        res = pf.read_tables(dry_run=True)
        assert (res["tables"], res["over_100"], res["asked"]) == (2, 1, 0)
        assert res["lines"] == ["Warner Music Group Corp. — Class B: 3 rows, 232.4 % (no answer yet)"]
        case = pf.case_text("Warner Music Group Corp.", _group(), _record())
        assert (res["to_ask"], res["worst_case"]) == (1, footnote_model.worst_case(case, pf.PROMPT))

    def test_a_dry_run_counts_only_what_this_model_has_not_answered(self, monkeypatch):
        answered = _record(answers=[{"model": "claude-fable-5-2", "prompt": pf.PROMPT_VERSION, "share_class": "Class B"}])
        self._graph(monkeypatch, {"Warner Music Group Corp.": answered})
        assert pf.read_tables(dry_run=True)["to_ask"] == 0
        assert pf.read_tables(dry_run=True, model="claude-opus-5-5")["to_ask"] == 1
        assert pf.read_tables(dry_run=True, again=True)["to_ask"] == 1

    def test_it_asks_the_tables_over_100_and_adds_up(self, monkeypatch):
        self._graph(monkeypatch, {"Warner Music Group Corp.": _record(), "Under Ltd": _record(rows=ROWS[1:2])})
        asked = []
        monkeypatch.setattr(pf, "ask", lambda name, record, model=None, again=False: asked.append((name, model, again)) or
                            {"asked": 1, "kept": 0, "relations": 2, "rejected": 1, "input_tokens": 10, "output_tokens": 5})
        res = pf.read_tables(model="claude-opus-5-5")
        assert asked == [("Warner Music Group Corp.", "claude-opus-5-5", False)]
        assert (res["asked"], res["relations"], res["rejected"], res["stopped"]) == (1, 2, 1, None)

    def test_it_stops_at_a_model_that_cannot_be_asked(self, monkeypatch):
        self._graph(monkeypatch, {"A Corp": _record(), "B Corp": _record()})
        calls = []

        def down(name, record, model=None, again=False):
            calls.append(name)
            raise footnote_model.Unavailable("ANTHROPIC_API_KEY is not set")
        monkeypatch.setattr(pf, "ask", down)
        res = pf.read_tables()
        assert calls == ["A Corp"] and res["stopped"] == "ANTHROPIC_API_KEY is not set"

    def test_one_company_and_a_limit(self, monkeypatch):
        self._graph(monkeypatch, {"A Corp": _record(), "B Corp": _record(), "C Corp": _record()})
        asked = []
        monkeypatch.setattr(pf, "ask", lambda name, record, model=None, again=False: asked.append(name) or
                            {"asked": 1, "kept": 0, "relations": 0, "rejected": 0, "input_tokens": 0, "output_tokens": 0})
        pf.read_tables(company="b corp")
        pf.read_tables(limit=2)
        assert asked == ["B Corp", "A Corp", "B Corp"]


def _answered(*relations, model="claude-fable-5-2"):
    return _record(answers=[{"model": model, "prompt": pf.PROMPT_VERSION, "share_class": "Class B",
                             "asked_at": "2026-11-29T10:00:00+00:00", "relations": list(relations)}])


AIEH, EH, LEN = "AI Entertainment Holdings LLC", "Entertainment Holdings II LLC", "Len Blavatnik"
EH_IN_AIEH = _relation()
AIEH_IN_LEN = _relation(inner=AIEH, outer=LEN, basis="inferred", quote=CONTROL)


class TestTheRelationsOnTheOwners:
    """`counted_in`: what the relations in force say about the owners the graph holds."""

    def test_a_row_is_counted_in_the_owner_of_the_row_above(self):
        out = pf.counted_in(_answered(EH_IN_AIEH, AIEH_IN_LEN), {EH: "eh", AIEH: "aieh", LEN: "len"})
        assert out["eh"] == {"counted_in": "aieh", "counted_in_extent": "full", "counted_in_basis": "stated",
                             "counted_in_quote": QUOTE, "counted_in_via": None, "counted_in_model": "claude-fable-5-2",
                             "counted_in_source_url": URL, "counted_in_read_from": "table"}
        assert (out["aieh"]["counted_in"], out["aieh"]["counted_in_basis"]) == ("len", "inferred")
        assert "len" not in out

    def test_through_a_row_the_graph_has_no_owner_for(self):
        out = pf.counted_in(_answered(EH_IN_AIEH, AIEH_IN_LEN), {EH: "eh", LEN: "len"})
        assert out == {"eh": {"counted_in": "len", "counted_in_extent": "full", "counted_in_basis": "inferred",   # the weakest link
                              "counted_in_quote": f"{QUOTE} … {CONTROL}", "counted_in_via": AIEH,
                              "counted_in_model": "claude-fable-5-2", "counted_in_source_url": URL,
                              "counted_in_read_from": "table"}}

    def test_through_the_same_owner_under_another_name(self):
        # the statement that covers both rows: the row above is the same owner, the one above that another
        out = pf.counted_in(_answered(EH_IN_AIEH, AIEH_IN_LEN), {EH: "access", AIEH: "access", LEN: "len"})
        assert out["access"]["counted_in"] == "len"

    def test_the_nearest_owner_wins(self):
        direct = _relation(outer=LEN, basis="inferred", quote=CONTROL)
        out = pf.counted_in(_answered(direct, EH_IN_AIEH, AIEH_IN_LEN), {EH: "eh", LEN: "len"})
        assert (out["eh"]["counted_in_via"], out["eh"]["counted_in_quote"]) == (None, CONTROL)

    @pytest.mark.parametrize("record, holders", [
        (_answered(_relation(extent="partial")), {EH: "eh", AIEH: "aieh"}),          # only part of it
        (_answered(_relation(extent="unclear")), {EH: "eh", AIEH: "aieh"}),
        (_answered(EH_IN_AIEH), {AIEH: "aieh"}),                                      # the inner row is no owner
        (_answered(EH_IN_AIEH), {EH: "eh"}),                                          # nor any row above it
        (_answered(EH_IN_AIEH), {EH: "one", AIEH: "one"}),                            # one owner, two rows
        (_answered(EH_IN_AIEH, model="claude-sonnet-5-5"), {EH: "eh", AIEH: "aieh"}),  # below the minimum
        (_record(), {EH: "eh", AIEH: "aieh"}),                                        # nobody was asked
        (None, {EH: "eh"}),
    ])
    def test_what_marks_nothing(self, record, holders):
        assert pf.counted_in(record, holders) == {}

    def test_rows_that_point_at_each_other_end(self):
        back = _relation(inner=AIEH, outer=EH, extent="same_block")
        assert pf.counted_in(_answered(_relation(extent="same_block"), back), {LEN: "len"}) == {}
        assert pf.counted_in(_answered(_relation(extent="same_block"), back), {EH: "eh"}) == {}      # … and the walk up ends
        out = pf.counted_in(_answered(_relation(extent="same_block"), back), {EH: "eh", AIEH: "aieh"})
        assert {k: v["counted_in"] for k, v in out.items()} == {"eh": "aieh", "aieh": "eh"}     # the sum keeps the larger
