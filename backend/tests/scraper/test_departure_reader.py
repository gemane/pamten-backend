"""The language model that reads who leaves in an 8-K beside our own reader (app/scraper/departure_reader.py): what is sent, what an
answer may do, what it may not.

The texts are pieces of real filings, the answers are written by hand (departure_reader_cases.py). No model is asked."""
import pytest

from app import objectstore
from app.scraper import departure_reader as dr, sec_client, sec_insiders
from app.scraper.officer_title import EVERY_OFFICE, OTHER_OFFICE
from app.scraper.who_leaves import _firm_words, leavers
from tests.scraper.departure_reader_cases import CASES, EVE, GOMEZ, MODEL, TOAST, URL, answered, leaves

GOMEZ_OURS = {"Elena Gomez": {"CFO": ("2027-01-01", False)}}


def _said(departures):
    out = {}
    for d in departures:
        out.setdefault(d["name"], {})[d["role"]] = (d["until"], bool(d.get("read_by_model")))
    return out


def _read(text, reported, names, leaving=(), others=(), issuer="Toast, Inc.", ours=None):
    ours = leavers(text, names, reported, issuer) if ours is None else ours
    return _said(dr.second_reading(ours, answered(text, reported, leaving, others), names, issuer))


class TestWhatIsSent:
    def test_the_company_the_day_and_the_item(self):
        record = answered("Ms. Roe resigned.", "2024-05-06", company="Example Corp")
        assert dr.as_text(record) == "COMPANY: Example Corp\nTHE DAY THE REPORT IS ABOUT: May 6, 2024\n\nITEM 5.02\nMs. Roe resigned."

    def test_the_question_explains_every_field_of_the_answer(self):
        for field in dr.Leaving.model_fields:
            assert f"\n- {field}: " in dr.PROMPT
        for field in dr.DepartureAnswer.model_fields:
            assert f'\n"{field}": ' in dr.PROMPT

    @pytest.mark.parametrize("names, one_of_them", [(["Elena Gomez"], True), (["Aman Narang"], False), (["Maria Gomez"], False), ([], False)])
    def test_a_text_that_names_nobody_we_list_is_not_asked_about(self, names, one_of_them):
        assert dr.names_one_of(TOAST, names, "Toast, Inc.") is one_of_them

    @pytest.mark.parametrize("text", [
        "notified the Company of his resignation from the Board, effective immediately, due to health reasons.",       # Builders FirstSource
        "will step down for health-related reasons", "began a medical leave of absence", "Ms. Roe is in poor health.",
        "retires to focus on her health", "following a brief illness", "has been diagnosed with a disease", "while he recovers from surgery"])
    def test_a_text_that_tells_of_somebodys_health_is_held_back(self, text):
        assert dr.tells_of_health(text) and dr.tells_of_health(text.replace(" ", "\n"))

    @pytest.mark.parametrize("text", [
        "for continuation of his health insurance benefits for eighteen months", "their health, dental and vision coverage", "monthly health premiums",
        "terminated by reason of his death or disability", "the Chief Medical Officer of Example Health System", "her health care plan",
        "Mr. Hill will resign", "the continued medical coverage"])
    def test_what_a_contract_says_about_insurance_is_no_such_text(self, text):
        assert not dr.tells_of_health(text)

    def test_the_answers_shape_is_the_one_the_code_expects(self):
        answer = {"leaving": GOMEZ, "others": ["Michael Senno"]}
        assert dr.DepartureAnswer.model_validate(answer).model_dump() == answer


@pytest.mark.parametrize("issuer, reported, names, text, leaving, others, then", CASES.values(), ids=CASES)
def test_real_announcements(issuer, reported, names, text, leaving, others, then):
    record = answered(text, reported, leaving, others)
    assert dr.checked(record, issuer)[1] == []
    assert _said(dr.second_reading(leavers(text, names, reported, issuer), record, names, issuer)) == then


