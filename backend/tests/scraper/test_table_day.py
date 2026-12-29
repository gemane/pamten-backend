"""The day an ownership table speaks for (findings item 462): the sentences are
those in front of the tables of real filings of 2025 and 2026, shortened."""
import pytest
from bs4 import BeautifulSoup

from app.scraper.proxy_statement import read_holder_table
from app.scraper.table_day import iso_day, paragraphs_before, record_date, table_as_of

HEADING = "Name of Beneficial Owner Shares Beneficially Owned Percent of Class"


@pytest.mark.parametrize("heading, before, filed, day", [
    # the heading states it, whatever the text says
    ("Shares Beneficially Owned as of April 2, 2026",
     ["The following table shows the shares owned as of March 1, 2026."], "2026-04-10", "2026-04-02"),
    ("Name Amount and Nature of Beneficial Ownership as of 09/30/2026 Percent of Class",
     ["Includes 57,250,943 shares remaining available for issuance as of June 30, 2026."], "2026-10-21", "2026-09-30"),
    # Ivanhoe Electric: an agreement, the table's sentence, the day the 60 days are counted from, the share count
    (HEADING, ["Stockholders’ agreement dated as of April 30, 2021 (as amended), among us and our 5% stockholders.",
               "The following table sets forth, as of March 19, 2026, information regarding beneficial ownership by:",
               "each of our directors",
               "Beneficial ownership includes any shares that the individual has the right to acquire by May 19, 2026 "
               "(60 days after March 19, 2026) through the exercise of a security."], "2026-04-21", "2026-03-19"),
    # Carnival and StepStone: the day the 60 days end is not the table's
    (HEADING, ["Set forth below is information concerning the share ownership as of January 13, 2026 of:",
               "Under such rules, beneficial ownership includes any shares the individual would have the right to "
               "acquire as of March 14, 2026 (being 60 days after January 13, 2026) through the vesting of RSUs."],
     "2026-02-27", "2026-01-13"),
    # Goodyear: the only day in front of the table is the end of an audit
    (HEADING, ["The Audit Committee has appointed PwC to audit Goodyear’s consolidated financial statements as of and for "
               "the fiscal year ending December 31, 2026 and its internal control as of December 31, 2026."], "2026-03-06", None),
    # Whirlpool: of two days in one sentence the first
    (HEADING, ["The following table presents the ownership as of December 31, 2025 of the only persons known by us as of "
               "February 20, 2026 to beneficially own more than 5% of our common stock."], "2026-03-10", "2025-12-31"),
    # of two sentences about the table the nearer
    (HEADING, ["The table below shows the units owned as of December 31, 2025.",
               "The following table shows the shares beneficially owned as of March 2, 2026."], "2026-04-01", "2026-03-02"),
    # … and one about the table before a nearer one that counts the shares
    (HEADING, ["The following table shows the shares beneficially owned as of March 2, 2026.",
               "On February 20, 2026, 1,000,000 shares were outstanding."], "2026-04-01", "2026-03-02"),
    # Vail Resorts, ONEOK, Berkshire, The New York Times, Ally: "at" and "on" date a holding or somebody's knowledge of it
    (HEADING, ["Set forth below is certain information on the only persons known to the Company to be the beneficial owners "
               "of more than five percent of its voting securities at the close of business on October 14, 2025."],
     "2025-10-30", "2025-10-14"),
    (HEADING, ["The following table sets forth the beneficial owners of 5% or more of our common stock known to us at "
               "December 31, 2025, except to the extent indicated otherwise in the footnotes."], "2026-04-01", "2025-12-31"),
    (HEADING, ["Beneficial ownership of the Corporation’s Class A and Class B Stock on March 4, 2026 by the executive officers "
               "and directors of the Corporation is shown in the following table:"], "2026-03-13", "2026-03-04"),
    (HEADING, ["The following table sets forth the only persons who, to the knowledge of management, owned beneficially on "
               "March 3, 2026, more than 5% of the outstanding shares."], "2026-03-13", "2026-03-03"),
    (HEADING, ["At the close of business on March 13, 2026, the following were known to the Company to be the beneficial "
               "owners of more than five percent of the Company’s common stock:"], "2026-03-18", "2026-03-13"),
    # … an event as well: TeraWulf's offering, Smartbird's plan
    (HEADING, ["All the information presented below is derived from Schedules 13D and 13G and gives effect to our Offering "
               "of common stock which closed on April 16, 2026."], "2026-04-28", None),
    (HEADING, ["The number of shares reserved will increase on January 1 of each year, beginning on January 1, 2022, by 4% of the "
               "total number of shares of our common stock outstanding."], "2026-08-11", None),
    # Ecolab: a sentence that opens with the day and counts shares; one that counts none dates nothing
    (HEADING, ["On March 10, 2026, our directors beneficially owned, in the aggregate, 1,325,765 shares of Common Stock "
               "constituting approximately 0.5% of our shares outstanding."], "2026-03-20", "2026-03-10"),
    (HEADING, ["On April 14, 2026, we entered into an agreement with a beneficial owner."], "2026-04-28", None),
    # SPX, Greenbrier: the figures "are as of", with no word about a table
    (HEADING, ["Unless otherwise noted, amounts and percentages are as of March 16, 2026."], "2026-03-31", "2026-03-16"),
    (HEADING, ["The information with respect to each person or entity is based upon statements filed with the SEC or is based "
               "upon our knowledge, and is as of September 30, 2026."], "2026-11-16", "2026-09-30"),
    # Baxter: one officer's own day
    (HEADING, ["None of the holdings represents more than 1% of Baxter’s common stock based on shares outstanding as of "
               "February 5, 2026.",
               "The beneficial ownership set forth in this table for one officer is as of October 29, 2025, the date on which "
               "she stopped serving as an executive officer."], "2026-03-23", "2026-02-05"),
    # GCM Grosvenor, C. H. Robinson: the tables beside it, of what a plan has left and what was granted
    (HEADING, ["The following table provides information on our equity compensation plans as of December 31, 2025:"],
     "2026-04-24", None),
    (HEADING, ["As of December 31, 2025, 25,641 shares of restricted stock remained unvested and outstanding."], "2026-03-24", None),
    (HEADING, ["The following table shows the awards and the shares beneficially owned as of March 9, 2026."],
     "2026-03-17", "2026-03-09"),
    # … but the 60 days are counted from the table's own day (Cognizant)
    (HEADING, ["The Unvested Awards column shows interests not convertible into shares within 60 days of April 6, 2026."],
     "2026-04-17", "2026-04-06"),
    # Newmark: "shares" and "as of", and it is a unit's price
    (HEADING, ["Holders of partnership units can exchange them for shares of our common stock at a rate equal to the exchange "
               "ratio (which was 0.9260 as of June 30, 2026), as set forth in the agreement."], "2026-08-07", None),
    # Ecolab: "the following", and no word of a holder
    (HEADING, ["We made the following changes effective as of January 1, 2026:"], "2026-03-20", None),
    # AllianceBernstein: a word of a holder and no table
    (HEADING, ["As of December 31, 2025, we had no information that any person beneficially owned more than 5% of the units."],
     "2026-10-09", "2025-12-31"),
    # Visteon: two sentences of one paragraph
    (HEADING, ["As of December 31, 2025, all directors were in compliance with the guidelines. The following table shows the "
               "stock our directors own as of April 15, 2026."], "2026-04-28", "2026-04-15"),
    # Fidelity National Information Services, Koppers: a page laid out line by line
    (HEADING, ["The information reported is as of April 13,", "2026, except as otherwise indicated in the footnotes."],
     "2026-04-28", "2026-04-13"),
    (HEADING, ["The following table shows whom we know were beneficial owners of more than five percent of our common stock",
               "as of March 16, 2026."], "2026-03-27", "2026-03-16"),
    # "Feb." ends no sentence
    (HEADING, ["The following table shows the shares beneficially owned as of Feb. 27, 2026."], "2026-03-27", "2026-02-27"),
    # a day after the filing's is not the table's
    (HEADING, ["The following table shows the shares beneficially owned as of March 2, 2027."], "2026-04-01", None),
    (HEADING, ["The following table shows the shares beneficially owned as of March 2, 2027."], None, "2027-03-02"),
    (HEADING, ["The following table shows the shares beneficially owned by our directors."], "2026-04-01", None),
    (HEADING, [], "2026-04-01", None),
])
def test_table_as_of(heading, before, filed, day):
    assert table_as_of(heading, before, filed) == day


