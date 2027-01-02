"""What a 13D/G's explanation says its count is made of (findings item 253):
the record in the bucket, the check of a model's answer, the manual pass."""
import json

import pytest

from app.scraper import footnote_model
from app.scraper import statement_explanations as se

ACC = "0000703361-26-000012"
# modelled on Renesas Electronics America's 13G/A on Wolfspeed (2026-05-11)
HELD = "Item 9 is based on (i) 16,852,372 shares of Common Stock held by REA"
NOTES = "(ii) 1,893,483 shares of Common Stock currently issuable upon conversion of the Notes held by REA"
TOTAL = "The percentage is based on 45,088,610 shares of Common Stock outstanding as of May 1, 2026, as reported by the Issuer."
TEXT = f"{HELD} and {NOTES}. {TOTAL}"
CASE = {"accession": ACC, "issuer": "Wolfspeed, Inc.", "issuer_cik": "0000895419",
        "holder": "Renesas Electronics America Inc.", "share_class": "Common Stock",
        "aggregate": 18_745_855, "percent": 39.9, "text": TEXT}


def _answer(**over):
    return {"counts_unissued": "yes", "held": 16_852_372, "unissued": 1_893_483, "capped": False, "other_class": False,
            "stated_total": 45_088_610, "quote_held": HELD, "quote_unissued": NOTES, "quote_total": TOTAL,
            "quote_reason": None, **over}


def _record(answers=(), **over):
    return {"v": se.RECORD_VERSION, **CASE, "answers": [
        {"model": "claude-fable-5-2", "prompt_version": se.PROMPT_VERSION, "answer": a} for a in answers], **over}


@pytest.fixture
def bucket(monkeypatch):
    store: dict[str, bytes] = {}
    monkeypatch.setattr(se.objectstore, "enabled", lambda: True)
    monkeypatch.setattr(se.objectstore, "get", lambda key: store.get(key))
    monkeypatch.setattr(se.objectstore, "put", lambda key, data, content_type="": store.__setitem__(key, data) or True)
    monkeypatch.setattr(se, "_kept", {})
    return store


class TestTheCase:
    PERSON = {"name": CASE["holder"], "aggregate": 18_745_855, "percent": 39.9}
    XML = {"issuer_name": "Wolfspeed, Inc.", "issuer_cik": "0000895419", "class_title": "Common Stock"}

    def test_a_statement_that_speaks_of_unissued_shares_is_a_case(self):
        assert se.case_of({**self.XML, "comment_text": "", "explained_text": TEXT}, self.PERSON, ACC) == CASE

    def test_the_comment_alone_is_read_where_there_is_no_explanation(self):
        assert se.case_of({**self.XML, "comment_text": TEXT}, self.PERSON, ACC)["text"] == TEXT

    @pytest.mark.parametrize("xml, person, accession", [
        ({"explained_text": "Rows 5 through 9 are incorporated by reference."}, PERSON, ACC),      # the guard lets it through
        ({"explained_text": TEXT}, {**PERSON, "percent": None}, ACC),                               # nothing to hold an answer against
        ({"explained_text": TEXT}, {**PERSON, "aggregate": 0}, ACC),
        ({"explained_text": TEXT}, PERSON, None),
    ])
    def test_no_case(self, xml, person, accession):
        assert se.case_of(xml, person, accession) is None

    def test_a_sentence_repeated_for_each_reporting_person_is_sent_once(self):
        assert se.explanation_of(f"{TOTAL}  {HELD}.\n{TOTAL} {HELD}.") == f"{TOTAL} {HELD}."

    def test_the_key_is_the_accession(self):
        assert se.key_for("000070336126000012") == se.key_for(ACC) == f"footnotes/explanations/{ACC}.json"
        assert se.key_for("primary_doc.xml") is None


class TestTheRecord:
    def test_a_case_is_kept_once_with_its_text(self, bucket):
        record = se.keep(dict(CASE))
        assert json.loads(bucket[se.key_for(ACC)])["text"] == TEXT and record["answers"] == []
        bucket.clear()
        assert se.keep(dict(CASE)) == record and not bucket        # read once per process

    def test_a_record_in_the_bucket_comes_back_with_its_answers(self, bucket):
        bucket[se.key_for(ACC)] = json.dumps(_record([_answer()])).encode()
        before = dict(bucket)
        assert se.keep(dict(CASE))["answers"][0]["answer"]["held"] == 16_852_372
        assert bucket == before                                       # nothing written again

    def test_other_numbers_rewrite_the_record_and_keep_the_answers(self, bucket):
        bucket[se.key_for(ACC)] = json.dumps(_record([_answer()], percent=38.0)).encode()
        record = se.keep(dict(CASE))
        assert record["percent"] == 39.9 and len(record["answers"]) == 1
        assert json.loads(bucket[se.key_for(ACC)])["percent"] == 39.9

    def test_without_the_bucket_nothing_is_kept(self, bucket, monkeypatch):
        monkeypatch.setattr(se.objectstore, "enabled", lambda: False)
        assert se.keep(dict(CASE)) is None and se.keep(None) is None

    def test_a_record_that_could_not_be_written_is_none(self, bucket, monkeypatch):
        monkeypatch.setattr(se.objectstore, "put", lambda key, data, content_type="": False)
        assert se.keep(dict(CASE)) is None


