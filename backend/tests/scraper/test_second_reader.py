"""The second reader of an ownership table (app/scraper/second_reader.py): what is sent, what an answer may do, what it may not.

The tables are pieces of real filings, the answers are written here by the text of the cells they point at. No model is asked."""
import copy
import json

import pytest

from app import objectstore
from app.scraper import footnote_model, model_run, proxy_footnotes, second_reader as sr, second_reader_ask as ask
from app.scraper.proxy_statement import read_holder_table
from tests.scraper.model_fakes import BatchDoor
from tests.scraper.second_reader_cases import A, B, BEFORE, ECHOSTAR, MODEL, STRIVE, URL, cell_of, echostar, holder, page, strive


def _said(rows):
    return {tuple(r["names"]): (r["stake_pct"], r["share_class"], r["voting_power_pct"], r.get("read_by_model")) for r in rows}


class TestWhatIsSent:
    def test_the_ownership_table_as_numbered_cells_with_the_words_before_it(self):
        text = sr.as_text("EchoStar Corporation", sr.case_of(page(ECHOSTAR)))
        assert text.startswith(f"Company: EchoStar Corporation\n\n=== TABLE T0 ===\nWORDS BEFORE: …{BEFORE}\n")
        assert "\nR5 | C0 Charles W. Ergen (4), (5) | C1 148,681,347 | C2 50.9% | C3 90.3%\n" in text

    def test_a_table_about_pay_is_not_sent(self):
        pay = [["Name", "Salary", "Bonus, percent of salary"], ["A Director Example", "$900,000", "120%"]]
        [table] = sr.case_of(page(pay, before="Summary compensation.") + page(ECHOSTAR))
        assert table["t"] == 1

    def test_a_percent_sign_in_a_cell_of_its_own_belongs_to_its_figure(self):
        rows = [["Name of beneficial owner", "Shares", "Percent", ""], ["BlackRock, Inc.", "1,000", "7.2", "%"]]
        [table] = sr.case_of(page(rows))
        assert table["grid"][1] == [(0, 1, "BlackRock, Inc."), (1, 2, "1,000"), (2, 4, "7.2%")]

    def test_a_dollar_sign_or_a_bracket_alone_is_no_cell(self):
        [table] = sr.case_of(page([["Name of Beneficial Owner", "", "Value", "Percent"], ["BlackRock, Inc.", "$", "1,000", "7.2%"]]))
        assert table["grid"][1] == [(0, 1, "BlackRock, Inc."), (2, 3, "1,000"), (3, 4, "7.2%")]

    def test_the_words_before_a_table_go_back_to_the_table_before_it(self):
        """… and are the page's own: no comment, no style sheet."""
        html = page(ECHOSTAR).replace("</body>", "<p>The next<!-- Anchor --> table.</p><style>td {top: 0}</style>" + page(STRIVE, before="Beneficial owners.")[12:])
        first, second = sr.case_of(html)
        assert first["before"] == BEFORE and second["before"] == "The next table. Beneficial owners."

    def test_a_table_without_a_percentage_is_not_sent(self):
        """There is no holder in it to point at."""
        assert sr.case_of(page([["Name of Beneficial Owner", "Shares"], ["BlackRock, Inc.", "1,000"]])) == []

    def test_a_table_that_goes_on_over_the_page_is_sent_too(self):
        """The page break leaves a table of its own without a word of beneficial ownership (Ralph Lauren's two managers)."""
        head = ["Name of Holder", "Number of Shares", "Percent of Class"]
        html = (page([head, ["BlackRock, Inc.", "1,000", "7.2%"]])
                + "<p>12</p><table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in (head, ["FMR LLC", "900", "6.4%"])) + "</table>")
        assert [t["t"] for t in sr.case_of(html)] == [0, 1]

    def test_nothing_that_states_an_owner_is_no_case(self):
        assert sr.case_of("<html><body><table><tr><td>Total</td><td>5%</td></tr></table></body></html>") == []


class TestWhatAnAnswerMayPointAt:
    def test_a_right_answer_stands(self):
        rows, refused = sr.rows_of(*echostar())
        assert not refused
        assert _said(rows) == {("Charles W. Ergen",): (50.9, "Class A", 90.3, None), ("State Street Corporation",): (6.7, "Class A", None, None),
                               ("BlackRock, Inc.",): (6.6, "Class A", None, None),
                               ("Vanguard Capital Management LLC",): (6.2, "Class A", None, None)}

    def test_a_percent_columns_figure_needs_no_sign_of_its_own(self):
        tables = sr.case_of(page([["Name of Beneficial Owner", "Shares", "Percent of class"], ["BlackRock, Inc.", "1,000", "7.2"]]))
        [row], refused = sr.rows_of(tables, {"holders": [holder(tables, "BlackRock, Inc.", ("7.2", "1,000", "class", None))], "others": []})
        assert row["stake_pct"] == 7.2 and not refused

    @pytest.mark.parametrize("change, why", [
        (lambda h, at: h.update(cell="T0R99C0"), "no such name cell"),
        (lambda h, at: h.update(cell="the first row"), "no such name cell"),
        (lambda h, at: h.update(names=["Charles William Ergen"]), "a name that is not in its cell"),
        (lambda h, at: h.update(names=[]), "a name that is not in its cell"),
        (lambda h, at: h.update(names=["Charles W. Ergen", " "]), "a name that is not in its cell"),
        (lambda h, at: h.update(percents=[]), "no percentage"),
        (lambda h, at: h["percents"][0].update(cell=at("148,681,347")), "no percentage in the cell"),
        (lambda h, at: h["percents"][0].update(cell="T0R5C9"), "no percentage in the cell"),
        (lambda h, at: h["percents"][0].update(cell=at("6.7%")), "a percentage of another row"),
        (lambda h, at: h["percents"][0].update(security="Class C Common Stock"), "a security the text does not name"),
        (lambda h, at: h["percents"][1].update(of="class"), "a share of the votes taken for one of a class"),
        (lambda h, at: h["percents"][0].update(of="votes"), "votes under a heading that does not speak of them"),
        (lambda h, at: h["percents"][0].update(shares=at("Charles W. Ergen (4), (5)").replace("C0", "C9")), "no number of shares in the cell"),
        (lambda h, at: h["percents"][0].update(shares=at("10,669,170")), "shares of another row"),
    ])
    def test_a_pointer_that_does_not_hold_is_refused(self, change, why):
        tables, answer = echostar()
        change(answer["holders"][0], lambda text: cell_of(tables, text))
        rows, refused = sr.rows_of(tables, answer)
        assert [r["rejected"] for r in refused] == [why]
        assert ("Charles W. Ergen",) not in _said(rows) and len(rows) == 3

    def test_a_figure_left_of_the_name_is_not_the_holders(self):
        rows = [["Percent of class", "Name of beneficial owner", "Shares"], ["7.2%", "BlackRock, Inc.", "1,000"]]
        tables = sr.case_of(page(rows))
        _, [refused] = sr.rows_of(tables, {"holders": [holder(tables, "BlackRock, Inc.", ("7.2%", "1,000", "class", None))], "others": []})
        assert refused["rejected"] == "a percentage of another row"

    def test_the_figure_of_the_holder_below_is_not_this_ones(self):
        """The same table lets a holder's rows go on below its name — up to the next name, small holders' too."""
        rows = [["Name of beneficial owner", "Class", "Shares", "Percent of class"],
                ["A Founder Example", "Class A Common Stock", "10", "7.0%"], ["", "Class B Common Stock", "90", "61.0%"],
                ["A Director Example", "Class B Common Stock", "80", "55.0%"]]
        tables = sr.case_of(page(rows))
        first = cell_of(tables, "A Founder Example")
        percents = [{"cell": first.replace("R1C0", f"R{r}C3"), "shares": None, "of": "class", "security": s} for r, s in ((1, A), (2, B))]
        answer = {"holders": [{"cell": first, "names": ["A Founder Example"], "group": False, "percents": percents}],
                  "others": [cell_of(tables, "A Director Example")]}
        [row], refused = sr.rows_of(tables, answer)
        assert (row["stake_pct"], row["share_class"], refused) == (61.0, "Class B", [])
        percents[1]["cell"] = first.replace("R1C0", "R3C3")
        assert [r["rejected"] for r in sr.rows_of(tables, answer)[1]] == ["a percentage of another row"]

    def test_a_class_its_own_heading_does_not_name(self):
        tables, answer = strive()
        answer["holders"][0]["percents"][0]["security"] = "Class A"
        assert [r["rejected"] for r in sr.rows_of(tables, answer)[1]] == ["another security than its heading names"]

    def test_a_series_is_named_by_its_letter_with_or_without_its_kind(self):
        """Our own reading of a heading says "Series H Preferred Stock", an answer may say "Series H" (findings item 398)."""
        rows = [["Name of beneficial owner", "Shares", "Percent of Series H Preferred Stock", "Percent of Series F Preferred Stock"],
                ["A Life Insurer Example Co", "17,950", "100%", ""]]
        tables = sr.case_of(page(rows))
        answer = {"holders": [holder(tables, "A Life Insurer Example Co", ("100%", "17,950", "class", "Series H"))], "others": []}
        [row], refused = sr.rows_of(tables, answer)
        assert (row["stake_pct"], refused) == (100.0, [])
        answer["holders"][0]["percents"][0]["security"] = "Series F Preferred Stock"
        assert [r["rejected"] for r in sr.rows_of(tables, answer)[1]] == ["another security than its heading names"]

    def test_the_percent_of_voting_stock_beside_one_of_the_class_is_the_votes(self):
        """United States Antimony; alone in its table it is what the shares are called (NovaGold)."""
        rows = [["Name of beneficial owner", "Shares", "Percent of Class", "Percent of Voting Stock"], ["Creative Planning, LLC", "7,435,101", "5.2%", "5.1%"]]
        tables = sr.case_of(page(rows))
        both = holder(tables, "Creative Planning, LLC", ("5.2%", None, "class", None), ("5.1%", None, "votes", None))
        [row], refused = sr.rows_of(tables, {"holders": [both], "others": []})
        assert (row["stake_pct"], row["voting_power_pct"], refused) == (5.2, 5.1, [])
        both["percents"] = both["percents"][1:]
        assert [r["rejected"] for r in sr.rows_of(tables, {"holders": [both], "others": []})[1]] == [
            "votes under a heading that does not speak of them"]


#: Duolingo 2026: the table goes on in a second one, which has the same columns and no headings
DUOLINGO = ([["Name of Beneficial Owner", "Class A Number of Shares", "Class A Percentage", "Class B Number of Shares", "Class B Percentage",
              "Percentage of Voting Power"], ["Baillie Gifford & Co (2)", "4,900,679", "12.1%", "—", "—", "2.9%"]],
            [["Named Executive Officers and Directors:", "", "", "", "", ""], ["Luis von Ahn (6)", "—", "*", "3,698,995", "55.2%", "40.0%"],
             ["Severin Hacker (7)", "72", "*", "3,058,858", "47.7%", "35.8%"]])


class TestATablePrintedInParts:
    def _read(self, *parts, of="votes"):
        """What the holder of the last part's last row comes to, or why the answer does not count."""
        tables = sr.case_of(page(*parts))
        assert len(tables) == len(parts)
        whom = holder(tables, "Severin Hacker (7)", ("47.7%", "3,058,858", "class", "Class B"), ("35.8%", None, of, None))
        rows, refused = sr.rows_of(tables, {"holders": [whom], "others": []})
        return refused[0]["rejected"] if refused else (rows[0]["stake_pct"], rows[0]["share_class"], rows[0]["voting_power_pct"])

    def test_the_headings_of_the_first_part_stand_over_the_others(self):
        first, second = DUOLINGO
        assert self._read(first, second) == (47.7, "Class B", 35.8)
        assert self._read(first, second[:2], [["Officers, continued", "", "", "", "", ""], second[2]]) == (47.7, "Class B", 35.8)

    def test_and_say_what_a_figure_is_not(self):
        assert self._read(*DUOLINGO, of="class") == "a share of the votes taken for one of a class"

    #: a heading over the same columns, the last one another
    OWN = ["Name", "A shares", "A percentage", "B shares", "B percentage", "Percentage of all shares"]

    def test_a_part_with_a_heading_of_its_own_is_read_by_that(self):
        first, second = DUOLINGO
        assert self._read(first, [self.OWN] + second[1:]) == "votes under a heading that does not speak of them"

    def test_the_nearest_heading_above_speaks(self):
        """Not that of a table further up, and none that follows, in this table or in the next."""
        first, second = DUOLINGO
        other = [self.OWN, ["BlackRock, Inc.", "1,000", "7.2%", "—", "—", "7.1%"]]
        assert self._read(other, first, second) == (47.7, "Class B", 35.8)
        assert self._read(first, second, other) == (47.7, "Class B", 35.8)
        assert self._read(first, second + other) == (47.7, "Class B", 35.8)

    def test_another_table_says_nothing_about_this_one(self):
        """One with other columns: what stands at the sixth place there heads something else."""
        first, second = DUOLINGO
        assert self._read([row + [""] for row in first[:1]] + [first[1] + ["(2)"]], second) == "votes under a heading that does not speak of them"


#: Reddit 2026: under the founder's own line the shares others gave a proxy for, then both together
REDDIT = [["Name of Beneficial Owner", "Class A Common Stock Number (#)", "Class A Common Stock Percent (%)", "Class B Common Stock Number (#)",
           "Class B Common Stock Percent (%)", "Percent of Total Voting Power (%)"],
          ["Steven Huffman (2)", "1,868,737", "1.3", "3,786,584", "7.4", "6.1"],
          ["Shares subject to voting proxy (3)", "66,607", "*", "45,946,264", "89.7", "70.0"],
          ["Total", "1,935,344", "1.4", "49,732,848", "97.1", "76.1"],
          ["Advance Magazine Publishers, Inc. (4)", "—", "—", "42,759,328", "83.5", "65.2"]]


class TestWhatIsNoStakeOfTheirs:
    """Figures a table states for a holder that are not what the holder owns (findings item 487)."""

    def _reddit(self, rows=REDDIT):
        tables = sr.case_of(page(rows))
        founder = holder(tables, "Steven Huffman (2)", ("1.3", "1,868,737", "class", A), ("7.4", "3,786,584", "class", B), ("6.1", None, "votes", None))
        for line, *percents in ((rows[2][0], ("89.7", "45,946,264", "class", B), ("70.0", None, "votes", None)),
                                (rows[3][0], ("97.1", "49,732,848", "class", B), ("76.1", None, "votes", None))):
            founder["percents"] += holder(tables, line, *percents)["percents"]
        others = holder(tables, "Advance Magazine Publishers, Inc. (4)", ("83.5", "42,759,328", "class", B), ("65.2", None, "votes", None))
        return tables, {"holders": [founder, others], "others": []}

    def test_shares_voted_by_proxy_are_not_added_to_the_holders_own(self):
        """They stand in the rows of those who own them, and the votes of the table's holders came to 141 %."""
        rows, refused = sr.rows_of(*self._reddit())
        assert not refused and _said(rows) == {("Steven Huffman",): (7.4, "Class B", 6.1, None),
                                               ("Advance Magazine Publishers, Inc.",): (83.5, "Class B", 65.2, None)}
        assert rows[0]["percents"] == [1.3, 7.4]

    def test_a_line_below_that_names_a_class_goes_on_with_the_holder(self):
        lines = [REDDIT[0], REDDIT[1], ["Class B Common Stock"] + REDDIT[2][1:], ["", "1,935,344 shares"] + REDDIT[3][2:], REDDIT[4]]
        tables = sr.case_of(page(lines))
        founder = holder(tables, "Steven Huffman (2)", ("7.4", "3,786,584", "class", B), ("6.1", None, "votes", None))
        for r, pct in ((2, "89.7"), (3, "97.1")):
            [below] = holder(tables, "45,946,264" if r == 2 else "49,732,848", (pct, None, "class", B), names=["x"])["percents"]
            one = {**founder, "percents": founder["percents"] + [below]}
            [row], refused = sr.rows_of(tables, {"holders": [one], "others": []})
            assert (row["stake_pct"], row["voting_power_pct"], refused) == (float(pct), 6.1, [])

    def test_the_figure_beside_the_holders_address_is_theirs(self):
        """The name has a line to itself (Albemarle, Deere, Mastercard …)."""
        tables = sr.case_of(page([["Name of beneficial owner", "Shares", "Percent of class"], ["BlackRock, Inc.", "", ""],
                                  ["50 Hudson Yards, New York, NY 10001", "9,700,000", "8.2%"]]))
        whom = holder(tables, "BlackRock, Inc.") | {"percents": holder(tables, "50 Hudson Yards, New York, NY 10001", ("8.2%", "9,700,000", "class", None))["percents"]}
        [row], refused = sr.rows_of(tables, {"holders": [whom], "others": []})
        assert (row["stake_pct"], refused) == (8.2, [])

    def _malone(self, *below, first=("Liberty Global Class A", "4,479,482", "2.6%", "30.3%")):
        """Liberty Global 2026: a line for every class, and the address on the lines below the name."""
        rows = [["Name and Address of Beneficial Owner", "Title of Class", "Amount and Nature", "Percent of Class", "Voting Power"],
                ["John C. Malone", *first], *([*line[:4], ""] for line in below),
                ["Robert R. Bennett", "Liberty Global Class B", "981,873", "7.6%", "3.2%"]]
        tables, (title, count, pct, votes) = sr.case_of(page(rows)), first
        whom = holder(tables, "John C. Malone", *([(pct, count, "class", title)] if pct else []), (votes, None, "votes", None))
        for words, title, count, pct, *said in below:
            whom["percents"] += holder(tables, words, (pct, count, "class", said[0] if said else title))["percents"]
        [row], refused = sr.rows_of(tables, {"holders": [whom], "others": []})
        assert not refused
        return row["stake_pct"], row["share_class"], row["voting_power_pct"], row["percents"]

    def test_the_next_class_beside_the_holders_address_is_theirs(self):
        """Dropped as somebody else's, the 67.8 % of the Class B left 2.6 % of the Class A (findings item 491)."""
        b = ("c/o Liberty Global Ltd.", "Liberty Global Class B", "8,787,373", "67.8%")
        c = ("Clarendon House, 2 Church Street", "Liberty Global Class C", "20,336,441", "13.6%")
        assert self._malone(b, c) == (67.8, "Class B", 30.3, [2.6, 67.8, 13.6])
        # of the first class the table has an asterisk (Michael T. Fries)
        assert self._malone(b, first=("Liberty Global Class A", "1,416,118", "", "9.9%")) == (67.8, "Class B", 9.9, [67.8])

    def test_the_same_class_once_more_is_not_theirs(self):
        proxy = ("Shares subject to voting proxy", "Liberty Global Class A", "8,787,373", "67.8%")
        assert self._malone(proxy) == (2.6, "Class A", 30.3, [2.6])
        # nor one the line does not name, whatever the answer says
        nameless = ("Shares subject to voting proxy", "", "8,787,373", "67.8%", "Liberty Global Class B")
        assert self._malone(nameless) == (2.6, "Class A", 30.3, [2.6])
        assert self._malone(nameless, first=("Liberty Global Class A", "1,416,118", "", "9.9%")) == (None, None, 9.9, [])

    @staticmethod
    def _iren(count="1", votes="19.76%", second="B Class Shares", cast="—"):
        rows = [["Name", "Ordinary Shares Number", "Percentage of Ordinary Shares", f"{second} Number", f"Percentage of {second}", "Number of Votes",
                 "Percentage of Total Voting Power"], ["Daniel Roberts (2)", "13,189,713", "3.22%", count, "50.00%", cast, votes]]
        tables = sr.case_of(page(rows))
        percents = [("3.22%", "13,189,713", "class", "Ordinary Shares"), ("50.00%", count, "class", second)]
        whom = holder(tables, "Daniel Roberts (2)", *percents, *([(votes, None if cast == "—" else cast, "votes", None)] if votes else []))
        [row], refused = sr.rows_of(tables, {"holders": [whom], "others": []})
        assert not refused
        return row["stake_pct"], row["share_class"], row["voting_power_pct"]

    def test_one_share_that_is_there_for_its_votes_is_no_half_of_the_company(self):
        assert self._iren() == (3.22, None, 19.76)

    @pytest.mark.parametrize("how, stake", [
        # a founder's class with far fewer shares than the common, not next to none
        ({"count": "26,000", "second": "Class B Shares"}, (50.0, "Class B", 19.76)),
        # nothing else in the table says what the share is good for: a few thousand can hold all votes
        ({"votes": "", "second": "Class B Shares"}, (50.0, "Class B", None)),
        # a preferred is no stake beside the common already, and still tells that there are two kinds
        ({"second": "Series H Preferred Stock"}, (3.22, "Ordinary Shares", 19.76)),
        # the votes a holder has are no shares, however many
        ({"count": "26,000", "second": "Class B Shares", "cast": "131,897,130,000"}, (50.0, "Class B", 19.76))])
    def test_a_small_class_that_stays(self, how, stake):
        assert self._iren(**how) == stake

    def _coinbase(self, own=True, names=("Brian Armstrong",)):
        trusts = "Entities affiliated with and trusts established by Brian Armstrong with Independent Trustee (3)"
        rows = [["Name of Beneficial Owner", "Class B Common Stock Number (#)", "Class B Common Stock Percent (%)", "Percent of Total Voting Power"],
                [trusts, "9,865,967", "24.0", "18.9"], ["Brian Armstrong (4)", "25,639,618", "62.5", "49.6"]]
        tables = sr.case_of(page(rows))
        group = holder(tables, trusts, ("24.0", "9,865,967", "class", B), ("18.9", None, "votes", None), names=list(names), group=True)
        row = holder(tables, "Brian Armstrong (4)", ("62.5", "25,639,618", "class", B), ("49.6", None, "votes", None))
        return tables, {"holders": [group] + [row] * own, "others": []}

    def test_a_groups_row_is_not_the_holders_who_has_one_of_their_own(self):
        rows, refused = sr.rows_of(*self._coinbase())
        assert _said(rows) == {("Brian Armstrong",): (62.5, "Class B", 49.6, None)}
        assert [r["rejected"] for r in refused] == ["a group's row beside the holder's own"]

    def test_nor_where_their_own_stands_in_the_next_table(self):
        tables, answer = self._coinbase()
        [first] = [t for t in tables if "Brian Armstrong (4)" in str(t["grid"])]
        head, trusts, own = first["grid"]
        directors = {**first, "t": first["t"] + 1, "grid": [head, own]}
        answer["holders"][1] = holder([directors], "Brian Armstrong (4)", ("62.5", "25,639,618", "class", B))
        rows, refused = sr.rows_of([{**first, "grid": [head, trusts]}, directors], answer)
        assert _said(rows) == {("Brian Armstrong",): (62.5, "Class B", None, None)} and len(refused) == 1

    @pytest.mark.parametrize("how", [{"own": False}, {"names": ("Brian Armstrong", "Independent Trustee")}])
    def test_a_group_without_a_row_for_each_of_its_names_stays(self, how):
        rows, refused = sr.rows_of(*self._coinbase(**how))
        assert rows[0]["stake_pct"] == 24.0 and rows[0]["group"] and not refused

    @staticmethod
    def _jasper(first="Common Stock", second="Common Stock", swapped=False):
        head = ["Name of Beneficial Owner", "Number of Shares", "Percent of Class"]
        now = [head, ["MCN HOLDCO LLC (1)", "2,690,849", "8.1%"], ["Patrick Crutcher (7)", "518,331", "1.6%"]]
        converted = [head, ["MCN HOLDCO LLC (1)", "35,956,719", "9.9%"], ["Patrick Crutcher (7)", "28,788,903", "8.0%"]]
        tables = sr.case_of(page(*((converted, now) if swapped else (now, converted)), before=f"{BEFORE} Common Stock, {A}, {B}."))
        small, large = (1, 0) if swapped else (0, 1)

        def row(table, number, name, security):
            at = f"T{table}R{number}C"
            return {"cell": at + "0", "names": [name], "group": False,
                    "percents": [{"cell": at + "2", "shares": at + "1", "of": "class", "security": security}]}
        return tables, {"holders": [row(small, 1, "MCN HOLDCO LLC", first), row(large, 2, "Patrick Crutcher", second)], "others": [f"T{small}R2C0"]}

    def test_the_second_table_of_the_same_shares_does_not_correct_the_first(self):
        """Jasper prints it again as if the preferred had been converted. Our own reader keeps the first row of a name, too."""
        for same in ("Common Stock", None):
            rows, refused = sr.rows_of(*self._jasper(same, same))
            assert _said(rows) == {("MCN HOLDCO LLC",): (8.1, None, None, None)}
            assert [r["rejected"] for r in refused] == ["under 5 % in the table before, of the same shares"]

    @pytest.mark.parametrize("how", [{"first": A, "second": B},      # a table for each class
                                     {"swapped": True}])             # the first table is the one that has the 8 %
    def test_a_holder_who_is_small_in_another_table_stays(self, how):
        rows, refused = sr.rows_of(*self._jasper(**how))
        assert (("Patrick Crutcher",) in _said(rows), refused) == (True, [])

    #: Constellation Brands 2026: nobody has a share of the Class 1, all have options on it, and a holder's options count in the percentage
    OPTIONS = [("287,428", "91.7%"), ("47,468", "64.7%"), ("5,613", "17.8%"), ("1,392", "5.1%"), ("3,725", "12.6%")]

    @staticmethod
    def _class_1(rows, of_class_a="21,250,000", apart=False):
        lines = [["Name of Beneficial Owner", "Class A Stock Total Shares", "Percent of Class A Stock", "Class 1 Stock Total Shares", "Percent of Class 1 Stock"],
                 ["A Family Example", of_class_a, "12.5%", "", ""]]
        lines += [[f"Officer {name} Example", "4,506", "*", *row] for name, row in zip("ABCDE", rows)]
        tables = sr.case_of(page(*((lines[:2], [lines[0], *lines[2:]]) if apart else (lines,))))
        family = holder(tables, "A Family Example", ("12.5%", of_class_a, "class", "Class A Stock"))
        return tables, {"holders": [family] + [holder(tables, r[0], (r[4], r[3], "class", "Class 1 Stock")) for r in lines[2:]], "others": []}

    def test_options_on_a_class_of_few_shares_are_no_stake(self):
        """The officers would have stood with 5 to 48 % of a class of 26,000 shares, beside 170 million of the other."""
        tables, answer = self._class_1(self.OPTIONS)
        assert not sr.rows_of(tables, answer)[1]
        assert _said(sr.second_reading({"rows": []}, tables, answer, MODEL)["rows"]) == {("A Family Example",): (12.5, "Class A", None, MODEL)}

    @pytest.mark.parametrize("how, stay", [
        # shares they have come to one total on every row: a few thousand can hold all votes
        ({"rows": [("13,000", "52.0%"), ("7,000", "28.0%"), ("3,000", "12.0%"), ("2,000", "8.0%")]}, "ABCD"),
        # beside a class of 20 million it is not that small, and only what does not fit is left out
        ({"rows": OPTIONS, "of_class_a": "2,500,000"}, "CDE"),
        # nor beside another table, which may count in thousands or be about another company
        ({"rows": OPTIONS, "apart": True}, "CDE")])
    def test_a_small_class_that_is_a_stake(self, how, stay):
        tables, answer = self._class_1(**how)
        rows = _said(sr.second_reading({"rows": []}, tables, answer, MODEL)["rows"])
        assert [names[0].split()[1] for names in rows] == ["Family", *stay]

    #: Lamar 2026: a line for each class in one cell
    LAMAR = [["Beneficial Owner", "Title of Class", "No. of Shares Owned", "Percent of Class"],
             ["A Founder Example", "Class A Class B (1)", "500,183 11,362,250", "* 78.79% (5)"],
             ["A Sister Example", "Class A Class B (1)", "147,978 10,000,000", "* 69.35% (11)"],
             ["A Brother Example", "Class A Class B (1)", "12,164 9,500,000", "* 65.88% (13)"],
             ["A Family Example, LLC", "Class B", "9,000,000", "62.41%"]]

    def test_the_count_of_the_percentages_line(self):
        tables = sr.case_of(page(self.LAMAR))
        holders = [holder(tables, r[0], (r[3], r[2], "class", "Class B")) for r in self.LAMAR[1:]]
        rows, refused = sr.rows_of(tables, {"holders": holders, "others": []})
        assert [(r["stake_pct"], r["unfit"]) for r in rows] == [(78.79, False), (69.35, False), (65.88, False), (62.41, False)] and not refused

    @pytest.mark.parametrize("shares, percent, count", [
        ("165,035 10,557,835", "* 73.22% (8)", 10557835), ("165,035 10,557,835", "5.10% 73.22%", 165035), ("6,085,591 (1)", "13.87%", 6085591),
        ("26,117,725 shares 3", "12.00%*", 26117725), ("1,160 533", "8.0%", 1160), ("165,035", "* 5.2%", 165035), ("350", "* 5.2%", 350),
        ("350 10,557,835", "* 73.22%", 10557835), ("350 10,557,835", "1.2% 73.22%", 350), ("165,035 (1) 10,557,835", "* 73.22%", 10557835)])
    def test_the_count_beside_a_percentage(self, shares, percent, count):
        tables = [{"t": 0, "before": "", "grid": [[(0, 1, "A Holder Example"), (1, 2, shares), (2, 3, percent)]]}]
        assert sr._shares({"cell": "T0R0C2", "shares": "T0R0C1"}, sr._Case(tables)) == count


class TestTwoReadings:
    def _read(self, html, answer, tables):
        return sr.second_reading(read_holder_table(html), tables, answer, MODEL)["rows"]

    def test_what_both_read_alike_stays_ours(self):
        tables, answer = strive()
        html = page(STRIVE[:5])
        ours = read_holder_table(html)
        tables = sr.case_of(html)
        answer["holders"] = answer["holders"][:1]
        assert sr.second_reading(ours, tables, answer, MODEL) == ours

    def test_the_votes_our_reader_missed(self):
        """90.3 % of the votes under "Total / Voting / Power" on three lines. The percentage does not fit the shares beside it, the
        founder's convertible ones being in both: it counts, since our own reader has the same."""
        tables, answer = echostar()
        ours = read_holder_table(page(ECHOSTAR))
        assert _said(ours["rows"])[("Charles W. Ergen",)][2] is None
        assert sr._unfit(answer["holders"], sr._Case(tables))
        rows = _said(sr.second_reading(ours, tables, answer, MODEL)["rows"])
        assert rows[("Charles W. Ergen",)] == (50.9, "Class A", 90.3, MODEL)
        assert rows[("BlackRock, Inc.",)] == (6.6, "Class A", None, None)

    def test_a_table_that_numbers_its_rows(self):
        """Our reader cuts the numbers, the model's cell has them: "1 The Vanguard Group (1)" (Ovintiv). The row keeps the name it has."""
        numbered = ECHOSTAR[:5] + [[f"{n} {row[0]}", *row[1:]] for n, row in enumerate(ECHOSTAR[5:9], 1)]
        tables = sr.case_of(page(numbered))
        answer = {"holders": [holder(tables, "1 Charles W. Ergen (4), (5)", ("50.9%", "148,681,347", "class", A), ("90.3%", "148,681,347", "votes", None),
                                     names=["Charles W. Ergen"])], "others": []}
        ours = read_holder_table(page(numbered))
        rows = sr.second_reading(ours, tables, answer, MODEL)["rows"]
        assert [r["name"] for r in rows] == [r["name"] for r in ours["rows"]] == ["Charles W. Ergen", "State Street Corporation", "BlackRock, Inc.", "Vanguard Capital Management LLC"]
        assert _said(rows)[("Charles W. Ergen",)] == (50.9, "Class A", 90.3, MODEL)

    def test_a_name_our_reader_cut_short(self):
        tables, answer = strive()
        ours = read_holder_table(page(STRIVE))
        rows = sr.second_reading(ours, tables, answer, MODEL)["rows"]
        assert _said(rows)[("Ramaswamy 2021 Irrevocable Trust",)] == (14.36, "Class B", None, MODEL)
        assert ("Ramaswamy",) not in _said(rows) and len(rows) == len(ours["rows"])
        # the row's own name stays: the footnotes' answers call it by that
        assert [r["name"] for r in rows] == [r["name"] for r in ours["rows"]]

    def test_a_holder_our_reader_has_not(self):
        tables, answer = echostar()
        ours = read_holder_table(page(ECHOSTAR))
        ours["rows"] = [r for r in ours["rows"] if r["names"] != ["BlackRock, Inc."]]
        assert _said(sr.second_reading(ours, tables, answer, MODEL)["rows"])[("BlackRock, Inc.",)] == (6.6, "Class A", None, MODEL)

    def test_a_holder_the_model_has_not_stays(self):
        tables, answer = echostar()
        ours = read_holder_table(page(ECHOSTAR))
        nothing = {"holders": [], "others": []}
        assert sr.second_reading(ours, tables, nothing, MODEL) == ours

    def test_a_refused_reading_changes_nothing(self):
        tables, answer = echostar()
        ours = read_holder_table(page(ECHOSTAR))
        for h in answer["holders"]:
            h["names"] = ["Somebody Else, Inc."]
        assert sr.second_reading(ours, tables, answer, MODEL) == ours

    def test_a_percentage_that_does_not_fit_its_shares_is_not_ours_to_take(self):
        """Four rows of one class: shares / percentage is the same total on each. One that is not, and not as our reader has it, was
        read off the wrong column."""
        rows = [["Name of beneficial owner", "Shares", "Percent of class", "2025 votes in favor (%)"],
                ["BlackRock, Inc.", "10,000", "10.0%", "31.0%"], ["FMR LLC", "9,000", "9.0%", "5.5%"],
                ["State Street Corporation", "8,000", "8.0%", "7.7%"], ["Wellington Management Group LLP", "7,000", "7.0%", "6.6%"]]
        html = page(rows)
        tables = sr.case_of(html)
        answer = {"holders": [holder(tables, name, (p, n, "class", None)) for name, n, p in (
            ("BlackRock, Inc.", "10,000", "31.0%"), ("FMR LLC", "9,000", "9.0%"),
            ("State Street Corporation", "8,000", "8.0%"), ("Wellington Management Group LLP", "7,000", "7.0%"))], "others": []}
        assert _said(self._read(html, answer, tables))[("BlackRock, Inc.",)] == (10.0, None, None, None)
        ours = {"rows": []}
        assert ("BlackRock, Inc.",) not in _said(sr.second_reading(ours, tables, answer, MODEL)["rows"])

    def test_who_holds_less_than_five_percent_is_our_readers_business(self):
        tables, answer = strive()
        answer["holders"].append(holder(tables, "A Director Example (1)", ("3.80%", "375,264", "class", "Class B"), names=["A Director"]))
        ours = read_holder_table(page(STRIVE))
        rows = sr.second_reading(ours, tables, answer, MODEL)["rows"]
        assert ("A Director Example",) in _said(rows) and ("A Director",) not in _said(rows)

    def test_a_class_the_model_does_not_name_is_no_difference(self):
        tables, answer = strive()
        answer["holders"] = answer["holders"][:1]
        answer["holders"][0]["percents"][0]["security"] = None
        ours = read_holder_table(page(STRIVE))
        assert sr.second_reading(ours, tables, answer, MODEL) == ours

    @pytest.mark.parametrize("cell, names, read_by", [
        ("Morgan Stanley Morgan Stanley Smith Barney LLC 1585 Broadway New York, NY 10036",
         ["Morgan Stanley", "Morgan Stanley Smith Barney LLC"], MODEL),
        # First Citizens 2026, an adviser and its general partner: our reader cuts it itself (findings item 466)
        ("Harris Associates LP Harris Associates, Inc. 111 S. Wacker Drive, Chicago, IL 60606",
         ["Harris Associates LP", "Harris Associates, Inc."], None)])
    def test_two_holders_in_one_cell_take_the_place_of_the_one_our_reader_made_of_them(self, cell, names, read_by):
        html = page([["Name and address of beneficial owner", "Shares", "Percentage of class"], [cell, "917,000", "8.58%"]])
        tables = sr.case_of(html)
        answer = {"holders": [holder(tables, cell, ("8.58%", "917,000", "class", None), names=names)], "others": []}
        [row] = self._read(html, answer, tables)
        assert (row["names"], row["stake_pct"], row.get("read_by_model")) == (names, 8.58, read_by)

    def test_the_tables_day_and_the_rest_stay(self):
        tables, answer = echostar()
        ours = {**read_holder_table(page(ECHOSTAR)), "as_of": "2026-03-02"}
        after = sr.second_reading(ours, tables, answer, MODEL)
        assert {k: v for k, v in after.items() if k != "rows"} == {k: v for k, v in ours.items() if k != "rows"}


def _record(answers=(), tables=None):
    return {"v": sr.RECORD_VERSION, "url": URL, "form": "DEF 14A", "filed": "2026-03-20", "cik": "1415404", "company": "EchoStar Corporation",
            "tables": tables or sr.case_of(page(ECHOSTAR)), "answers": list(answers)}


def _answer(model=MODEL, at="2026-12-29T12:00:00+00:00", prompt=None, **over):
    return {"model": model, "prompt": sr.PROMPT_VERSION if prompt is None else prompt, "asked_at": at, "batch": "msgbatch_1",
            "input_tokens": 900, "output_tokens": 100, **{k: v for k, v in echostar()[1].items()}, **over}


class TestTheAnswerInForce:
    def test_the_record_lies_beside_the_footnotes_by_filing(self, bucket):
        assert sr.SHELF.key_for(URL) == "footnotes/tables/0001415404/000110465926012345.json"
        assert sr.SHELF.key_for("https://www.sec.gov/cgi-bin/browse-edgar") is None
        record = _record([_answer()])
        assert sr.SHELF.save(record) and list(bucket) == [sr.SHELF.key_for(URL)]
        assert sr.in_force({"url": URL})["answer"] == record["answers"][0]

    def test_a_stored_answer_reads_like_a_fresh_one(self, bucket):
        """JSON knows no tuples: the cells come back as lists."""
        record = _record([_answer()])
        ours = read_holder_table(page(ECHOSTAR))
        sr.SHELF.save(record)
        assert sr.read(ours, sr.in_force({"url": URL})) == sr.second_reading(ours, record["tables"], record["answers"][0], MODEL)

    @pytest.mark.parametrize("answers", [
        [], [_answer(model="claude-opus-5-5")], [_answer(model="claude-sonnet-5-6")], [_answer(prompt=sr.PROMPT_VERSION + 1)],
        [{"model": MODEL, "prompt": sr.PROMPT_VERSION, "asked_at": "2026-12-29", "no_answer": "no answer (stop_reason max_tokens)"}]])
    def test_nobody_qualified_has_answered(self, bucket, answers):
        sr.SHELF.save(_record(answers))
        assert sr.in_force({"url": URL}) is None

    def test_the_most_capable_model_then_the_newest(self):
        answers = [_answer(at="2026-12-29"), _answer(at="2026-12-30"), _answer(model="claude-fable-5-2", at="2026-12-28")]
        assert sr.SHELF.answer_for(_record(answers)) is answers[2]
        assert sr.SHELF.answer_for(_record(answers[:2])) is answers[1]

    def test_a_record_of_another_shape_is_not_read(self):
        assert sr.SHELF.answer_for({**_record([_answer()]), "v": sr.RECORD_VERSION + 1}) is None

    def test_a_bucket_that_fails_leaves_our_own_reading(self, monkeypatch):
        def fails(key):
            raise OSError("no route")
        monkeypatch.setattr(objectstore, "get", fails)
        ours = read_holder_table(page(ECHOSTAR))
        assert sr.in_force({"url": URL}) is None
        assert sr.read(ours, None) is ours

    def test_a_record_nobody_can_read_leaves_our_own_reading(self, bucket):
        ours = read_holder_table(page(ECHOSTAR))
        broken = {**_record(), "tables": [{"t": 0}], "answer": _answer()}
        assert sr.read(ours, broken) is ours


class TestTheNamesForTheRuleThatEndsAHolding:
    def test_large_and_small_and_without_a_percentage(self):
        rows = sr.named({**_record(), "answer": _answer()})
        assert [r["name"] for r in rows] == ["Charles W. Ergen", "State Street Corporation", "BlackRock, Inc.",
                                             "Vanguard Capital Management LLC", "A Director Example"]
        assert all(r["percents"] == [] for r in rows)
        assert [r["name"] for r in rows if not r.get("of_five")] == ["A Director Example"]

    def test_a_name_that_is_not_in_its_cell_saves_nobody(self):
        answer = copy.deepcopy(_answer())
        answer["holders"][0]["names"] = ["Somebody Else, Inc."]
        assert "Somebody Else, Inc." not in [r["name"] for r in sr.named({**_record(), "answer": answer})]

    def test_no_answer_no_names(self):
        assert sr.named(None) == []


class Model(BatchDoor):
    reader, prompt, schema, reply = "tables", sr.PROMPT, sr.TableAnswer, echostar()[1]


def _url(cik):
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/000110465926012345/proxy.htm"


@pytest.fixture
def graph(monkeypatch, bucket):
    """Three companies the table pass reads; the third is a registered fund."""
    from app.scraper import proxy_statement, sec_client, table_pass
    monkeypatch.setattr(table_pass, "_table_issuers", lambda limit=None: [("e1", "11", "First Example"), ("e2", "22", "Second Example"), ("e3", "33", "A Fund")])
    monkeypatch.setattr(table_pass, "is_registered_fund", lambda subs: subs == "33")
    monkeypatch.setattr(sec_client, "_submissions", lambda cik: cik)
    monkeypatch.setattr(proxy_statement, "latest_table", lambda subs: ({"url": _url(subs), "form": "DEF 14A", "date": "2026-03-20"}, page(ECHOSTAR)))
    monkeypatch.setattr(model_run.time, "sleep", lambda seconds: None)
    return bucket


def _stored(bucket, cik):
    return json.loads(bucket[sr.SHELF.key_for(_url(cik))])


class TestAsking:
    def test_every_table_the_pass_reads_is_asked_about_once(self, graph, monkeypatch):
        model = Model(monkeypatch)
        out = ask.read_tables()
        assert [list(b["cases"].values()) for b in model.batches] == [[_url(11), _url(22)]]
        assert (out["tables"], out["to_ask"], out["answered"], out["stopped"]) == (2, 2, 2, None)
        assert (out["input_tokens"], out["output_tokens"]) == (1800, 200)
        [answer] = _stored(graph, 11)["answers"]
        assert (answer["model"], answer["served_by"], answer["prompt"], answer["batch"]) == (MODEL, MODEL, sr.PROMPT_VERSION, "msgbatch_1")
        assert answer["holders"] == echostar()[1]["holders"] and model.closed == ["msgbatch_1"]
        assert out["lines"][0] == ("First Example: Charles W. Ergen: 50.9 % of Class A  →  Charles W. Ergen: 50.9 % of Class A, 90.3 % of the votes")
        # and the next run has nobody to ask, but says again what the answers change
        again = ask.read_tables()
        assert (again["to_ask"], len(model.batches), again["lines"]) == (0, 1, out["lines"])

    def test_a_dry_run_asks_nobody_and_keeps_nothing(self, graph, monkeypatch):
        model = Model(monkeypatch)
        out = ask.read_tables(dry_run=True)
        assert (out["to_ask"], out["answered"], model.batches, graph) == (2, 0, [], {})
        text = sr.as_text("First Example", sr.case_of(page(ECHOSTAR)))
        assert out["worst_case"] == pytest.approx(2 * footnote_model.worst_case(text, sr.PROMPT, 4000), abs=2)

    def test_the_batch_an_earlier_run_left_is_fetched_first(self, graph, monkeypatch):
        model = Model(monkeypatch)
        model.looks = 1
        first = ask.read_tables(wait=0)
        assert "still on its way" in first["stopped"] and not _stored(graph, 11)["answers"] and not model.closed
        # a dry run says so and leaves it where it is
        assert ask.read_tables(dry_run=True)["waiting"] == 1 and not _stored(graph, 11)["answers"] and not model.closed
        second = ask.read_tables()
        assert (second["answered"], second["to_ask"], len(model.batches), model.closed) == (2, 0, 1, ["msgbatch_1"])

    def test_a_proxy_without_a_table_to_send_is_not_asked_about(self, graph, monkeypatch):
        from app.scraper import proxy_statement
        monkeypatch.setattr(proxy_statement, "latest_table", lambda subs: ({"url": _url(subs), "form": "DEF 14A", "date": "2026-03-20"}, "<p>As text.</p>"))
        model = Model(monkeypatch)
        out = ask.read_tables()
        assert (out["tables"], out["to_ask"], model.batches) == (2, 0, [])

    def test_it_waits_for_the_answers(self, graph, monkeypatch):
        model = Model(monkeypatch)
        model.looks = 3
        assert ask.read_tables()["answered"] == 2

    def test_what_does_not_fit_one_batch_goes_with_the_next(self, graph, monkeypatch):
        model = Model(monkeypatch, room=1)
        assert ask.read_tables()["answered"] == 2
        assert [list(b["cases"].values()) for b in model.batches] == [[_url(11)], [_url(22)]]

    def test_a_token_limit_stops_it_with_what_was_answered_kept(self, graph, monkeypatch):
        model = Model(monkeypatch, room=1)
        send = model.send

        def once(*args, **kwargs):
            if model.batches:
                raise footnote_model.OverBudget("the token limit per run would be passed")
            return send(*args, **kwargs)
        monkeypatch.setattr(footnote_model, "send", once)
        out = ask.read_tables()
        assert (out["answered"], out["stopped"]) == (1, "the token limit per run would be passed")
        assert len(_stored(graph, 11)["answers"]) == 1

    def test_an_answer_that_is_none_is_kept_and_not_bought_twice(self, graph, monkeypatch):
        model = Model(monkeypatch)
        model.replies = {_url(11): footnote_model.NoAnswer("no answer (stop_reason max_tokens)", MODEL, 900, 4000)}
        out = ask.read_tables()
        assert (out["answered"], out["no_answer"], out["output_tokens"]) == (1, 1, 4100)
        assert _stored(graph, 11)["answers"][0]["no_answer"] == "no answer (stop_reason max_tokens)"
        assert ask.read_tables()["to_ask"] == 0
        assert ask.read_tables(again=True)["to_ask"] == 2

    def test_a_case_the_api_did_not_reach_is_asked_by_the_next_run(self, graph, monkeypatch):
        model = Model(monkeypatch)
        model.replies = {_url(11): None}
        out = ask.read_tables()
        assert (out["answered"], out["unanswered"], len(model.batches)) == (1, 1, 1)
        model.replies = {}
        assert ask.read_tables()["to_ask"] == 1

    def test_answers_that_could_not_be_kept_are_fetched_again_and_kept_once(self, graph, monkeypatch):
        model = Model(monkeypatch)
        save, left = sr.SHELF.save, [3]              # the two records before asking, and one answer

        def some(record):
            left[0] -= 1
            return left[0] >= 0 and save(record)
        monkeypatch.setattr(sr.SHELF, "save", some)
        out = ask.read_tables()
        assert "could not be kept" in out["stopped"] and not model.closed
        monkeypatch.setattr(sr.SHELF, "save", save)
        assert ask.read_tables()["answered"] == 1
        assert [len(_stored(graph, c)["answers"]) for c in (11, 22)] == [1, 1] and model.closed == ["msgbatch_1"]

    def test_a_record_that_cannot_be_kept_sends_nothing(self, graph, monkeypatch):
        model = Model(monkeypatch)
        monkeypatch.setattr(sr.SHELF, "save", lambda record: False)
        assert "could not be kept" in ask.read_tables()["stopped"] and not model.batches

    @pytest.mark.parametrize("which", ["second", "e2"])
    def test_one_company(self, graph, monkeypatch, which):
        model = Model(monkeypatch)
        assert ask.read_tables(company=which)["to_ask"] == 1
        assert list(model.batches[0]["cases"].values()) == [_url(22)]

    def test_a_trial_run_of_the_first_tables(self, graph, monkeypatch):
        model = Model(monkeypatch)
        assert ask.read_tables(limit=1)["to_ask"] == 1 and list(model.batches[0]["cases"].values()) == [_url(11)]

    def test_a_model_below_the_minimum_is_not_asked(self, graph, monkeypatch):
        model = Model(monkeypatch)
        assert "below the minimum" in ask.read_tables(model="claude-sonnet-5-6")["stopped"] and not model.batches

    def test_a_filing_that_cannot_be_read_is_named_and_the_rest_goes_on(self, graph, monkeypatch):
        from app.scraper import sec_client
        Model(monkeypatch)

        def submissions(cik):
            if cik == "11":
                raise OSError("no route")
            return cik
        monkeypatch.setattr(sec_client, "_submissions", submissions)
        out = ask.read_tables()
        assert out["answered"] == 1 and "First Example: the filing could not be read (no route)" in out["lines"]

    def test_the_answers_shape_is_the_one_the_readers_code_expects(self):
        tables, answer = echostar()
        assert sr.TableAnswer.model_validate(answer).model_dump() == answer
        assert proxy_footnotes.meets_minimum(sr.MIN_MODEL, sr.MIN_MODEL)
