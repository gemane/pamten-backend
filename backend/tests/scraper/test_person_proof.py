"""When a filing proves two entries to be one person (`person_proof`, findings
item 276): the passages are the documents' own, read 2026-12-23. The rule was
tried on six annual reports and proxies with 73 directors and 103 companies
their biographies name: 39 posts found, none given to the wrong one."""
import time

import httpx
import pytest

from app import merge_quality
from app.scraper import person_proof as pp

# ── What a passage says ──────────────────────────────────────────────────────

UNILEVER_2025 = ('In accordance with UKLR 6.4.9(2), Unilever PLC (the "Company") announces that Judith McKenna, non-executive director '
                 'of the Company, has been appointed as a director of Delta Air Lines, Inc., with effect from 7 th February 2025.')
UNILEVER_2022 = ("Mr Peltz currently serves as Non-Executive Chairman of The Wendy’s Company and on the Boards of Janus Henderson Group "
                 "Plc and Madison Square Garden Sports Corp.")
TRIAN = ('Nelson Peltz is Chief Executive Officer and a Founding Partner of Trian Fund Management, L.P. ("Trian"), an investment '
         'management firm. He has previously served on the Boards of several major global consumer goods companies, including The Procter '
         '&amp; Gamble Company, H.J. Heinz Company and Mondelēz International.')
OXY = ("Prior to his career at Schlumberger, Mr. Gould was an auditor. Mr. Gould served as non-Executive Chairman of BG Group, a "
       "multinational oil and gas company, from 2012 until its sale to Royal Dutch Shell in 2016. He served as interim Executive "
       "Chairman in 2014. He currently serves as a member of the Board of Directors of Saudi Aramco, a leading global energy company.")
BLK = ("Mr. Ogunlesi is also a member of the Boards of Terminal Investment Limited and OpenAI Inc.")
GSK = ("strengthened this year with the expertise of my fellow Board Director colleague, Dr Vishal Sikka, who advises the Committee on "
       "this enterprise risk. Vishal has a distinguished career in the Tech industry and served as CEO of Infosys Limited.")


def _doc(*paragraphs):
    return "<html><body>" + "".join(f"<p>{p}</p>" for p in paragraphs) + "</body></html>"


@pytest.mark.parametrize("raw, name, company, words", [
    (_doc(UNILEVER_2025), "Judith J. McKenna", "DELTA AIR LINES", "director of Delta Air Lines"),
    (_doc(TRIAN, UNILEVER_2022), "Nelson Peltz", "Wendy's", "Chairman of The Wendy's Company"),
    (_doc(TRIAN), "Nelson Peltz", "Trian Fund Management", "Founding Partner of Trian Fund Management"),
    (_doc("Fabrizio Freda was President of The Est&eacute;e Lauder Companies Inc."), "Fabrizio Freda", "Estee Lauder Companies",
     "President of The Estee Lauder"),                                                                # an accent is none
    (_doc("Ms. McKenna serves as a member of the remuneration committee of Unilever’s board of directors.", "JUDITH J. MCKENNA"),
     "Judith McKenna", "Unilever", "committee of Unilever's board"),                                  # Delta's proxy of 2026
    (_doc("Judith McKenna Non-Executive Director Current external appointments Delta Air Lines, Inc. (NED). Previous experience"),
     "Judith McKenna", "Delta Air Lines", "Delta Air Lines, Inc. (NED)"),                             # Unilever's report of 2024
    (_doc("Andrew Gould joins the Board", OXY), "Andrew Gould", "Aramco", "Board of Directors of Saudi Aramco"),
    (_doc("Adebayo Ogunlesi", BLK), "Adebayo O. Ogunlesi", "OpenAI", "member of the Boards of Terminal Investment Limited and OpenAI"),
    (_doc(GSK), "Vishal Sikka", "Infosys", "CEO of Infosys"),                                       # "Vishal", of the only one
    # the list of a 13D/A's annex: a row, the post after the company
    ("<table><tr><td>Amin H. Nasser</td><td>Saudi Arabian Oil Company – President and Chief Executive Officer</td></tr></table>",
     "Amin Nasser", "Saudi Arabian Oil", "President"),
    (_doc("JUDITH J. MCKENNA, a director of UNILEVER PLC"), "Judith McKenna", "Unilever", "director of UNILEVER"),
])
def test_a_passage_that_gives_the_person_the_post(raw, name, company, words):
    quote = pp.proof_in(raw, [name], [company])
    assert quote and words in quote and len(quote) <= pp._QUOTE + 200