class TestWhatIsNotBelieved:
    def _rejected(self, text=TOAST, reported="2026-10-28", **over):
        good, refused = dr.checked(answered(text, reported, [{**GOMEZ[0], **over}]), "Toast, Inc.")
        assert len(good) + len(refused) == 1
        return refused[0]["rejected"] if refused else None

    @pytest.mark.parametrize("over", [
        {"name": "Elena Marie Gomez"}, {"posts": ["Chief Executive Officer"]}, {"posts": [""]}, {"keeps": ["a director"]},
        {"day": "December 30, 2026"}, {"day": "2026-12-31"}, {"quote": "Elena Gomez resigned."}, {"quote": ""}])
    def test_words_that_do_not_stand_in_the_text(self, over):
        assert self._rejected() is None
        assert self._rejected(**over) == "words that are not in the text"

    @pytest.mark.parametrize("quote", [
        "ELENA GOMEZ NOTIFIED THE COMPANY", "Elena  Gomez\nnotified the Company", 'effective December 31, 2026 (the "Effective Date"). Ms. Gomez\'s'])
    def test_spaces_capitals_and_the_kind_of_quotation_mark_are_no_words(self, quote):
        assert self._rejected(quote=quote) is None

    def test_a_filing_with_spaces_inside_its_words_can_be_copied(self):
        entry = leaves("Johann Bordais", "On July 31, 2023, the Board of Directors (the “Board”) of Eve Holding, Inc. (the “Company”) appointed Johann Bordais",
                       "July 31, 2023", ["Chief Executive Officer"])
        assert dr.checked(answered(EVE, "2023-07-31", [entry]), None)[0][0]["until"] == "2023-07-31"

    def test_a_passage_about_somebody_else(self):
        assert self._rejected(quote="the Board of Directors (the “Board”) of the Company appointed Michael Senno") == "a passage that does not name the person"

    def test_nothing_given_up(self):
        assert self._rejected(posts=[]) == "nothing given up"
        assert self._rejected(posts=[], everything=True) is None

    def test_a_day_and_none(self):
        assert self._rejected(open=True) == "a day, and none"
        assert self._rejected(open=True, day=None) is None

    def test_gone_and_still_in_an_office(self):
        text = TOAST + " Ms. Gomez will remain a member of the Board and Treasurer."
        assert self._rejected(text, everything=True, keeps=["Treasurer"]) == "gone from the company, and still in an office there"
        assert self._rejected(text, everything=True, keeps=["a member of the Board"]) is None
        assert self._rejected(text, keeps=["Treasurer"]) is None

    def test_a_day_the_text_names_is_not_taken_when_it_is_none(self):
        assert self._rejected(day="Effective Date") == "no day, or one too far from the report"


@pytest.mark.parametrize("copied, day", [
    ("December 31, 2026", "2026-12-31"), ("the close of business on December 31 , 2026", "2026-12-31"), ("DECEMBER 1, 2026", "2026-12-01"),
    ("October 1, 2025", "2025-10-01"), ("October 28, 2029", "2029-10-28"),
    # no day, two, none there is, one too far off
    ("December 2026", None), ("the end of the year", None), ("between May 1, 2027 and June 1, 2027", None), ("February 30, 2027", None),
    ("June 1, 2025", None), ("December 31, 2029", None),
    # without a year: the one next to the report, when it is near
    ("November 4", "2026-11-04"), ("September 30", "2026-09-30"), ("August 4", None), ("June 30", None),
    ("January 1", None)])
def test_the_day_that_was_copied(copied, day):
    assert dr._day_of(copied, "2026-10-28") == day


def test_a_day_without_its_year_may_lie_in_the_next():
    assert [dr._day_of("January 5", "2026-12-20"), dr._day_of("December 28", "2027-01-04")] == ["2027-01-05", "2026-12-28"]


