"""An ownership table whose heading does not say what it is (findings item 384):
nothing over the names, no word of ownership, a votes column that does not say
"power" — and the tables that must stay out. The fixtures are cut from the real
proxies: the heading and some of the rows, layout attributes dropped."""
from pathlib import Path

import pytest

from app.scraper import proxy_statement as ps
from app.scraper.proxy_statement import holder_stake, read_holder_rows, read_holder_table, read_ownership_tables

FIXTURES = Path(__file__).parent / "fixtures" / "proxy_table"


def _text(name: str) -> str:
    return (FIXTURES / name).read_text()


def _stakes(html: str) -> dict:
    return {r["name"]: (r["stake_pct"], r["share_class"], r["voting_power_pct"]) for r in read_holder_table(html)["rows"]}


def _table(*rows: list) -> str:
    """Rows of cells; a cell is its text, or (text, colspan)."""
    def cell(c) -> str:
        text, span = c if isinstance(c, tuple) else (c, 1)
        return f"<td colspan='{span}'>{text}</td>"
    return "<html><body><table>" + "".join("<tr>" + "".join(map(cell, r)) + "</tr>" for r in rows) + "</table></body></html>"


# ── the real tables ─────────────────────────────────────────────────────────

def test_ralph_lauren_is_in_his_own_companys_table():
    """Nothing stands over the names and nothing says "beneficial": the reader
    gave the table up, and the holder of 85.5 % of the votes was in no graph."""
    html = _text("ralph_lauren_def14a_2026.html")
    assert _stakes(html) == {"Ralph Lauren": (100.0, "Class B", 85.5),
                             "Vanguard Portfolio Management LLC": (5.2, "Class A", None),
                             "Vanguard Capital Management LLC": (6.1, "Class A", None),
                             "BlackRock, Inc.": (6.3, "Class A", None)}
    assert {"Ralph Lauren", "Patrice Louvet", "David Lauren"} <= {r["name"] for r in read_holder_rows(html)}


def test_the_voting_power_reader_reads_ralph_laurens_table_too():
    read = read_ownership_tables(_text("ralph_lauren_def14a_2026.html"))
    assert read["owners"] == [{"name": "Ralph Lauren", "voting_power_pct": 85.5, "below_one_percent": False}]
    assert read["basis"] == ["voting power: read by its rows"]


def test_the_voting_power_reader_reads_a_table_without_a_word_of_ownership():
    """… of a company with one voting class: Citizens Financial's percents are its votes."""
    read = read_ownership_tables(_text("citizens_financial_def14a_2026.html"))
    assert {o["name"]: o["voting_power_pct"] for o in read["owners"]}["BlackRock, Inc."] == 8.9
    # … and with a second class anywhere in the filing they are nobody's votes
    two = _text("citizens_financial_def14a_2026.html").replace("<table>", "<p>Class B common stock</p><table>")
    assert read_ownership_tables(two)["owners"] == []


def test_a_section_line_over_the_names_is_no_heading():
    """Cloudflare: "Named Executive Officers and Directors:" stands where
    "Name" would, and the votes are headed "Total Voting %†"."""
    assert _stakes(_text("cloudflare_def14a_2026.html")) == {
        "Matthew Prince": (75.7, "Class B", 39.0), "Michelle Zatlyn": (25.5, "Class B", 13.4),
        "Capital World Investors": (11.4, "Class A", 5.5), "BlackRock, Inc.": (5.2, "Class A", 2.5)}


def test_one_percent_heading_over_a_column_per_class():
    """News Corp: "Percent of Class" spans the non-voting Class A and the
    voting Class B — read as one column, "8.9% 5.2 %" stated nothing."""
    html = _text("news_corp_def14a_2026.html")
    stakes = {n.split(",")[0].split("(")[0].strip()[:28]: s for n, s in _stakes(html).items()}
    # … and only the Class B votes, so its percent is the share of the votes (findings item 378)
    assert stakes == {"Independent Franchise Partne": (8.9, "Class A", 5.2), "LGC Holdco": (34.8, "Class B", 34.8),
                      "SOF Ltd": (5.4, "Class B", 5.4), "Lachlan K. Murdoch": (34.8, "Class B", 34.8)}
    assert read_holder_table(html)["voting_class"] == "Class B"
    # the table lists who holds the voting stock: it owes nobody a list of the Class A holders
    assert {tuple(r["no_vote"]) for r in read_holder_rows(html)} == {("Class A",)}