@pytest.mark.parametrize("raw, name, company", [
    # Unilever's annual report of 2024: the post is McKenna's, "her" stands for her
    (_doc("The Board approved the appointment of Benoît Potier with effect from 1 January 2025. The Board considered Judith McKenna’s "
          "extensive experience of the retail sector, having spent 27 years of her career at Walmart, serving in senior capacities as "
          "an executive."), "Benoît Potier", "Walmart"),
    # the exhibit to Wendy's 13D/A of 2026-10-28: his signature here, a list of investments there
    (_doc("/s/ Nelson Peltz Nelson Peltz Chief Executive Officer &amp; Founding Partner Trian Fund Management, L.P.",
          "Background on Trian: board members of its investments, among them Unilever, General Electric and Janus Henderson"),
     "Nelson Peltz", "Unilever"),
    (_doc("John Smith, Chairman of Alpha, and Mary Jones, Chief Executive Officer of Beta Corp, signed the agreement."),
     "John Smith", "Beta"),
    (_doc("“We are proud,” said John Smith of Alpha. “So are we,” said Ms. Jones, president of Beta Corp."), "John Smith", "Beta"),
    (_doc("Mr. John Smith joined Alpha in 2020. The Company sold its stake to Beta Corp, whose chairman agreed."), "John Smith", "Beta"),
    (_doc("John Smith is our Treasurer. He reports to Jane Roe, Chief Executive Officer of Beta Corp."), "John Smith", "Beta"),
    (_doc("John Smith is our Treasurer. Jane Roe joined in 2021. She was a director of Beta Corp."), "John Smith", "Beta"),
    (_doc("John Smith is our Treasurer. Mr. Roe joined in 2021. He was a director of Beta Corp."), "John Smith", "Beta"),
    (_doc("John Smith holds 100 shares of Beta Corp. The Board met twice."), "John Smith", "Beta"),       # the post of the next sentence
    (_doc("Beta Corp thanked its chairman. John Smith was present."), "John Smith", "Beta"),              # the company before the name
    (_doc("John Smith is our Treasurer. A former director of Beta Corp joined in 2021."), "John Smith", "Beta"),   # no "he": somebody's
    (_doc("Mr. Smith is a director of Beta Corp."), "John Smith", "Beta"),                                # which Smith?
    (_doc("Matthew Peltz is a partner. Nelson Peltz is his father.", "Mr. Peltz is a director of Unilever PLC."),
     "Nelson Peltz", "Unilever"),                                                                       # two of the surname
    # a post, and another company's
    (_doc("John Smith, Chairman of Alpha, announced the merger with Beta Corp."), "John Smith", "Beta"),
    (_doc("John Smith was a director of Gamma, which Beta Corp acquired in 2015."), "John Smith", "Beta"),
    (_doc("John Smith was a director of Gamma until its sale to Beta Corp in 2015."), "John Smith", "Beta"),
    (_doc("John Smith said that Alpha is a strategic partner of Beta Corp."), "John Smith", "Beta"),
    (_doc("John Smith, our Treasurer, met Beta Corp's chairman."), "John Smith", "Beta"),
    (_doc("John Smith is our Treasurer and holds shares of Beta Corp."), "John Smith", "Beta"),
    # words that are no company, and other companies
    (_doc("John Smith's Target bonus as an officer is 100%; the target is set by the board."), "John Smith", "Target"),
    (_doc("John Smith is a director of Delta Dental."), "John Smith", "Delta"),
    (_doc("John Smith is head of Target, a scheme with a target of its own."), "John Smith", "Target"),     # the text's own word
    (_doc("John Smith was a director on target for the year."), "John Smith", "Target"),
    (_doc("John Smith is a trustee of master trust arrangements."), "John Smith", "Master Trust"),
])
def test_a_passage_that_does_not(raw, name, company):
    assert pp.proof_in(raw, [name], [company]) is None


def test_a_long_word_is_read_once():
    """Until 2026-12-30 each letter more doubled the time: 24 took three seconds."""
    began = time.perf_counter()
    assert pp._CAPITALS.search("A" + "b" * 24 + " and") is None
    assert time.perf_counter() - began < 1
    assert [m.group(0) for m in pp._CAPITALS.finditer("Judith McKenna, Ronald O’Hanley, Jean-Luc Smith-Jones and Wendy’s Example")] \
        == ["Judith McKenna", "Ronald O’Hanley", "Jean-Luc Smith-Jones", "Wendy’s Example"]