def test_the_day_the_60_days_are_counted_from():
    """Waste Management's: no other sentence dates the table."""
    assert table_as_of(HEADING, ["Includes options that will become exercisable within 60 days of March 17, 2026."],
                       "2026-03-31") == "2026-03-17"


@pytest.mark.parametrize("before, found, day", [
    (["The following table sets forth, as of the Record Date, the shares beneficially owned by:"], "2026-04-10", "2026-04-10"),
    # the document gives none: the next best sentence
    (["The following table sets forth, as of the Record Date, the shares beneficially owned by:",
      "There were 9,315,794 shares of common stock outstanding as of August 6, 2026."], None, "2026-08-06"),
    (["The following table sets forth, as of the Record Date, the shares beneficially owned by:"], None, None),
    # the sentence states a day of its own: nobody asks the document
    (["The following table sets forth the shares beneficially owned as of April 9, 2026 by the holders on the Record Date."],
     "2026-01-01", "2026-04-09"),
    # a sentence about the meeting
    (["Stockholders as of the Record Date may vote."], "2026-04-10", None),
])
def test_a_table_as_of_the_record_date(before, found, day):
    assert table_as_of(HEADING, before, "2026-08-11", lambda: found) == day


@pytest.mark.parametrize("text, filed, day", [
    ("Only holders of record at the close of business on April 17, 2026 may vote.", "2026-04-28", "2026-04-17"),
    ("The Board has fixed the close of business on Friday, April 17, 2026 as the record date.", "2026-04-28", "2026-04-17"),
    ("The record date for the meeting is April 17, 2026.", "2026-04-28", "2026-04-17"),
    ("As of April 17, 2026 (the “Record Date”), 100 shares were outstanding.", "2026-04-28", "2026-04-17"),
    # the notice of the meeting opens the document; a dividend has a record date too (Ralph Lauren, MDU Resources)
    ("The record date is June 2, 2026. Holders of record on March 27, 2026 got a dividend.", "2026-06-18", "2026-06-02"),
    ("Holders of record on July 30, 2026 will get a dividend. The record date is June 2, 2026.", "2026-06-18", "2026-06-02"),
    ("The meeting is held on May 19, 2026. Notice was sent. The record date follows.", "2026-06-18", None),
])
def test_record_date(text, filed, day):
    assert record_date(text, filed) == day