def test_the_founders_a_half_read_proxy_no_longer_named():
    """Cardinal Infrastructure: the investors' table says "beneficially owned", the directors' has "Class A
    Shares Held | Number | Percentage" over its figures. Only the first was read, so the table "no longer
    named" the three founders and their holdings of 45, 29 and 29 % were ended (as Edward W. Stack's of
    Dick's was, 45.94 % of the votes)."""
    from app.scraper.table_pass import named_in_table
    html = _text("cardinal_infrastructure_def14a_2026.html")
    names = [r["name"] for r in read_holder_rows(html)]
    assert {"FMR LLC", "Schonfeld Strategic Advisors LLC", "Jeremy Spivey", "Mike Rowe", "Erik West"} <= set(names)
    for filed_as in ("Jeremy Simmons Spivey", "Michael Bruce Rowe, Jr.", "Erik Daniel West"):
        assert named_in_table([filed_as], names)
    stakes = _stakes(html)
    assert (stakes["Jeremy Spivey"], stakes["Erik West"]) == ((44.4, "Class A", 28.5), (28.6, "Class A", 14.3))
@pytest.mark.parametrize("headings, alone", [
    (["Non-Voting Class A Common Stock", "Voting Class B Common Stock"], "Voting Class B Common Stock"),
    (["Class A Non-Voting Shares %", "Class B Shares %"], "Class B Shares %"),
    # a second class that votes, a preferred that may, or no word of it at all
    (["Class A Common Stock", "Class B Common Stock", "Class C Non-Voting Common Stock"], None),
    (["Voting Common Stock", "Non-Voting Common Stock", "Series A Preferred Stock"], None),
    (["Class A Common Stock", "Class B Common Stock"], None), (["Non-Voting Class A Common Stock"], None), ([], None),
    # a column of no class, or of the votes, is no class
    (["Non-Voting Class A Common Stock", "Class B Common Stock", "Total Ownership %"], "Class B Common Stock"),
    (["Non-Voting Class A Common Stock", "Class B Common Stock", "Percent of Total Voting Power"], "Class B Common Stock"),
])
def test_the_one_class_that_votes(headings, alone):
    """Findings item 378: where every other class is called non-voting."""
    assert ps._only_voting_class(headings) == alone


def test_a_column_of_the_votes_beats_the_only_voting_class():
    columns = [("Class B Common Stock", 100.0), ("% of Total Voting Power", 85.5)]
    assert holder_stake(columns, only_vote="Class B Common Stock")["voting_power_pct"] == 85.5
    assert holder_stake(columns[:1], only_vote="Class B Common Stock")["voting_power_pct"] == 100.0
    assert holder_stake([("Non-Voting Class A Common Stock", 8.4)], only_vote="Class B Common Stock")["voting_power_pct"] is None


def test_the_voting_reader_takes_the_only_voting_class():
    """`read_ownership_tables`: News Corp states no voting power, and had no owner in it."""
    read = read_ownership_tables(_text("news_corp_def14a_2026.html"))
    assert read["basis"] == ["voting power: read by its rows"]
    assert {o["name"].split(",")[0].split("(")[0].strip(): o["voting_power_pct"] for o in read["owners"]} == {
        "Independent Franchise Partners": 5.2, "LGC Holdco": 34.8, "SOF Ltd": 5.4, "Lachlan K. Murdoch": 34.8}


def test_a_table_that_says_nothing_of_the_votes_leaves_no_class_out():
    html = _text("cloudflare_def14a_2026.html")
    assert not any("no_vote" in r for r in read_holder_rows(html))
    assert read_holder_table(html)["voting_class"] is None


def test_name_and_address_alone_over_names_on_a_line_of_their_own():
    """Hurco: the heading is "Name and Address", the holder's name stands above
    its address, and the percent column has no heading at all."""
    assert _stakes(_text("hurco_def14a_2026.html")) == {
        "Brandes Investment Partners, L.P.": (7.4, None, None), "Acuitas Investments, LLC": (6.4, None, None),
        "Dimensional Fund Advisors LP": (6.0, None, None), "Carl K. Oppenheimer": (6.0, None, None)}


def test_a_table_without_any_heading_is_known_by_its_holders():
    """Roper: the table begins with its first holder; "11.6" and "%" are two cells."""
    assert _stakes(_text("roper_def14a_2026.html")) == {
        "The Vanguard Group": (11.6, None, None), "BlackRock, Inc.": (9.0, None, None),
        "Windacre Partnership LLC": (6.9, None, None)}