def test_the_year_beside_a_month_is_no_day():
    assert dr._day_of("December 2026", "2026-12-15") is None                 # not December 20


@pytest.mark.parametrize("posts, keeps, ends", [
    (["President and Chief Executive Officer"], [], ["CEO", "President"]),
    (["member of the Board"], [], ["Director"]), (["a Class II director"], [], ["Director"]), (["the Board"], [], ["Director"]),
    (["Executive Vice President, Global Sales"], [], [OTHER_OFFICE]), (["Senior Vice President"], [], [OTHER_OFFICE]),
    # what they keep is not ended, though it stands among the posts
    (["Chairman of the Board and Chief Executive Officer"], ["Chairman of the Board"], ["CEO"]),
    # no seat: a committee's chair, a task among the directors
    (["Chair of the Audit Committee"], [], []), (["Lead Independent Director"], [], []), (["director"], ["presiding director"], ["Director"]),
    # said of two
    (["Co-Chief Executive Officers"], [], ["CEO"]), (["directors"], [], ["Director"]),
    # whose chair it is: LifeStance's executive chairman goes on as its chairman, T. Rowe Price's "will retire from the Board"
    (["Executive Chairman of the Board of Directors"], ["non-executive Chairman of the Board"], []),
    (["Chair of the Board of Directors"], ["Lead Independent Director"], ["Chairman"]),
    (["Vice Chairman of the Board of Directors"], ["Chairman"], ["Vice Chairman"]),
    (["non-executive Chair of the Board of Directors"], [], ["Chairman", "Director"]),
    (["Chairman of the Board", "director"], ["Vice Chairman"], ["Chairman", "Director"]),
    # two jobs the graph has no name for: with nothing kept one word for both, else each in its own words
    (["Controller", "principal accounting officer"], [], [OTHER_OFFICE]),
    (["Controller", "principal accounting officer"], ["Vice President, Finance"], ["Controller", "principal accounting officer"])])
def test_the_seats_that_end(posts, keeps, ends):
    entry = leaves("Jane Roe", "", posts=posts, keeps=keeps)
    assert sorted(dr._ends(entry, _firm_words("Example Corp"))) == sorted(ends)


@pytest.mark.parametrize("keeps, ends", [([], None), (["a member of the Board"], EVERY_OFFICE), (["non-executive Chairman"], EVERY_OFFICE),
                                         (["Chair of the Audit Committee"], None)])
def test_who_leaves_the_company_leaves_every_seat(keeps, ends):
    assert dr._ends(leaves("Jane Roe", "", everything=True, keeps=keeps), set()) == [ends]