def test_the_pieces_of_a_paragraph_are_joined_as_the_page_shows_them():
    """A first letter set apart, a line broken in the middle, a comment."""
    soup = BeautifulSoup(
        "<div><p>Before.</p><p><font>The following table shows the shares owned as of </font><b>M</b><font>arch\n 26, 2026</font>:</p>"
        "<!-- page 12 --><ul><li>each director;</li></ul><table><tr><td>x</td></tr></table></div>", "lxml")
    assert paragraphs_before(soup.find("table")) == [
        "Before.", "The following table shows the shares owned as of March 26, 2026:", "each director;"]


@pytest.mark.parametrize("text, day", [
    ("March 2, 2026", "2026-03-02"), ("Feb. 27 2026", "2026-02-27"), ("Sept. 1, 2026", "2026-09-01"),
    ("09/30/2026", "2026-09-30"), ("February 30, 2026", None), ("spring 2026", None)])
def test_iso_day(text, day):
    assert iso_day(text) == day


def _page(*parts: str) -> str:
    table = ("<table><tr><td>Name of Beneficial Owner</td><td>Shares Beneficially Owned</td><td>Percent of Class</td></tr>"
             "<tr><td>Alpha Holdings LLC</td><td>1,000,000</td><td>12.5%</td></tr></table>")
    return "<html><body>" + "".join(table if p == "TABLE" else f"<p>{p}</p>" for p in parts) + "</body></html>"


def test_the_reader_finds_the_record_date_anywhere_in_the_document():
    """61 of 712 proxies say "as of the Record Date" and name the day on another page."""
    page = _page("Holders of record at the close of business on April 17, 2026 may vote.", *["Another matter."] * 300,
                 "The following table sets forth the shares beneficially owned as of the Record Date.", "TABLE")
    assert read_holder_table(page, "2026-04-28")["as_of"] == "2026-04-17"
    assert read_holder_table(page, "2026-04-10")["as_of"] is None       # never after the filing's own day


def test_the_reader_takes_the_day_of_a_later_table_when_the_first_states_none():
    page = _page("Our largest holders:", "TABLE", "The following table shows the shares our directors owned as of March 2, 2026.",
                 "TABLE")
    assert read_holder_table(page, "2026-04-28")["as_of"] == "2026-03-02"