def test_a_heading_in_small_capitals():
    """Wendy's: "N AME AND A DDRESS OF B ENEFICIAL O WNER"."""
    assert _stakes(_text("wendys_def14a_2026.html")) == {
        "Nelson Peltz": (16.2, None, None), "Peter W. May": (16.1, None, None),
        "BlackRock, Inc.": (12.1, None, None), "The Vanguard Group": (9.8, None, None)}


def test_the_percent_in_brackets_in_the_counts_own_cell():
    """Graham Holdings: "538,694 (55.9%)" under "Shares (%)", a column per class."""
    stakes = {n.split(" (")[0]: s for n, s in _stakes(_text("graham_holdings_def14a_2026.html")).items()}
    assert stakes == {"Donald E. Graham": (55.9, "Class A", None), "Laura G. O’Shaughnessy": (42.5, "Class A", None),
                      "Daniel L. Mosley": (90.8, "Class A", None), "BlackRock, Inc.": (11.7, "Class B", None),
                      "The Vanguard Group": (10.09, "Class B", None)}


def test_a_footnotes_mark_in_the_heading_is_no_figure():
    """TWFG: "Name of Beneficial Owner | Number | % (1)" was taken for the first holder's row."""
    assert _stakes(_text("twfg_def14a_2026.html")) == {'Richard F. ("Gordy") Bunch III': (100.0, "Class C", 94.2)}


def test_a_column_of_all_shares_is_of_no_class():
    """ThredUp: "Class A | Class B | Total Voting %† | Total Ownership%" — with
    the class left of it, BlackRock's 7.1 % of Class A stood as Class B."""
    stakes = {n.split("affiliated with ")[-1][:14]: s for n, s in _stakes(_text("thredup_def14a_2026.html")).items()}
    assert stakes["BlackRock, Inc"] == (7.1, "Class A", 2.4)
    assert stakes["Capital World "] == (8.0, "Class A", 2.8)
    assert stakes["James Reinhart"] == (25.1, "Class B", 17.6)


def test_voting_and_non_voting_common_stock_are_two_securities():
    """Prelude: Baker Bros. holds 15.8 % of the voting and 48.7 % of the
    non-voting common stock — not 48.7 % of the company."""
    stakes = _stakes(_text("prelude_def14a_2026.html"))
    # the votes are the voting stock's alone (findings item 378)
    assert stakes["Baker Bros. Advisors LP and Affiliates"] == (48.7, "Non-Voting Common Stock", 15.8)
    assert stakes["Krishna Vaddi"] == (10.0, "Voting Common Stock", 10.0)


def test_a_heading_without_a_word_of_ownership():
    """Citizens Financial: "Name | Total | %"."""
    assert _stakes(_text("citizens_financial_def14a_2026.html")) == {
        "The Vanguard Group, Inc.": (11.6, None, None), "BlackRock, Inc.": (8.9, None, None),
        "Capital World Investors": (7.8, None, None), "State Street Corporation": (6.1, None, None),
        "Invesco Ltd.": (5.6, None, None)}


def test_empty_rows_do_not_count_as_heading():
    """Hut 8 spaces its five heading lines with a dozen empty rows."""
    assert _stakes(_text("hut_8_def14a_2026.html")) == {
        "Michael Ho": (5.6, None, None), "BlackRock, Inc.": (6.0, None, None),
        "Coatue Management, L.L.C.": (7.5, None, None)}


def test_percent_of_votes_is_the_votes():
    """Expedia: "Percent (%) of Votes (All Classes)" beside a column per class."""
    assert _stakes(_text("expedia_def14a_2026.html")) == {
        "The Vanguard Group": (13.3, "Common Stock", 9.0), "BlackRock, Inc.": (8.7, "Common Stock", 5.9),
        "Barry Diller": (100.0, "Class B", 32.6)}


# ── what must stay out ──────────────────────────────────────────────────────

@pytest.mark.parametrize("name", [
    "sensata_guidelines_def14a.html",                   # "% Shareholding Guideline Achieved"
    "access_national_requirement_def14a.html",          # "Ownership" over "Value vs. Requirement": 76 of 100 for a director
    "monte_rosa_purchases_def14a_2026.html",            # "Greater than Five Percent Holders | … | Aggregate Purchase Price"
])
def test_a_table_beside_the_ownership_table_is_none(name):
    html = _text(name)
    assert _stakes(html) == {} and read_holder_rows(html) == []


_COUNTED = (["Alpha Growth Fund", "1,000,000", "12.5%"], ["Beta Income Fund", "600,000", "7.5%"])