def test_an_ordinary_word_counts_with_its_legal_form():
    raw = _doc("John Smith is a director of Target Corporation. The target is set by the board.")
    assert "Target Corporation" in pp.proof_in(raw, ["John Smith"], ["Target"])


def test_a_long_biography_is_quoted_from_both_ends():
    raw = _doc("Lynn L. Elsenhans is a director. " + "She held many posts over the years in many places. " * 14
               + "She is currently an independent director of Saudi Arabian Oil Co. in Dhahran.")
    quote = pp.proof_in(raw, ["Lynn Laverty Elsenhans", "Lynn Elsenhans"], ["Saudi Arabian Oil"])
    assert quote.startswith("Lynn L. Elsenhans is a director") and " … " in quote and "director of Saudi Arabian Oil Co." in quote


def test_either_spelling_of_the_two_entries_will_do():
    raw = _doc("Amin H. Nasser is President of Saudi Arabian Oil Company.")
    assert pp.proof_in(raw, ["Amin H. Al-Nasser", "Amin H. Nasser"], ["Saudi Arabian Oil"])
    assert pp.proof_in(raw, ["Amin H. Al-Nasser"], ["Saudi Arabian Oil"]) is None


# ── Whom and what to ask about ───────────────────────────────────────────────

@pytest.mark.parametrize("name, others, called", [
    ("OCCIDENTAL PETROLEUM CORP /DE/", [], ["OCCIDENTAL PETROLEUM"]),
    ("Saudi Arabian Oil Company", ["Aramco", "Saudi Arabian Oil Co"], ["Saudi Arabian Oil", "Aramco"]),
    ("Estée Lauder Companies Inc.", [], ["Estee Lauder Companies"]),
    ("UNILEVER PLC", ["Unilever Group", "Lever Brothers", "Ben & Jerry's", "Dove"], ["UNILEVER", "Lever Brothers", "Ben & Jerry's"]),
    ("BP p.l.c.", ["ビーピー"], ["BP p.l.c"]),                         # its form is not one of ours: the whole name
    ("3M Co", [], ["3M Co"]), ("LG", [], []), ("", [], []),
])
def test_what_a_filing_may_call_a_company(name, others, called):
    assert pp.company_names(name, others) == called


def _member(pid, name="Nelson Peltz", **extra):
    return {"id": pid, "full_name": name, "wikidata_id": None, "birth_date": None, **extra}


def _group(*members, confidence="low", reason="same name/alias (order/spelling/title)"):
    return {"confidence": confidence, "reason": reason, "members": list(members)}


@pytest.mark.parametrize("group, asked", [
    (_group(_member("a"), _member("b")), 1),
    (_group(_member("a"), _member("b"), _member("c")), 3),
    (_group(_member("a"), _member("b"), confidence="medium"), 1),
    (_group(_member("a"), _member("b"), confidence="high"), 0),                                        # the check joins it
    (_group(_member("a"), _member("b"), reason="same surname + shared company (name variant)"), 0),     # one company already
    # what the check is certain about stays two
    (_group(_member("a"), _member("b"), reason="same name/alias (order/spelling/title), but DIFFERENT SEC CIKs — distinct filers"), 0),
    (_group(_member("a"), _member("b"), reason="same name/alias (order/spelling/title), but DIFFERENT Wikidata items — distinct people"), 0),
    # … and what it only suspects is asked: Vishal Sikka, a month apart
    (_group(_member("a", birth_date="1967-05"), _member("b", birth_date="1967-06-01"),
            reason="same name/alias (order/spelling/title), but DIFFERENT birth dates — likely distinct people"), 1),
    (_group(_member("a", birth_date="1967-05"), _member("b", birth_date="1941-06-01"),
            reason="same name/alias (order/spelling/title), but DIFFERENT birth dates — likely distinct people"), 0),
])
def test_which_pairs_a_filing_may_settle(group, asked):
    assert len(pp.pairs_to_ask([group])) == asked


def test_the_checks_own_words_are_what_this_reads():
    """The reasons are the scan's (`person_dedup`); a reworded one would let a certain pair through."""
    from pathlib import Path
    scan = Path(pp.__file__).parents[1].joinpath("person_dedup.py").read_text(encoding="utf-8")
    near = Path(pp.__file__).parents[1] / "same_person.py"
    said = scan + (near.read_text(encoding="utf-8") if near.exists() else "")
    assert '"same name/alias (order/spelling/title)"' in scan
    for reason in ("but DIFFERENT SEC CIKs — distinct filers", "but DIFFERENT Wikidata items — distinct people",
                   "but DIFFERENT generational marks (Sr./Jr., II/III) — distinct people"):
        assert reason in said and reason.endswith(pp._CERTAIN)
    assert not "but DIFFERENT birth dates — likely distinct people".endswith(pp._CERTAIN)