class TestTwoReadings:
    NAMES, DAY = ["Aman Narang", "Elena Gomez"], "2026-10-28"

    def test_without_an_answer_our_own_counts(self):
        ours = leavers(TOAST, self.NAMES, self.DAY, "Toast, Inc.")
        assert _said(ours) == GOMEZ_OURS and dr.second_reading(ours, None, self.NAMES, "Toast, Inc.") is ours

    def test_an_empty_answer_changes_nothing(self):
        assert _read(TOAST, self.DAY, self.NAMES) == GOMEZ_OURS

    def test_who_stays_is_not_ended_by_our_rules(self):
        assert _read(TOAST, self.DAY, self.NAMES, others=["Elena Gomez"]) == {}

    def test_who_is_among_both_leaves(self):
        assert _read(TOAST, self.DAY, self.NAMES, GOMEZ[1:], ["Elena Gomez"]) == {"Elena Gomez": {None: ("2027-07-02", True)}}

    def test_an_entry_that_fails_a_check_leaves_our_reading_of_that_person_alone(self):
        wrong = {**GOMEZ[1], "day": "July 3, 2027"}
        assert _read(TOAST, self.DAY, self.NAMES, [GOMEZ[0], wrong]) == GOMEZ_OURS
        assert _read(TOAST, self.DAY, self.NAMES, [wrong], ["Elena Gomez"]) == GOMEZ_OURS
        # … and of nobody else
        about_senno = leaves("Michael Senno", "no such words", posts=["Chief Financial Officer"])
        assert _read(TOAST, self.DAY, self.NAMES, [about_senno, *GOMEZ[1:]]) == {"Elena Gomez": {None: ("2027-07-02", True)}}

    def test_somebody_the_graph_does_not_list_is_nobody(self):
        text = "On October 28, 2026, Jane Roe resigned from the Board of the Company."
        entry = leaves("Jane Roe", text, posts=["the Board"])
        assert _read(text, self.DAY, self.NAMES, [entry]) == {}
        assert _read(text, self.DAY, [*self.NAMES, "Jane Roe"], [entry], ours=[]) == {"Jane Roe": {"Director": ("2026-10-28", True)}}

    def test_two_entries_of_one_person_in_the_graph_both_leave(self):
        names = ["Elena Gomez", "Elena M Gomez"]
        assert _read(TOAST, self.DAY, names, GOMEZ[1:]) == {n: {None: ("2027-07-02", True)} for n in names}

    @pytest.mark.parametrize("listed", ["Dipchand Roe", "Dipchand B. Roe", "Deep Roe"])
    def test_a_nickname_in_the_middle_of_a_name(self, listed):
        text = "On October 28, 2026, Dipchand “Deep” Roe resigned as Treasurer."
        entry = leaves("Dipchand “Deep” Roe", text, posts=["Treasurer"])
        assert _read(text, self.DAY, [listed], [entry], ours=[]) == {listed: {OTHER_OFFICE: ("2026-10-28", True)}}

    def test_of_two_days_for_one_post_the_first_counts(self):
        """As where the writer closes the seats: what a filing ended is not moved by the same filing."""
        both = [leaves("Elena Gomez", GOMEZ[i]["quote"], GOMEZ[i]["day"], ["Chief Financial Officer"]) for i in (1, 0)]
        assert _read(TOAST, self.DAY, self.NAMES, both) == {"Elena Gomez": {"CFO": ("2026-12-31", True)}}

    def test_the_earliest_comes_first_and_the_passage_goes_with_it(self):
        after = dr.second_reading([], answered(TOAST, self.DAY, GOMEZ[::-1]), self.NAMES, "Toast, Inc.")
        assert [d["until"] for d in after] == ["2026-12-31", "2026-12-31", "2027-07-02"]
        assert after[-1] == {"name": "Elena Gomez", "until": "2027-07-02", "role": None, "keeps": (), "sentence": GOMEZ[1]["quote"], "read_by_model": MODEL}

    def test_the_posts_that_are_kept_go_with_the_one_given_up(self):
        text = "On October 28, 2026, Jane Roe, Chief Accounting Officer and Controller, assumed the role of Vice President, Tax."
        entry = leaves("Jane Roe", text, posts=["Chief Accounting Officer and Controller"], keeps=["Vice President, Tax"])
        [after] = dr.second_reading([], answered(text, self.DAY, [entry]), ["Jane Roe"], "Toast, Inc.")
        assert (after["role"], after["keeps"]) == ("Chief Accounting Officer and Controller", ("Vice President, Tax",))

    @pytest.mark.parametrize("broken", [{"text": None}, {"reported": "soon"}, {"answer": {"model": MODEL, "leaving": [{}], "others": []}},
                                        {"answer": {"model": MODEL, "leaving": []}}])
    def test_an_answer_nobody_can_use_leaves_our_own_reading(self, broken):
        ours = leavers(TOAST, self.NAMES, self.DAY, "Toast, Inc.")
        assert dr.second_reading(ours, {**answered(TOAST, self.DAY, GOMEZ), **broken}, self.NAMES, "Toast, Inc.") is ours