def test_counts_and_percents_alone_are_no_ownership_table():
    assert _stakes(_table(["", "Units", "Percent"], *_COUNTED)) == {}
    assert _stakes(_table(["Name", "Units", "Percent"], *_COUNTED)) == {}


def test_one_large_manager_is_no_sign_two_are():
    one = [["BlackRock, Inc.", "1,000,000", "12.5%"], ["Beta Income Fund", "600,000", "7.5%"]]
    assert _stakes(_table(["", "Units", "Percent"], *one)) == {}
    # one manager twice is one
    assert _stakes(_table(["", "Units", "Percent"], *one, ["Black Rock Fund Advisors", "600,000", "7.5%"])) == {}
    assert set(_stakes(_table(["", "Units", "Percent"], *one, ["FMR LLC", "600,000", "7.5%"]))) == {
        "BlackRock, Inc.", "Beta Income Fund", "FMR LLC"}


@pytest.mark.parametrize("sign", [
    ["5% Stockholders:"], ["Beneficial Owners of 5% or More"], ["Stockholders Owning More Than Five Percent"],
    ["Principal Stockholders"],
    ["All directors and executive officers as a group (9 persons)", "700,000", "8.8%"],
])
def test_a_line_only_an_ownership_table_has_is_a_sign(sign):
    assert _stakes(_table(["", "Units", "Percent"], sign, *_COUNTED)) == {
        "Alpha Growth Fund": (12.5, None, None), "Beta Income Fund": (7.5, None, None)}


@pytest.mark.parametrize("heading", [
    ["", "Units Beneficially Owned", "Percent"], ["", "Units", "Percent of Votes"], ["Name & Address", "Units", "Percent"],
])
def test_beneficial_the_votes_or_an_address_is_a_sign(heading):
    assert set(_stakes(_table(heading, *_COUNTED))) == {"Alpha Growth Fund", "Beta Income Fund"}


def test_owned_alone_is_none():
    # findings item 334's guard: a table of a plan's grants says "owned" too
    assert _stakes(_table(["", "Units Owned", "Percent Vested"], *_COUNTED)) == {}


def test_without_a_share_count_or_without_a_percent_it_is_none():
    assert _stakes(_table(["", "Role", "Percent"], ["5% Stockholders:"], ["Alpha LLC", "Agent", "12.5%"], ["Beta LLC", "Agent", "7.5%"])) == {}
    assert _stakes(_table(["", "Units", "Value"], ["5% Stockholders:"], ["Alpha LLC", "1,000,000", "12.5"], ["Beta LLC", "600,000", "7.5"])) == {}


# ── where the names stand ───────────────────────────────────────────────────

def test_a_column_that_names_the_security_is_not_the_names_column():
    """interclick: "Common Stock | Gerald Unterman … | 2,128,250 | 8.6 %" under no heading."""
    html = _table(["5% Shareholders:"], ["Common Stock", "Gerald Unterman", "2,128,250", "8.6 %"],
                  ["Common Stock", "Penn Capital Management", "1,680,000", "6.8 %"])
    assert _stakes(html) == {"Gerald Unterman": (8.6, None, None), "Penn Capital Management": (6.8, None, None)}


def test_a_companys_only_large_holder_is_read():
    assert _stakes(_table(["", "Shares Beneficially Owned", "Percent"], ["Alpha LLC", "1,000,000", "12.5%"])) == {
        "Alpha LLC": (12.5, None, None)}


def test_a_section_line_does_not_move_the_names_column():
    """Logitech: the names stand right of an empty column and so does the line over them — taken
    for the first heading, it left the empty column as the one of the names."""
    html = _table(["", "", "Number of Shares Owned", "Percentage of Shares Outstanding"], ["", "5% Shareholders:", "", ""],
                  ["", "BlackRock, Inc.", "9,777,832", "6.8"], ["", "UBS Asset Management (Americas), Inc.", "10,968,407", "7.6"])
    assert _stakes(html) == {"BlackRock, Inc.": (6.8, None, None), "UBS Asset Management (Americas), Inc.": (7.6, None, None)}


def test_the_plural_heads_the_names_the_tables_title_does_not():
    plural = _table(["Names and Addresses of Beneficial Owners", "Shares", "Percent of Class"], *_COUNTED)
    title = _table([("Security Ownership of Certain Beneficial Owners", 3)], ["", "Shares", "Percent of Class"], *_COUNTED)
    for html in (plural, title):
        assert _stakes(html) == {"Alpha Growth Fund": (12.5, None, None), "Beta Income Fund": (7.5, None, None)}