# ── The search ───────────────────────────────────────────────────────────────

def _hit(form, day, file="d.htm", acc="0001654954-22-007672"):
    return {"_id": f"{acc}:{file}", "_source": {"form": form, "file_date": day}}


@pytest.fixture
def edgar(monkeypatch):
    asked = {"searches": [], "documents": [], "hits": [], "text": _doc("nothing here")}
    monkeypatch.setattr(pp.sec_client, "search", lambda p: asked["searches"].append(p) or {"hits": {"hits": asked["hits"]}})
    monkeypatch.setattr(pp.sec_client, "_get_text", lambda url: asked["documents"].append(url) or asked["text"])
    return asked


UNILEVER = {"id": "ulvr", "cik": "217410", "names": ["UNILEVER"]}
WENDYS = {"id": "wen", "cik": "0000030697", "names": ["Wendy's"]}


def test_the_filing_found_comes_back_with_its_link(edgar):
    edgar["hits"], edgar["text"] = [_hit("6-K", "2022-05-31", "a3638n.htm")], _doc(TRIAN, UNILEVER_2022)
    proof = pp._find(["Nelson Peltz"], UNILEVER, WENDYS, pp._Asked())
    assert edgar["searches"] == [{"q": '"Peltz" "Wendy\'s"', "ciks": "0000217410"}]
    assert (proof["form"], proof["filed"]) == ("6-K", "2022-05-31") and "Chairman of The Wendy's Company" in proof["quote"]
    assert proof["url"] == "https://www.sec.gov/Archives/edgar/data/217410/000165495422007672/a3638n.htm"


def test_the_short_and_new_documents_are_opened_first(edgar):
    edgar["hits"] = [_hit("20-F", "2026-03-12", "20f.htm"), _hit("DEF 14A", "2023-01-01", "old.htm"), _hit("10-Q", "2026-01-01", "q.htm"),
                     _hit("DEF 14A", "2024-01-01", "new.htm"), _hit("8-K", "2015-01-01", "8k.htm"), _hit("6-K", "2020-01-01", "x.pdf")]
    assert pp._find(["Nelson Peltz"], UNILEVER, WENDYS, pp._Asked()) is None
    assert [u.rsplit("/", 1)[1] for u in edgar["documents"]] == ["8k.htm", "new.htm", "old.htm", "20f.htm", "q.htm"]


def test_a_search_a_pair_and_a_document_have_their_limits(edgar):
    edgar["hits"] = [_hit("8-K", "2015-01-01", f"{i}.htm") for i in range(40)]
    asked = pp._Asked()
    pp._find(["Nelson Peltz"], UNILEVER, WENDYS, asked)
    assert len(edgar["documents"]) == pp.DOCUMENTS_PER_SEARCH
    pp._find(["Nelson Peltz"], UNILEVER, WENDYS, asked)                    # the same hits: those opened are not opened again
    assert len(edgar["documents"]) == len(set(edgar["documents"])) == 2 * pp.DOCUMENTS_PER_SEARCH
    for _ in range(30):
        pp._find(["Nelson Peltz"], UNILEVER, WENDYS, asked)
    assert asked.documents == len(edgar["documents"]) == pp.MAX_DOCUMENTS and asked.searches == len(edgar["searches"]) == pp.MAX_SEARCHES


def test_a_company_is_not_looked_for_in_its_own_filings(edgar):
    blackrock = {"id": "blk", "cik": "2012383", "names": ["BlackRock Investment Management"]}
    assert pp._find(["Rachel Lord"], blackrock, {"id": "x", "cik": None, "names": ["BlackRock"]}, pp._Asked()) is None
    assert edgar["searches"] == []


def test_a_search_lost_to_the_network_is_not_an_answer(edgar, monkeypatch):
    def lost(_params):
        raise httpx.ReadTimeout("stalled")
    monkeypatch.setattr(pp.sec_client, "search", lost)
    with pytest.raises(httpx.HTTPError):
        pp._find(["Nelson Peltz"], UNILEVER, WENDYS, pp._Asked())


def test_the_reason_has_its_grade():
    assert merge_quality.of(pp.REASON) == {"basis": "filing", "tier": merge_quality.STRONG}