class TestTheCheck:
    """Nothing a model says is used unchecked."""

    def test_held_and_unissued_that_are_the_count_and_a_total_that_gives_the_percent(self):
        assert se.check(_answer(), _record()) == {"kind": "split", "held": 16_852_372, "unissued": 1_893_483,
                                                  "stated_total": 45_088_610}

    def test_a_split_without_a_stated_total_stands_on_its_quotes(self):
        assert se.check(_answer(stated_total=None, quote_total=None), _record()) == {
            "kind": "split", "held": 16_852_372, "unissued": 1_893_483}

    @pytest.mark.parametrize("over", [
        {"held": 16_852_373},                                         # one share off the cover's count
        {"held": None}, {"unissued": None}, {"unissued": 0},
        {"held": 18_745_856, "unissued": -1},
        {"quote_unissued": "1,893,483 shares issuable upon conversion of the Notes"},       # not verbatim
        {"quote_unissued": "currently issuable upon conversion of the Notes held by REA",   # verbatim, without the number
         "stated_total": None, "quote_total": None},
        {"quote_held": "shares of Common Stock held by REA", "stated_total": None, "quote_total": None},
        {"quote_held": None, "stated_total": None, "quote_total": None},
        {"stated_total": 53_581_878},                                 # not in the quote
        {"stated_total": 45_088_610, "quote_total": HELD},
        {"other_class": True},                                        # item 176's field
        {"counts_unissued": "unclear"},
    ])
    def test_an_answer_that_fails_is_no_answer(self, over):
        assert se.check(_answer(**over), _record()) is None

    # Findings item 259 — Avoro Capital on Arrowhead: the held shares are printed nowhere
    AVORO = "Includes 2,467,828 shares of Common Stock issuable upon exercise of warrants."
    AVORO_TOTAL = "Based on 140,857,021 shares of Common Stock outstanding as of November 2, 2026."

    def _avoro(self, text=None, **over):
        answer = _answer(**{"held": 11_355_555, "unissued": 2_467_828, "stated_total": 140_857_021, "quote_held": self.AVORO,
                            "quote_unissued": self.AVORO, "quote_total": self.AVORO_TOTAL, **over})
        return se.check(answer, _record(text=text or f"{self.AVORO} {self.AVORO_TOTAL}", aggregate=13_823_383, percent=9.64))

    def test_held_may_be_what_is_left_of_the_count_where_the_stated_total_proves_the_split(self):
        # 13,823,383 ÷ (140,857,021 + 2,467,828) = 9.64 %, the filed percent; of the class alone it is 9.81 %
        assert self._avoro() == {"kind": "split", "held": 11_355_555, "unissued": 2_467_828, "stated_total": 140_857_021}
        assert self._avoro(quote_held=None)["kind"] == "split"

    def test_without_a_total_what_is_left_of_the_count_is_the_models_word(self):
        """Franklin on Albemarle: "Includes 2,674,100 shares … issuable", no total — as filed."""
        assert self._avoro(stated_total=None, quote_total=None) is None

    def test_a_total_that_fits_with_and_without_the_unissued_shares_proves_nothing(self):
        """AQR on Avnet: 427 shares from notes move the percent by nothing — the total
        would 'prove' any small number."""
        small = "Includes 4,270 shares of Common Stock issuable upon exercise of warrants."
        answer = _answer(held=13_819_113, unissued=4_270, stated_total=140_857_021, quote_held=small,
                         quote_unissued=small, quote_total=self.AVORO_TOTAL)
        assert se.check(answer, _record(text=f"{small} {self.AVORO_TOTAL}", aggregate=13_823_383, percent=9.81)) is None

    def test_a_proved_split_still_needs_its_unissued_shares_and_its_total_quoted(self):
        assert self._avoro(quote_unissued="Includes shares of Common Stock issuable upon exercise of warrants.") is None
        assert self._avoro(quote_total="Based on the shares of Common Stock outstanding as of November 2, 2026.") is None
        assert self._avoro(text=f"{self.AVORO} Based on 140,857,021 shares outstanding.") is None     # the total's quote is not verbatim

    def _capped(self, count, held, unissued, total, warrants, percent=9.99, **over):
        outstanding, cap = f"based upon {total:,} Shares outstanding", "to the extent they would own more than 9.99% of the Shares"
        answer = _answer(**{"held": held, "unissued": unissued, "stated_total": total, "quote_held": None, "quote_unissued": warrants,
                            "quote_total": outstanding, "capped": True, "quote_reason": cap, **over})
        return se.check(answer, _record(text=f"{warrants}, {outstanding}, and may not be exercised {cap}.", aggregate=count, percent=percent))

    def test_a_caps_percent_proves_a_split_whose_count_is_the_caps_share_of_both(self):
        """RTW on Stoke: 6,537,475 ÷ (64,526,242 + 913,950) = 9.99 %, filed as 9.9, and the held shares are printed nowhere (item 491)."""
        warrants = "The amounts reported herein assume the exercise of warrants … to purchase 913,950 Shares"
        assert self._capped(6_537_475, 5_623_525, 913_950, 64_526_242, warrants, percent=9.9) == {
            "kind": "capped", "held": 5_623_525, "unissued": 913_950}

    def test_a_cap_proves_nothing_of_a_count_that_is_not_its_share(self):
        """Slate Path on Wolfspeed: 12.8 % of the class and its own warrants, beside a percent that is the cap alone."""
        warrants = "Includes 2,000,000 shares issuable upon exercise of warrants"
        assert self._capped(6_438_156, 4_438_156, 2_000_000, 48_338_641, warrants) is None

    # Findings item 491 — what else the filing's own total proves
    @pytest.mark.parametrize("count, unissued, total, percent, stands", [
        (2_329_749, 229_749, 23_091_062, 9.99, True),         # Adage on Pasithea: 9.990 with them, 10.089 without
        (22_895_125, 14_221_486, 656_965_384, 3.4, True),     # Jane Street on Super Micro: 3.411, 3.485
        (2_329_749, 229_749, 23_091_062, 10.03, False),       # neither gives it to the last digit
        (2_329_749, 4_749, 23_091_062, 10.09, False),         # so small that both give it
    ])
    def test_a_small_split_shows_in_the_last_digit_of_the_percent(self, count, unissued, total, percent, stands):
        words, outstanding = f"Includes {unissued:,} shares of Common Stock issuable upon exercise of warrants", f"based on {total:,} shares outstanding"
        answer = _answer(held=count - unissued, unissued=unissued, stated_total=total, quote_held=None, quote_unissued=words,
                         quote_total=outstanding)
        found = se.check(answer, _record(text=f"{words}, {outstanding}.", aggregate=count, percent=percent))
        assert (found or {}).get("kind") == ("split" if stands else None)

    def test_unissued_may_be_what_is_left_beside_the_held_shares(self):
        """CVI on SEALSQ prints the held shares alone."""
        both = "consists of (i) 3,136,465 Shares, and (ii) Shares issuable upon the exercise of warrants"
        cvi = (24_377_058, 3_136_465, 21_240_593, 222_773_999, both)
        assert self._capped(*cvi) == {"kind": "capped", "held": 3_136_465, "unissued": 21_240_593}
        # neither of the two numbers: the split is the model's own
        assert self._capped(*cvi[:4], "(ii) Shares issuable upon the exercise of warrants") is None
        # the held one, in a passage that says nothing of shares to come
        assert self._capped(*cvi[:4], "The number of Shares reported consists of (i) 3,136,465 Shares") is None
        # a total that proves nothing, for the percent is another
        assert self._capped(*cvi[:3], 202_773_999, both) is None

    @pytest.mark.parametrize("words, stands", [
        (f"{HELD} and (ii) shares of Common Stock currently issuable upon conversion of the Notes", True),
        ("it beneficially owns 18,745,855 shares, among them shares issuable upon conversion of the Notes", True),
        ("it holds Notes convertible into 11,893,483 shares", False),
    ])
    def test_a_passage_may_name_what_they_are_the_rest_beside(self, words, stands):
        """The held shares or the whole count, which are more than the unissued ones, and no other such number."""
        found = se.check(_answer(quote_unissued=words), _record(text=f"{HELD}. {words}. {TOTAL}"))
        assert (found or {}).get("kind") == ("split" if stands else None)

    def test_a_passage_may_name_more_of_them_than_the_count_has_behind_a_cap_alone(self):
        """Logos on Yarrow: the cap lets in 647,511 of the 1,267,556."""
        words = "The shares reported herein consist of 360,000 shares of Common Stock and prefunded warrants to acquire 1,267,556 shares"
        logos = (1_007_511, 360_000, 647_511, 9_437_693, words)
        assert self._capped(*logos) == {"kind": "capped", "held": 360_000, "unissued": 647_511}
        assert self._capped(*logos, capped=False) is None
        # Liberty 77 on Satellogic has two warrants in two sentences: the passage names the smaller one
        held = "beneficially own 30,000,000 Class A Shares, comprising (i) 10,000,000 Class A Shares and (ii) 20,000,000 issuable upon exercise"
        small, outstanding = "the 2,500,000 Class A Shares issuable upon exercise of the Liberty Advisory Fee Warrants", "based on 137,661,456 shares"
        answer = _answer(held=10_000_000, unissued=22_500_000, stated_total=137_661_456, quote_held=held, quote_unissued=small,
                         quote_total=outstanding)
        record = _record(text=f"{held}. In addition, they may own {small}, {outstanding}.", aggregate=32_500_000, percent=20.3)
        assert se.check(answer, record)["kind"] == "split"

    def test_unissued_may_be_the_whole_count(self):
        """MMCAP on POET: 19,155,361 ÷ (172,590,000 + 19,155,361) = 9.99 %, and nothing is held."""
        words = "which consists entirely of Common Shares underlying warrants that can be exercised within 60 days"
        mmcap = (19_155_361, 0, 19_155_361, 172_590_000, words)
        assert self._capped(*mmcap, capped=False) == {
            "kind": "split", "held": 0, "unissued": 19_155_361, "stated_total": 172_590_000}
        assert self._capped(*mmcap, capped=False, stated_total=None) is None

    # TPG and Frazier on Achieve: what was outstanding in March, and what was issued in April
    SINCE = ("the sum of (i) 53,239,988 shares of Common Stock outstanding on March 24, 2026, as set forth in the Annual Report on "
             "Form 10-K, and (ii) 49,418,069 shares of Common Stock sold by the Issuer on April 17, 2026")

    def test_a_total_may_stand_there_in_its_parts(self):
        both = "(i) 6,877,580 shares of Common Stock and (ii) 6,877,580 shares of Common Stock issuable upon exercise of 6,877,580 Warrants"
        split = {"held": 6_877_580, "unissued": 6_877_580, "stated_total": 102_658_057, "quote_held": both, "quote_unissued": both,
                 "quote_total": self.SINCE}
        record = _record(text=f"{both}, based on {self.SINCE}.", aggregate=13_755_160, percent=12.6)
        assert se.check(_answer(**split), record) == {
            "kind": "split", "held": 6_877_580, "unissued": 6_877_580, "stated_total": 102_658_057}
        assert se.check(_answer(**{**split, "stated_total": 102_658_058}), record) is None       # no sum of its quote
        # a sum of it that is not the total: the count would be 13.4 % of it, and 22.9 % of the March count
        assert se.check(_answer(**{**split, "stated_total": 53_240_012}), record) is None

    def test_a_plain_count_of_a_total_in_its_parts(self):
        why = "each of which cannot be exercised, if the holder would own more than 9.99%"
        no = {"counts_unissued": "no", "held": 6_625_788, "unissued": None, "stated_total": 102_658_057, "quote_held": None,
              "quote_unissued": None, "quote_total": self.SINCE, "quote_reason": why}
        record = _record(text=f"{self.SINCE}; Warrants {why}.", aggregate=6_625_788, percent=6.5)
        assert se.check(_answer(**no), record) == {"kind": "plain", "stated_total": 102_658_057}
        assert se.check(_answer(**no), {**record, "percent": 6.1}) is None

    def test_a_no_by_a_total_with_the_warrants_in_it_is_none(self):
        """TPG on Achieve, had a model overlooked the warrants: 13,755,160 is 12.6 % of a total that counts them too."""
        total = ("a total of 109,535,637 shares of Common Stock outstanding, which is the sum of (i) the 102,658,057 shares outstanding "
                 "and (ii) the 6,877,580 shares of Common Stock issuable upon exercise of the Warrants reported herein")
        no = {"counts_unissued": "no", "held": None, "unissued": None, "stated_total": 109_535_637, "quote_held": None,
              "quote_unissued": None, "quote_total": total, "quote_reason": "reported herein"}
        record = _record(text=f"This assumes {total}.", aggregate=13_755_160, percent=12.6)
        assert se.check(_answer(**no), record) is None
        issued = total.replace("issuable", "issued")
        assert se.check(_answer(**{**no, "quote_total": issued}), {**record, "text": f"This assumes {issued}."})["kind"] == "plain"

    def test_a_no_beside_a_cap_needs_the_count_stated_as_held(self):
        """A count that is the cap's share of the total gives the percent, whatever it is made of."""
        why = "exclude shares of Common Stock issuable upon exercise of Pre-Funded Warrants in excess of such beneficial ownership limitations"

        def no(count, total, percent, held):
            outstanding = f"based on {total:,} shares outstanding"
            answer = _answer(counts_unissued="no", held=count, unissued=0, capped=True, stated_total=total, quote_held=held,
                             quote_unissued=None, quote_total=outstanding, quote_reason=why)
            return se.check(answer, _record(text=f"{held}, {outstanding}. The securities {why}.", aggregate=count, percent=percent))
        # Fairmount on Mentari
        mentari = (10_555_507, 52_813_914, 19.99)
        assert no(*mentari, "10,555,507 shares of Common Stock directly held by Fund II") == {"kind": "plain", "stated_total": 52_813_914}
        assert no(*mentari, "shares of Common Stock directly held by Fund II") is None
        # Deep Track on LB Pharmaceuticals: by fund
        by_fund = "DTBMF and DTSOF directly hold 2,686,138 and 666,666 shares of Common Stock, respectively"
        assert no(3_352_804, 28_605_673, 11.7, by_fund)["kind"] == "plain"

    # CSS on Wolfspeed: two convertible notes, their sum is printed nowhere
    CSS_HELD = "50 Common Share from a June 2026 listed Option"
    CSS_NOTES = ("1,655,693 Common Shares from conversion of the 2.5% Convertible Note due 2031; "
                 "1,380,810 Common Shares from conversion of the 3.5% Convertible Note due 2031")
    CSS_TOTAL = "Number of outstanding shares reported by Company as of 5/1/2026 was 48,339,081 shares."

    def _css(self, **over):
        answer = _answer(**{"held": 50, "unissued": 3_036_503, "stated_total": 48_339_081, "quote_held": self.CSS_HELD,
                            "quote_unissued": self.CSS_NOTES, "quote_total": self.CSS_TOTAL, **over})
        return se.check(answer, _record(text=f"{self.CSS_HELD}; {self.CSS_NOTES}. {self.CSS_TOTAL}", aggregate=3_036_553, percent=5.91))

    def test_unissued_may_be_the_sum_of_the_parts_quoted_where_the_stated_total_proves_the_split(self):
        assert self._css() == {"kind": "split", "held": 50, "unissued": 3_036_503, "stated_total": 48_339_081}

    def test_a_sum_of_parts_without_the_totals_proof_is_no_answer(self):
        """Numbers add up by chance: without the proof a sum admits nothing (Baidu, no total)."""
        assert self._css(stated_total=None, quote_total=None) is None
        assert self._css(stated_total=51_375_584, quote_total=self.CSS_TOTAL) is None          # a total not in its quote

    def test_parts_that_do_not_add_up_or_are_not_quoted_verbatim_fail(self):
        assert self._css(quote_unissued=self.CSS_NOTES.replace("1,380,810", "1,380,811")) is None    # not in the text
        one = "1,655,693 Common Shares from conversion of the 2.5% Convertible Note due 2031"
        assert self._css(quote_unissued=one, quote_held=None) is None
        assert self._css(quote_unissued=one)["kind"] == "split"                  # … and beside the held shares they are the rest
        made_up = "1,655,693 Common Shares from one note and 1,380,810 Common Shares from another"
        assert self._css(quote_unissued=made_up) is None                         # adds up, and stands nowhere in the text
        assert not se._adds_up(self.CSS_NOTES, self.CSS_NOTES, 1_655_693)        # one number alone is no sum
        assert se._adds_up(self.CSS_NOTES, self.CSS_NOTES, 3_036_503)

    def test_quoted_numbers_that_do_not_add_up_to_the_cover_fail(self):
        # every number stands in its quote — but the cover reports one share more
        assert se.check(_answer(stated_total=None, quote_total=None), _record(aggregate=18_745_856)) is None

    def test_a_total_that_does_not_give_the_filed_percent_fails(self):
        text = TEXT.replace("45,088,610", "46,982,093")               # the total with the notes already in it
        answer = _answer(stated_total=46_982_093, quote_total=TOTAL.replace("45,088,610", "46,982,093"))
        assert se.check(answer, _record(text=text)) is None

    # Jane Street on Strive, Vivo on Pasithea
    PARTS = "The reported holding includes 1,555,555.57 shares that can be acquired from warrants."
    PARTS_TOTAL = "based on 88,453,685 shares outstanding as of September 25, 2026"

    def test_a_count_may_stand_there_with_a_part_of_a_share(self):
        answer = _answer(held=5_180_671, unissued=1_555_555, stated_total=88_453_685, quote_held=self.PARTS,
                         quote_unissued=self.PARTS, quote_total=self.PARTS_TOTAL)
        record = _record(text=f"{self.PARTS} It is {self.PARTS_TOTAL}.", aggregate=6_736_226, percent=7.5)
        assert se.check(answer, record) == {"kind": "split", "held": 5_180_671, "unissued": 1_555_555, "stated_total": 88_453_685}

    @pytest.mark.parametrize("text, number, there", [
        ("an aggregate of (i) 338,614.00 shares", 338_614, True),
        ("an aggregate of 1,555,555.57 shares", 1_555_555, True),
        ("limited to 9.99% of the class of shares", 9, False),                    # a percentage is no count
        ("in all 338,614.00.5 shares of the class", 338_614, False),
        ("an aggregate of 1,338,614.00 shares", 338_614, False),
        ("an aggregate of 12.338614 of the shares", 338_614, False),
    ])
    def test_the_part_of_a_share_ends_the_number(self, text, number, there):
        assert se._says(text, text, number) is there

    def test_a_number_is_not_found_inside_a_longer_one(self):
        text = TEXT.replace("1,893,483", "11,893,483")
        assert se.check(_answer(quote_unissued=NOTES.replace("1,893,483", "11,893,483")), _record(text=text)) is None

    def test_held_may_be_stated_in_the_same_sentence_as_the_unissued(self):
        both = f"{HELD} and {NOTES}"
        assert se.check(_answer(quote_held=None, quote_unissued=both), _record())["kind"] == "split"

    def test_a_count_wholly_unissued_needs_no_quote_for_what_is_held(self):
        text = "Consists of 3,703,703 shares of Class A Common Stock issuable upon exercise of warrants."
        answer = _answer(held=0, unissued=3_703_703, stated_total=None, quote_held=None, quote_total=None, quote_unissued=text)
        assert se.check(answer, _record(text=text, aggregate=3_703_703, percent=4.7)) == {
            "kind": "split", "held": 0, "unissued": 3_703_703}

    CAP = "The warrants are subject to a 9.99% beneficial ownership limitation."

    def test_a_capped_percent_is_known_as_capped(self):
        record = _record(text=f"{TEXT} {self.CAP}")
        assert se.check(_answer(capped=True, quote_reason=self.CAP), record) == {
            "kind": "capped", "held": 16_852_372, "unissued": 1_893_483}
        assert se.check(_answer(capped=True, quote_reason="a 9.99% blocker applies"), record) is None

    BOILERPLATE = "presuming that all warrants, if any, held by the reporting person were exercised, which it does not hold"
    PLAIN_TOTAL = "based on 46,982,093 shares outstanding"

    def test_words_that_were_not_about_the_count_make_it_plain(self):
        record = _record(text=f"{self.BOILERPLATE}; {self.PLAIN_TOTAL}")
        no = {"counts_unissued": "no", "held": None, "unissued": None, "stated_total": 46_982_093, "quote_held": None,
              "quote_unissued": None, "quote_total": self.PLAIN_TOTAL, "quote_reason": self.BOILERPLATE}
        assert se.check(_answer(**no), record) == {"kind": "plain", "stated_total": 46_982_093}
        assert se.check(_answer(**{**no, "held": 18_745_855}), record)["kind"] == "plain"
        assert se.check(_answer(**{**no, "held": 18_745_854}), record) is None
        assert se.check(_answer(**{**no, "quote_reason": "the reporting person holds no warrants"}), record) is None
        assert se.check(_answer(**{**no, "quote_reason": None}), record) is None
        assert se.check(_answer(**{**no, "capped": True}), record) is None
        assert se.check(_answer(**{**no, "unissued": 5}), record) is None

    # Findings item 260 — Millennium on Whirlpool, on Better Home and on Immunic
    MILLENNIUM = ("the percent of the class reported herein as beneficially owned by such reporting person gives effect to "
                  "shares deemed to be outstanding as provided in Rule 13d-3(d)(1)(i), if any, presuming that all those "
                  "warrants to purchase shares of the class reported herein that are held or otherwise controlled by any "
                  "reporting person are exercisable within sixty days of the date hereof.")

    def test_no_without_a_total_that_proves_it_is_the_models_word_alone(self):
        """The same clause stands on every statement of the filer: it says neither
        that warrants are in the count nor that none are."""
        no = {"counts_unissued": "no", "held": None, "unissued": None, "stated_total": None, "quote_held": None,
              "quote_unissued": None, "quote_total": None, "quote_reason": self.MILLENNIUM}
        assert se.check(_answer(**no), _record(text=self.MILLENNIUM)) is None
        # … nor does the count itself in a sentence, which says nothing of what it is made of
        count = "The reporting person beneficially owns 18,745,855 shares."
        held = {**no, "held": 18_745_855, "quote_held": count}
        assert se.check(_answer(**held), _record(text=f"{count} {self.MILLENNIUM}")) is None

    def test_a_plain_count_whose_stated_total_gives_the_percent(self):
        total = self.PLAIN_TOTAL
        record = _record(text=f"{self.BOILERPLATE}; {total}")
        no = {"counts_unissued": "no", "held": None, "unissued": None, "quote_held": None, "quote_unissued": None,
              "quote_reason": self.BOILERPLATE, "quote_total": total}
        assert se.check(_answer(**no, stated_total=46_982_093), record) == {"kind": "plain", "stated_total": 46_982_093}
        # a total that stands in no sentence, and one the count is not the filed percent of
        assert se.check(_answer(**{**no, "quote_total": self.BOILERPLATE}, stated_total=46_982_093), record) is None
        other = "based on 45,088,610 shares outstanding"
        assert se.check(_answer(**{**no, "quote_total": other}, stated_total=45_088_610),
                        _record(text=f"{self.BOILERPLATE}; {other}")) is None
        assert se.check(_answer(**no, stated_total=46_982_09), record) is None