def test_a_first_holder_named_above_its_figures_under_no_names_heading():
    html = _table(["", "Shares", "Percent of Class"], ["BlackRock, Inc."], ["50 Hudson Yards", "1,000,000", "12.5%"],
                  ["FMR LLC"], ["245 Summer Street", "600,000", "7.5%"])
    assert _stakes(html) == {"BlackRock, Inc.": (12.5, None, None), "FMR LLC": (7.5, None, None)}


def test_a_class_on_a_line_of_its_own_still_names_the_class():
    """EchoStar: "Class A Common Stock:" over its holders is no section line."""
    html = _table(["Name", "Ownership", "Percentage"], ["Class A Common Stock:"],
                  ["Charles W. Ergen", "148,681,347", "50.9%"], ["Cantey M. Ergen", "147,197,377", "50.6%"])
    assert _stakes(html) == {"Charles W. Ergen": (50.9, "Class A", None), "Cantey M. Ergen": (50.6, "Class A", None)}


def test_a_heading_longer_than_twelve_filled_rows_is_no_heading():
    rows = [[f"line {i}"] for i in range(12)]
    assert _stakes(_table(*rows, ["Name", "Shares Beneficially Owned", "Percent"], *_COUNTED)) == {}


# ── headings, word by word ──────────────────────────────────────────────────

@pytest.mark.parametrize("heading", [
    "Total Voting %†", "Total Voting †%", "Voting %", "Voting % of Total Outstanding Capital Stock",
    "Percent (%) of Votes (All Classes)", "% of Total Vote**", "Beneficial Ownership Percentage of Total Votes (2)",
    "Percent of All Shares of Common Stock (Voting Interest) (1)", "Percentage of Aggregate Voting Power",
])
def test_a_votes_column(heading):
    assert holder_stake([(heading, 32.6), ("Class B %", 100.0)]) == {
        "stake_pct": 100.0, "share_class": "Class B", "voting_power_pct": 32.6}


@pytest.mark.parametrize("heading", [
    "Percent of Class of Voting Common Stock (1)", "Voting Shares Beneficially Owned Class A Common Stock %",
    "Percent of Class to be Voted During the Meeting", "Percentage of Outstanding Voting Securities (3)", "Non-Voting %",
])
def test_the_class_that_votes_is_a_class(heading):
    assert holder_stake([(heading, 13.76)])["voting_power_pct"] is None
    assert holder_stake([(heading, 13.76)])["stake_pct"] == 13.76


def test_of_two_equal_figures_the_one_of_a_class_is_the_stake():
    assert holder_stake([("Total Ownership%", 7.1), ("Class A %", 7.1)])["share_class"] == "Class A"


def test_a_total_beside_one_class_is_of_that_class():
    html = _table(["Name of Beneficial Owner", "Class A Shares", "Options", "Total %"],
                  ["Alpha LLC", "1,000,000", "—", "12.5%"], ["Beta LLC", "600,000", "—", "7.5%"])
    assert {s[1] for s in _stakes(html).values()} == {"Class A"}


@pytest.mark.parametrize("text,plain", [
    ("N AME AND A DDRESS OF B ENEFICIAL O WNER", "NAME AND ADDRESS OF BENEFICIAL OWNER"),
    ("SHARES OF CLASS A AND CLASS B COMMON STOCK", "SHARES OF CLASS A AND CLASS B COMMON STOCK"),
    ("SERIES A PREFERRED AND SERIES B PREFERRED", "SERIES A PREFERRED AND SERIES B PREFERRED"),
    ("HOLDER OF A CLASS", "HOLDER OF A CLASS"),
])
def test_small_capitals_are_put_together_and_classes_left_alone(text, plain):
    assert ps._unspaced(text) == plain


@pytest.mark.parametrize("cell,value", [
    ("538,694 (55.9%)", 55.9), ("6. 6", 6.6), ("6. 6 %", 6.6), ("12.5% (3)", 12.5), ("(120%)", None), ("538,694 (5)", None),
])
def test_a_figure_as_the_tables_print_it(cell, value):
    assert ps._parse_pct(cell) == (value, False)


def test_a_share_count_with_words_behind_it_is_read_in_no_time():
    # the first pattern took minutes over one cell of a plan's table: "1,000,000 shares of Common Stock …"
    assert ps._SHARE_COUNT.match("2,649,308 (1)") and ps._SHARE_COUNT.match("73,107 2")
    assert not ps._SHARE_COUNT.match("1,000,000 " + "sharesofcommonstock" * 40 + ".")