class TestTheScrape:
    """`sec_insiders.fetch_departures` reads the answers the bucket holds, and asks nobody."""
    SUBMISSIONS = {"name": "Toast, Inc.", "filings": {"recent": {
        "form": ["8-K", "4", "8-K", "8-K"], "items": ["5.02,9.01", "", "5.02", "2.02"],
        "accessionNumber": ["0001650164-26-000123", "0001650164-26-000100", "0001650164-26-000050", "0001650164-26-000049"],
        "primaryDocument": ["tost-20261028.htm", "f4.xml", "tost-20260301.htm", "r.htm"],
        "filingDate": ["2026-10-30", "2026-09-02", "2026-03-04", "2026-02-10"], "reportDate": ["2026-10-28", "2026-09-01", "2026-03-01", "2026-02-10"]}}}

    @pytest.fixture
    def filed(self, monkeypatch, bucket):
        monkeypatch.setattr(sec_client, "_submissions", lambda cik: self.SUBMISSIONS)
        monkeypatch.setattr(sec_client, "_get_text", lambda url, params=None: f"<p>Item 5.02 {TOAST if url == URL else 'Nothing of note.'}</p><p>SIGNATURES</p>")
        return bucket

    def _departures(self):
        found = sec_insiders.fetch_departures("0001650164", ["Aman Narang", "Elena Gomez"])
        assert {d["source_url"] for d in found} == {"https://www.sec.gov/Archives/edgar/data/1650164/000165016426000123/0001650164-26-000123-index.htm"}
        return _said(found)

    def test_an_answer_in_the_bucket_is_read(self, filed):
        assert self._departures() == GOMEZ_OURS
        assert dr.SHELF.save(answered(TOAST, "2026-10-28", GOMEZ, ["Michael Senno"]))
        assert list(filed) == ["footnotes/departures/0001650164/000165016426000123.json"]
        assert self._departures() == CASES["a post now, the company later"][-1]

    def test_the_index_says_which_filings_and_when(self, filed):
        first, second = sec_insiders.item_502_filings("0001650164", self.SUBMISSIONS)
        assert first == {"link": "https://www.sec.gov/Archives/edgar/data/1650164/000165016426000123/0001650164-26-000123-index.htm", "url": URL,
                         "form": "8-K", "filed": "2026-10-30", "reported": "2026-10-28"}
        assert second["url"].endswith("/000165016426000050/tost-20260301.htm")
        no_day = {**self.SUBMISSIONS, "filings": {"recent": {**self.SUBMISSIONS["filings"]["recent"], "reportDate": []}}}
        assert [f["reported"] for f in sec_insiders.item_502_filings("0001650164", no_day)] == ["2026-10-30", "2026-03-04"]

    def test_one_listing_says_where_an_answer_lies(self, filed, monkeypatch):
        dr.SHELF.save(answered(TOAST, "2026-10-28", GOMEZ))
        asked, listed = [], []
        monkeypatch.setattr(objectstore, "get", lambda key: asked.append(key) or filed.get(key))
        monkeypatch.setattr(objectstore, "keys", lambda prefix: listed.append(prefix) or list(filed))
        self._departures()
        assert (listed, asked) == (["footnotes/departures/0001650164/"], ["footnotes/departures/0001650164/000165016426000123.json"])

    @pytest.mark.parametrize("answer", [{"model": "claude-opus-5-5"}, {"prompt": dr.PROMPT_VERSION + 1}])
    def test_an_answer_that_does_not_count(self, filed, answer):
        record = answered(TOAST, "2026-10-28", GOMEZ)
        dr.SHELF.save({**record, "answers": [{**record["answer"], **answer}]})
        assert self._departures() == GOMEZ_OURS

    def test_a_bucket_that_does_not_answer_leaves_our_own_reading(self, filed, monkeypatch):
        dr.SHELF.save(answered(TOAST, "2026-10-28", GOMEZ))
        monkeypatch.setattr(objectstore, "keys", lambda prefix: None)
        assert self._departures() == GOMEZ_OURS