class TestTheVerdict:
    def test_the_newest_usable_answer_is_checked_against_the_statement_as_read(self):
        record = _record([_answer(held=1), _answer()])
        assert se.verdict_for(record, 18_745_855, 39.9)["kind"] == "split"
        assert se.verdict_for(record, 18_745_855, 38.0) is None       # the record is of other numbers
        assert se.verdict_for(record, 18_000_000, 39.9) is None
        assert se.verdict_for(_record(), 18_745_855, 39.9) is None and se.verdict_for(None, 1, 1.0) is None

    def test_an_answer_of_a_lesser_model_or_an_older_prompt_is_not_used(self, monkeypatch):
        record = _record([_answer()])
        record["answers"][0]["model"] = "claude-haiku-5-5"
        assert se.verdict_for(record, 18_745_855, 39.9) is None
        record["answers"][0].update(model="claude-fable-5-2", prompt_version=se.PROMPT_VERSION - 1)
        assert se.verdict_for(record, 18_745_855, 39.9) is None


def _reply(**over):
    return {**_answer(**over), "model": "claude-fable-5-2", "input_tokens": 900, "output_tokens": 120}


class TestAsking:
    def test_the_model_is_asked_through_the_one_door_with_its_own_schema_and_longest_answer(self, bucket, monkeypatch):
        sent = []
        monkeypatch.setattr(footnote_model, "ask", lambda case, model, prompt=None, **kw: sent.append((case, model, prompt, kw)) or _reply())
        record = se.keep(dict(CASE))
        out = se.ask(record)
        [(case, model, prompt, kw)] = sent
        assert prompt == se.PROMPT and kw == {"schema": se.Answer, "max_tokens": se.MAX_TOKENS}
        assert "Reported number of shares: 18,745,855" in case and "Reported percent of class: 39.9" in case and TEXT in case
        assert out == {"asked": 1, "kind": "split", "input_tokens": 900, "output_tokens": 120}
        [stored] = json.loads(bucket[se.key_for(ACC)])["answers"]
        assert stored["answer"] == _answer() and stored["verdict"]["kind"] == "split" and stored["prompt_version"] == se.PROMPT_VERSION

    def test_an_answer_that_fails_the_check_is_kept_all_the_same(self, bucket, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: _reply(held=5))
        out = se.ask(se.keep(dict(CASE)))
        assert out["kind"] is None and json.loads(bucket[se.key_for(ACC)])["answers"][0]["verdict"] is None

    def test_nobody_is_asked_twice(self, bucket, monkeypatch):
        calls = []
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: calls.append(1) or _reply())
        record = se.keep(dict(CASE))
        se.ask(record)
        assert se.ask(record)["asked"] == 0 and len(calls) == 1
        assert se.ask(record, again=True)["asked"] == 1 and len(record["answers"]) == 2

    def test_a_model_below_the_minimum_is_not_asked(self, bucket, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: pytest.fail("asked"))
        with pytest.raises(footnote_model.Unavailable, match="below the minimum"):
            se.ask(se.keep(dict(CASE)), model="claude-haiku-5-5")

    def test_no_usable_answer_is_kept_with_the_case_and_not_paid_for_twice(self, bucket, monkeypatch):
        """Findings item 258: Crestview's statement on Camping World was cut off at
        the longest answer allowed; nothing was kept, so every run would ask it again."""
        calls = []

        def cut_off(*a, **k):
            calls.append(1)
            raise footnote_model.NoAnswer("no answer (stop_reason max_tokens)", "claude-fable-5-2", 2400, 2000)
        monkeypatch.setattr(footnote_model, "ask", cut_off)
        record = se.keep(dict(CASE))
        assert se.ask(record) == {"asked": 1, "kind": se.NO_ANSWER, "input_tokens": 2400, "output_tokens": 2000}
        [stored] = json.loads(bucket[se.key_for(ACC)])["answers"]
        assert stored["answer"] is None and stored["verdict"] is None and "max_tokens" in stored["no_answer"]
        assert (stored["model"], stored["prompt_version"], stored["output_tokens"]) == ("claude-fable-5-2", se.PROMPT_VERSION, 2000)
        assert se.ask(record)["asked"] == 0 and len(calls) == 1                  # not asked again …
        assert se.ask(record, again=True)["asked"] == 1 and len(calls) == 2      # … unless told to

    def test_an_entry_without_an_answer_is_no_answer_to_the_reader(self, bucket, monkeypatch):
        """The statement stays as filed — and an answer given before it stays in force."""
        record = se.keep(dict(CASE))
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: _reply())
        se.ask(record)
        good = se.answer_for(record)

        def cut_off(*a, **k):
            raise footnote_model.NoAnswer("no answer (stop_reason refusal)", "claude-fable-5-2", 2400, 10)
        monkeypatch.setattr(footnote_model, "ask", cut_off)
        se.ask(record, again=True)
        assert len(record["answers"]) == 2 and se.answer_for(record) is good
        assert se.verdict_for(record, CASE["aggregate"], CASE["percent"])["kind"] == "split"
        alone = {**_record(), "answers": [record["answers"][1]]}
        assert se.answer_for(alone) is None and se.verdict_for(alone, CASE["aggregate"], CASE["percent"]) is None

    def test_an_answer_that_cannot_be_kept_stops(self, bucket, monkeypatch):
        record = se.keep(dict(CASE))
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: _reply())
        monkeypatch.setattr(se.objectstore, "put", lambda key, data, content_type="": False)
        with pytest.raises(footnote_model.Unavailable, match="could not be kept"):
            se.ask(record)


