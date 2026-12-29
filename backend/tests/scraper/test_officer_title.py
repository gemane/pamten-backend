"""Which offices of the company an officer's title names (findings item 471).

The titles stand in Forms 3, 4 and 5 and in Item 5.02 of 8-Ks; the sentences
are cut."""
import pytest

from app.scraper.officer_title import named_offices, offices_ahead


@pytest.mark.parametrize("title, offices", [
    # one office, in the words filers have for it
    ("CEO", ["CEO"]), ("C.E.O.", ["CEO"]), ("Chief Executive Officer", ["CEO"]), ("Chief Executive Offi", ["CEO"]),
    ("Co-Chief Executive Officer", ["CEO"]), ("Global CEO", ["CEO"]),
    ("CFO", ["CFO"]), ("Chief Financial Officer", ["CFO"]), ("Chief Operating Officer", ["COO"]),
    ("Chief Technology Officer", ["CTO"]), ("Chief Technical Officer", ["CTO"]),
    ("President", ["President"]), ("Pres.", ["President"]), ("Co-President", ["President"]),
    ("Chairman", ["Chairman"]), ("Chairwoman", ["Chairman"]), ("Chair of the Board", ["Chairman"]), ("Executive Chairman", ["Chairman"]),
    ("Non-Executive Chairman of the Board of Directors", ["Chairman"]), ("Chrmn", ["Chairman"]),
    ("Vice Chairman", ["Vice Chairman"]), ("Vice Chair", ["Vice Chairman"]), ("V.Chair", ["Vice Chairman"]),
    ("General Counsel", ["General Counsel"]), ("EVP, Gen Counsel & Secretary", ["General Counsel"]),
    ("Chief Legal Officer", ["General Counsel"]), ("SVP, GC and Secretary", ["General Counsel"]),
    # several, in the title's order, each once
    ("President & CEO", ["President", "CEO"]), ("CEO and President", ["CEO", "President"]),
    ("Exec. Chairman, Pres, & CEO", ["Chairman", "President", "CEO"]),
    ("Chief Executive Officer & Pres", ["CEO", "President"]), ("Vice Chairman & CFO", ["Vice Chairman", "CFO"]),
    ("Co-President, CFO & COO", ["President", "CFO", "COO"]), ("CEO and Chief Executive Officer", ["CEO"]),
    # two tasks of one office
    ("Chief Legal/Admin Officer", ["General Counsel"]), ("Chief Financial & Admn Officer", ["CFO"]),
    ("Chief Technology & Eng Ofr", ["CTO"]),
    # beside a rank and another job
    ("EVP, CFO and Treasurer", ["CFO"]), ("SVP, Chief Financial Officer", ["CFO"]), ("EVP and Co-COO", ["COO"]),
    ("President and CIO", ["President"]), ("CEO and Secretary", ["CEO"]), ("President and CEO; Director", ["President", "CEO"]),
    ("Founder, Chairman and CEO", ["Chairman", "CEO"]), ("SVP Finance & CFO", ["CFO"]),
    ("SVP-LAW/ADMIN,GENERAL COUNSEL", ["General Counsel"]),
])
def test_the_offices_of_the_company(title, offices):
    assert named_offices(title) == offices


@pytest.mark.parametrize("title, offices", [
    # a rank or a job is no office
    ("", []), ("Officer", []), ("Director", []), ("SVP, Finance", []), ("Vice President", []), ("Sr. Exec. Vice President", []),
    ("Executive Vice President", []), ("Chief People Officer", []), ("Principal Accounting Officer", []), ("Treasurer", []),
    ("Deputy General Manager", []), ("Vice Chairman - Public Affairs", []),
    # behind the office: a division, a subsidiary, a place
    ("President, Automotive", []), ("President, Tech, Asst. Secty", []), ("President of North America", []), ("CEO CCB", []),
    ("Pres Americas & Global Guest", []), ("COO - Mgmt Services Org", []), ("COO-Designate", []), ("CEO of Business Group", []),
    ("Chairman & CEO, ACE USA", []), ("Pres & COO,  Better Mortgage", []),
    # before it
    ("KFC Division CEO", []), ("Interim CEO", []), ("Interim President and CEO", []), ("SVP and Deputy Co-COO", []), ("OKS - COO", []),
    ("CAO & Acting CFO", []), ("EVP,Pres-Community Banking", []),
    # one is the company's, the other is not
    ("Co-President; CEO CIB", ["President"]), ("EVP; President and CEO of SSGA", []), ("COO and President-Domino's US", ["COO"]),
    ("Interim CEO; President", ["President"]),
    # behind an "and" stands a second task, no limit
    ("SVP, GC and Government Affairs", ["General Counsel"]), ("CFO and Strategy", ["CFO"]),
])
def test_what_is_no_office_of_the_company(title, offices):
    assert named_offices(title) == offices


@pytest.mark.parametrize("prose, offices", [
    ("Executive Vice President and Chief Financial Officer of the Company, effective May 4, 2026.", ["CFO"]),
    ("President and Chief Executive Officer of the Company", ["President", "CEO"]),
    ("Chief Executive Officer to Executive Chair of Apple’s Board of Directors", ["CEO"]),
    ("President, U.S. of the Company as of the Effective Date", []),
    ("chief executive officer, effective June 1, 2026", ["CEO"]),
    ("a director of the Company", []),
    ("", []),
])
def test_the_title_a_sentence_goes_on_with(prose, offices):
    assert offices_ahead(prose) == offices