def test_a_statement_read_from_edgar_is_the_filers_own_case():
    """A joint 13G: the case is about the filer's row, as the scrape finds it (findings item 377)."""
    import pathlib
    from unittest.mock import patch
    from app.scraper import sec_client
    doc = (pathlib.Path(__file__).parent / "fixtures" / "13ga_franklin_nrg_2026.xml").read_text()
    record = {"name": "FRANKLIN TEMPLETON INC", "formerNames": [{"name": "FRANKLIN RESOURCES INC", "to": "2026-08-14T04:00:00.000Z"}]}
    with patch.object(sec_client, "_get_text", return_value=doc), patch.object(sec_client, "_submissions", return_value=record), \
         patch.object(se, "case_of", side_effect=lambda xml, person, accession: (xml["issuer_name"], person["name"], accession)):
        assert se._case_from_edgar({"issuer_cik": "1013871", "accession": "0000038777-26-000207"}) == (
            "NRG Energy, Inc.", "Franklin Resources, Inc.", "0000038777-26-000207")


class TestTheManualPass:
    STATEMENTS = [{"issuer": "Wolfspeed, Inc.", "issuer_cik": "895419", "accession": ACC},
                  {"issuer": "Wolfspeed, Inc.", "issuer_cik": "895419", "accession": "0001104659-26-000001"},
                  {"issuer": "Yarrow Bioscience, Inc.", "issuer_cik": "1", "accession": "0001104659-26-000002"}]

    @pytest.fixture
    def graph(self, monkeypatch):
        monkeypatch.setattr(se, "statements_in_graph", lambda company=None: [
            s for s in self.STATEMENTS if not company or company.lower() in s["issuer"].lower()])

    def _case_from(self, statement):
        if statement["accession"] == "0001104659-26-000001":
            return None                                               # a plain statement
        return {**CASE, "accession": statement["accession"], "issuer": statement["issuer"]}

    def test_a_dry_run_asks_nobody_and_keeps_nothing(self, bucket, graph, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: pytest.fail("asked"))
        out = se.read_explanations(dry_run=True, case_from=self._case_from)
        assert (out["statements"], out["cases"], out["to_ask"], out["asked"]) == (3, 2, 2, 0) and not bucket
        one = footnote_model.worst_case(se.case_text(_record()), prompt=se.PROMPT, max_tokens=se.MAX_TOKENS)
        assert abs(out["worst_case"] - 2 * one) < 10                  # the two cases differ by the issuer's name
        assert 2 * se.MAX_TOKENS < out["worst_case"] < 2 * 8_000      # its own longest answer, not the table reader's 16,000

    def test_every_case_is_kept_and_asked_once(self, bucket, graph, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: _reply())
        out = se.read_explanations(case_from=self._case_from)
        assert (out["cases"], out["asked"], out["kinds"], out["input_tokens"]) == (2, 2, {"split": 2}, 1800)
        assert len(bucket) == 2
        again = se.read_explanations(case_from=self._case_from)
        assert (again["to_ask"], again["asked"]) == (0, 0) and "answered: split" in again["lines"][0]

    def test_it_stops_at_a_token_limit_and_keeps_what_was_answered(self, bucket, graph, monkeypatch):
        replies = iter([_reply()])

        def ask(*a, **k):
            try:
                return next(replies)
            except StopIteration:
                raise footnote_model.OverBudget("the token limit per run would be passed") from None
        monkeypatch.setattr(footnote_model, "ask", ask)
        out = se.read_explanations(case_from=self._case_from)
        assert out["asked"] == 1 and "token limit" in out["stopped"]
        assert [len(json.loads(v)["answers"]) for v in bucket.values()] == [1, 0]     # the second case is kept, unanswered

    def test_a_case_without_a_usable_answer_does_not_stop_the_run(self, bucket, graph, monkeypatch):
        """Item 258: the run of 2026-12-14 stopped at its 56th case, with 242 behind it."""
        replies = iter([footnote_model.NoAnswer("no answer (stop_reason max_tokens)", "claude-fable-5-2", 2400, 2000), _reply()])

        def ask(*a, **k):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply
        monkeypatch.setattr(footnote_model, "ask", ask)
        out = se.read_explanations(case_from=self._case_from)
        assert out["stopped"] is None and out["asked"] == 2 and out["kinds"] == {se.NO_ANSWER: 1, "split": 1}
        assert (out["input_tokens"], out["output_tokens"]) == (3300, 2120)       # what the lost answer cost is counted
        assert out["lines"][0].endswith("→ no answer")
        again = se.read_explanations(case_from=self._case_from)
        assert (again["to_ask"], again["asked"]) == (0, 0) and "(asked: no answer)" in again["lines"][0]

    def test_one_company_and_a_limit(self, bucket, graph, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: _reply())
        assert se.read_explanations(company="yarrow", case_from=self._case_from)["cases"] == 1
        assert se.read_explanations(limit=1, dry_run=True, case_from=self._case_from)["cases"] == 1

    def test_a_case_that_cannot_be_kept_stops_before_anybody_is_asked(self, bucket, graph, monkeypatch):
        monkeypatch.setattr(footnote_model, "ask", lambda *a, **k: pytest.fail("asked"))
        monkeypatch.setattr(se.objectstore, "put", lambda key, data, content_type="": False)
        assert "could not be kept" in se.read_explanations(case_from=self._case_from)["stopped"]
