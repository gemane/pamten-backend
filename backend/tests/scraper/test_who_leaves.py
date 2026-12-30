"""Who an 8-K's Item 5.02 says is leaving, which seats and when (findings item 471).

The sentences stand in real filings, cut to what the case needs. Where the
people are called Doe, Roe and Poe, no filing was found that says it."""
import json
import time
from pathlib import Path

import pytest

from app.scraper.officer_title import EVERY_OFFICE, OTHER_OFFICE
from app.scraper.who_leaves import leavers


def _read(text: str, *names: str, issuer: str | None = None, reported: str = "2099-01-01") -> dict:
    """{who: {role: day}}. The reported day is far off: a day the text does not
    give shows at once."""
    out: dict = {}
    for d in leavers(text, list(names), reported, issuer):
        out.setdefault(d["name"], {})[d["role"]] = d["until"]
    return out


def _cases(*cases: tuple):
    return pytest.mark.parametrize("text, names, issuer, expected", [c[1:] for c in cases], ids=[c[0] for c in cases])


# ── Whom a word is about ─────────────────────────────────────────────────────

@_cases(
    ("the one who is succeeded, not the successor",
     "Mr. Gary, age 41, will succeed Michael Bless, who will step down as President and Chief Executive Officer of the "
     "Company effective June 30, 2021, but will remain with the Company through March 31, 2022 to support the leadership "
     "transition.",
     ["Jesse E Gary", "Michael A Bless"], None, {"Michael A Bless": {"President": "2021-06-30", "CEO": "2021-06-30"}}),
    ("succeeding",
     "On March 27, 2026, State Street Corporation appointed C. Jack Read to serve as Executive Vice President, Global "
     "Controller and Chief Accounting Officer, effective August 10, 2026, succeeding Elizabeth M. Schaefer.",
     ["Elizabeth Schaefer", "C. Jack Read"], "STATE STREET CORP", {"Elizabeth Schaefer": {OTHER_OFFICE: "2026-08-10"}}),
    ("to replace",
     "In addition, on November 3, 2021, Sergey Yeskov was named as the President and Chief Executive Officer, Europe to "
     "replace Mr. Cox effective on January 1, 2022.",
     ["Simon Cox", "Sergey Yeskov"], "MOLSON COORS BREWING CO", {"Simon Cox": {OTHER_OFFICE: "2022-01-01"}}),
    ("as successor to",
     "In connection with the retirement of Mr. Nicola, the Board appointed Daniel E. Stopar, age 57, as successor to Mr. "
     "Nicola as Matthews’ Chief Financial Officer and Treasurer, with related duties expected to transition from Mr. Nicola "
     "to Mr. Stopar effective December 1, 2025.",
     ["Steven F Nicola", "Daniel E Stopar"], "MATTHEWS INTERNATIONAL CORP", {"Steven F Nicola": {"CFO": "2025-12-01"}}),
    ("a transition of duties from",
     "On December 4, 2025, Apple Inc. (“Apple”) announced that Jennifer Newstead will become Apple’s general counsel on "
     "March 1, 2026, following a transition of duties from Kate Adams, who has served as Apple’s general counsel since 2017.",
     ["Katherine L. Adams", "Jennifer Newstead"], "APPLE INC", {"Katherine L. Adams": {"General Counsel": "2026-03-01"}}),
    ("assumed the role from",
     "On May 4, 2026, Jane Roe assumed the role of Treasurer from John Doe.",
     ["John Doe", "Jane Roe"], None, {"John Doe": {None: "2026-05-04"}}),
    ("was succeeded by",
     "On May 4, 2026, John Doe was succeeded by Jane Roe as Chief Financial Officer of the Company.",
     ["John Doe", "Jane Roe"], None, {"John Doe": {"CFO": "2026-05-04"}}),
    ("will be succeeded by, on no day",
     "On May 4, 2026, the Company announced that John Doe will be succeeded by Jane Roe as Chief Financial Officer.",
     ["John Doe", "Jane Roe"], None, {}),
    ("the resignation of",
     "The Company previously reported the resignation of Susan Athey from the Board, effective June 21, 2022, in a Current "
     "Report on Form 8-K filed with the Securities and Exchange Commission on June 21, 2022.",
     ["Susan C Athey"], "Expedia Group, Inc.", {"Susan C Athey": {"Director": "2022-06-21"}}),
    ("somebody's departure",
     "Mr. Mattson’s departure from the Delta Board was effective on October 1, 2023, prior to him becoming the CEO of Wheels Up.",
     ["George N Mattson"], "DELTA AIR LINES, INC.", {"George N Mattson": {"Director": "2023-10-01"}}),
    ("gave notice of a resignation",
     "On July 27, 2026, David Barse notified Better Home & Finance Holding Company (the “Company”) of his resignation from "
     "its board of directors (the “Board”), effective immediately.",
     ["David Michael Barse"], "Better Home & Finance Holding Co", {"David Michael Barse": {"Director": "2026-07-27"}}),
    ("the death of one makes room for another",
     "On December 19, 2022, Thomas S. Murphy, Jr. was elected to Berkshire’s Board of Directors to fill the vacant Board of "
     "Directors position resulting from the death of Board Member David Gottesman on September 28, 2022.",
     ["David S Gottesman", "Thomas S Murphy Jr"], "BERKSHIRE HATHAWAY INC", {"David S Gottesman": {None: "2022-09-28"}}),
    ("passed away",
     "The Company is deeply saddened to report that Daniel McHugh, a member of the Company’s board of directors, passed away "
     "on January 12, 2024.",
     ["Daniel Jerome McHugh"], None, {"Daniel Jerome McHugh": {None: "2024-01-12"}}),
    ("will leave",
     "On February 4, 2022, Century Aluminum Company (the “Company”) announced that Craig Conti will leave his position as "
     "Executive Vice President and Chief Financial Officer of the Company in order to be closer to family and to pursue other "
     "opportunities, effective March 1, 2022.",
     ["Craig C Conti"], "CENTURY ALUMINUM CO", {"Craig C Conti": {"CFO": "2022-03-01"}}),
    ("will be leaving",
     "On May 14, 2025, LifeStance Health Group, Inc. (the “Company”) announced that, effective July 1, 2025 (the “Transition "
     "Date”), Pablo Pantaleoni, the Company’s Chief Digital Officer will be leaving the Company.",
     ["Pablo Pantaleoni"], "LifeStance Health Group, Inc.", {"Pablo Pantaleoni": {None: "2025-07-01"}}),
    ("will depart",
     "On June 9, 2026, Verra Mobility Corporation (the “Company”) determined that Jonathan Baldwin, Executive Vice President, "
     "Government Solutions, will depart from the Company on July 9, 2026.",
     ["Jonathan Baldwin"], "VERRA MOBILITY Corp", {"Jonathan Baldwin": {None: "2026-07-09"}}),
    ("will cease to serve",
     "On May 4, 2026, Pool Corporation (the “Company”), a Delaware corporation, and Peter D. Arvan mutually agreed that Mr. "
     "Arvan will cease to serve as President and Chief Executive Officer, effective May 4, 2026.",
     ["Peter D Arvan"], "POOL CORP", {"Peter D Arvan": {"President": "2026-05-04", "CEO": "2026-05-04"}}),
    ("will no longer serve",
     "Further, Eimear P. Bonner, currently Chevron’s Chief Financial Officer, will become President, Oil, Products & Gas, and "
     "will no longer serve as Chief Financial Officer, in each case, effective January 1, 2027.",
     ["Eimear P Bonner"], "CHEVRON CORP", {"Eimear P Bonner": {"CFO": "2027-01-01"}}),
    ("not to stand for re-election",
     "On January 25, 2022, Dale Lam, a member of the Board of Directors (the “Board”) of Shenandoah Telecommunications Company "
     "(the “Company”), informed the Company of his decision not to stand for re-election to the Board at the Company’s 2022 "
     "Annual Meeting of Shareholders to be held on April 19, 2022.",
     ["Dale S Lam"], "SHENANDOAH TELECOMMUNICATIONS CO/VA/", {"Dale S Lam": {"Director": "2022-04-19"}}),
    ("will transition from",
     "As previously announced, Mr. Spiegel will transition from his role as Chief Financial Officer on March 1, 2025.",
     ["Reuven Spiegel"], "Delek US Holdings, Inc.", {"Reuven Spiegel": {"CFO": "2025-03-01"}}),
    ("will be separated from",
     "On August 3, 2026, Gayatri Narayan was notified that she will be separated from her position as President, Technology and "
     "Digital Solutions of Builders FirstSource, Inc. (the “Company”) effective August 14, 2026.",
     ["Gayatri Narayan"], "Builders FirstSource, Inc.", {"Gayatri Narayan": {OTHER_OFFICE: "2026-08-14"}}),
    ("was terminated",
     "On August 1, 2025, Anthony Rabb, Chief Financial Officer of ESS Tech, Inc. (the “Company”), was terminated from the "
     "Company without severance effective as of August 1, 2025.",
     ["Anthony Rabb"], "ESS Tech, Inc.", {"Anthony Rabb": {None: "2025-08-01"}}),
    ("whose employment was terminated",
     "Alexander Kayyal’s employment as the Company’s chief financial officer, principal financial officer and principal "
     "accounting officer was terminated effective as of January 24, 2026.",
     ["Alex Kayyal"], "Trade Desk, Inc.", {"Alex Kayyal": {None: "2026-01-24"}}),
    ("to terminate somebody's employment",
     "On March 23, 2022, Alignment Healthcare, Inc. (the “Company”) and Rajesh Shrestha entered into a Separation Agreement "
     "(the “Agreement”), pursuant to which the Company and Mr. Shrestha mutually agreed to terminate his employment as "
     "President, New Markets and Chief Business Officer of the Company, effective as of April 1, 2022.",
     ["Rajesh Shrestha"], "Alignment Healthcare, Inc.", {"Rajesh Shrestha": {None: "2022-04-01"}}),
    ("terminated a whole list, to each their own office",
     "Concurrently with the Petition, effective November 13, 2026, the Company terminated all employees and officers without "
     "cause, including executive officers Drew Buckley, Chief Executive Officer, Kate Suhadolnik, Chief Financial Officer and "
     "Kelly Goodman, General Counsel and Chief Strategy Officer.",
     ["Drew Buckley", "Kate Eileen Suhadolnik", "Kelly F. Goodman"], "ESS Tech, Inc.",
     {"Drew Buckley": {"CEO": "2026-11-13"}, "Kate Eileen Suhadolnik": {"CFO": "2026-11-13"},
      "Kelly F. Goodman": {"General Counsel": "2026-11-13"}}),
    ("the board removed",
     "On October 5, 2026, following the director appointments described above, the Board removed Daniel Lewis as Interim Chief "
     "Executive Officer, effective immediately.",
     ["Daniel Seth Lewis"], "Better Home & Finance Holding Co", {"Daniel Seth Lewis": {OTHER_OFFICE: "2026-10-05"}}),
    ("the board removed, and somebody is named before",
     "On May 4, 2026, at the request of Jane Poe, the stockholders removed from the Board without cause each of John Doe and "
     "Jane Roe.",
     ["Jane Poe", "John Doe", "Jane Roe"], None, {"John Doe": {"Director": "2026-05-04"}, "Jane Roe": {"Director": "2026-05-04"}}),
    ("was succeeded by nobody we could name",
     "On May 4, 2026, John Doe was succeeded by an interim Treasurer.", ["John Doe"], None, {"John Doe": {OTHER_OFFICE: "2026-05-04"}}),
    ("was succeeded by the controller, who has a name",
     "On May 4, 2026, John Doe was succeeded by the Company’s Controller, Jane Roe, as Chief Financial Officer.",
     ["John Doe", "Jane Roe"], None, {"John Doe": {"CFO": "2026-05-04"}}),
    ("would leave",
     "On May 4, 2026, the Company and John Doe agreed that he would leave the Company effective June 30, 2026.",
     ["John Doe"], None, {"John Doe": {None: "2026-06-30"}}),
)
def test_the_word_says_whom_it_is_about(text, names, issuer, expected):
    assert _read(text, *names, issuer=issuer) == expected


@_cases(
    ("a list with one verb",
     "In connection with the consummation of the Merger, each of Lawrence J. Ciaccia, F. Scott Moody, Chris Fedde, Gustav H. "
     "Koven III, William Washecka, Ronald Black and Jean Schmitt voluntarily resigned from the board of directors of the "
     "Company and any board committees of which they were members, at the effective time of the Merger on October 4, 2012.",
     ["F Scott Moody", "Gustav H Koven III", "Ronald D Black"], "AUTHENTEC INC",
     {n: {"Director": "2012-10-04"} for n in ("F Scott Moody", "Gustav H Koven III", "Ronald D Black")}),
    ("two in one breath, the day before the post",
     "On December 23, 2026, Eve Howard and Deneen Howell resigned, effective December 23, 2026, as members of the Board of "
     "Directors (the “ Board ”) of Cogent Communications Holdings, Inc. (the “ Company ”).",
     ["Eve N Howard", "Deneen C Howell"], "COGENT COMMUNICATIONS HOLDINGS, INC.",
     {"Eve N Howard": {"Director": "2026-12-23"}, "Deneen C Howell": {"Director": "2026-12-23"}}),
    ("removed, the post before the names",
     "The Consents, in part, removed from the Company’s Board of Directors (the “Board”) without cause each of Daniel Lewis, "
     "Arnaud Massenet and Harit Talwar, effective immediately (the “Removal”).",
     ["Daniel Seth Lewis", "Arnaud Massenet", "Harit Talwar", "Vishal Garg"], "Better Home & Finance Holding Co",
     {n: {"Director": "2099-01-01"} for n in ("Daniel Seth Lewis", "Arnaud Massenet", "Harit Talwar")}),
    ("a successor named right before is not in the list",
     "On July 23, 2025, the Company’s Board of Directors approved that effective as of the August 4, 2025 start date of his "
     "successor Rajat Mehta, Mr. Crowley will be retiring from this position and will no longer be an executive officer.",
     ["Michael Crowley", "Rajat Mehta"], None, {"Michael Crowley": {None: "2025-08-04"}}),
    ("one goes, one comes in the same sentence",
     "In connection with the Closing, Gary R. Kohl, Group President, SGK Brand Solutions was appointed Chief Executive Officer "
     "of the Joint Venture and resigned as an executive officer of Matthews.",
     ["Gary Raymond Kohl"], "MATTHEWS INTERNATIONAL CORP", {"Gary Raymond Kohl": {None: "2099-01-01"}}),
    ("each with a sentence part of their own",
     "In addition, Matt F. Lopez resigned as Chief Financial Officer and Treasurer of the Registrant and James L. Berg "
     "resigned as Secretary of the Registrant.",
     ["Matt F Lopez", "James Berg"], None, {"Matt F Lopez": {"CFO": "2099-01-01"}, "James Berg": {OTHER_OFFICE: "2099-01-01"}}),
)
def test_people_named_together_leave_together(text, names, issuer, expected):
    assert _read(text, *names, issuer=issuer) == expected


@_cases(
    ("a word that describes",
     "Mr. Smith, 63, is the retired chairman and chief executive officer of BASF Corporation, North America.",
     ["Wayne Thomas Smith"], "ONEOK INC /NEW/", {}),
    ("another company, years ago",
     "Mr. McCollum, 66, retired as president and chief executive officer of Weatherford International plc in June 2020, having "
     "led the company since April 2017.",
     ["Mark A McCollum"], "ONEOK INC /NEW/", {}),
    ("another company, this year",
     "Mr. Smith retired from Walmart Inc. (“Walmart”) earlier this year after a career there spanning over 30 years.",
     ["Dacona Smith"], "LENNAR CORP /NEW/", {}),
    ("the end of a term",
     "On December 7, 2022, PBF Energy Inc. (the “Company”) announced the appointment of Karen B. Davis as Interim Chief "
     "Financial Officer of the Company, effective January 1, 2023 (the “Effective Date”), to serve until such time as her "
     "successor is appointed, or until her earlier resignation or removal.",
     ["Karen Berriman Davis"], "PBF Energy Inc.", {}),
    ("the end of a term, one word",
     "On May 4, 2026, Jane Roe was elected to serve until her earlier resignation.", ["Jane Roe"], None, {}),
    ("the end of a term, a list",
     "On May 4, 2026, Jane Roe was elected, to hold office until her death, resignation, or removal from office.",
     ["Jane Roe"], None, {}),
    ("a contract's if",
     "On May 4, 2026 the Company agreed that if Ms. Roe resigns effective June 30, 2027, her options will vest.",
     ["Jane Roe"], None, {}),
    ("a paper",
     "In addition, in connection with Mr. Gifford’s retirement, the aircraft time sharing agreement, dated February 23, 2023 "
     "(the “Time Sharing Agreement”) between Mr. Gifford and Altria Client Services LLC has been terminated effective May 14, 2026.",
     ["William F. Gifford Jr."], "ALTRIA GROUP, INC.", {}),
    ("a committee",
     "Mr. Henshall replaces Godfrey Sullivan on the Audit Committee.", ["Godfrey Sullivan"], "Gitlab Inc.", {}),
    ("the chair of a committee",
     "Effective May 12, 2026, Donald Colvin stepped down as Chair of the Audit Committee and, upon the recommendation of the "
     "Governance Committee, the Board appointed independent director Joanne Solomon as Audit Committee Chair, effective immediately.",
     ["Donald A Colvin", "Joanne Solomon"], "VIAVI SOLUTIONS INC.", {}),
    ("two committees with their names",
     "As of February 10, 2026, Mr. Fink ceased being a member of the Human Resources Committee and the Corporate Governance, "
     "Nominating, and Responsibility Committee.",
     ["Nicholas I. Fink"], "CONSTELLATION BRANDS, INC.", {}),
    ("a relative of the surname",
     "On December 16, 2022, Paul T. Davis informed the Company that he is resigning from the Board effective December 31, 2022.",
     ["Karen Berriman Davis"], "PBF Energy Inc.", {}),
    ("Mr. Smith, where the item names two of them",
     "ONEOK also announced that Gerald B. Smith will not be standing for re-election to the Board. Mr. Smith will retire "
     "effective May 20, 2026.",
     ["Wayne Thomas Smith"], "ONEOK INC /NEW/", {}),
    ("the father, not the son",
     "On February 14, 2022, Thomas S. Murphy resigned from Berkshire Hathaway’s Board of Directors.",
     ["Thomas S Murphy", "Thomas S Murphy Jr"], "BERKSHIRE HATHAWAY INC", {"Thomas S Murphy": {"Director": "2022-02-14"}}),
    ("Jr. is somebody else than the one listed with an initial",
     "On December 31, 2020, Arthur Sulzberger, Jr. retired as Chairman of the Board.",
     ["Arthur G. Sulzberger"], "NEW YORK TIMES CO", {}),
    ("a heading and the sentence behind it",
     "Removal of Directors On September 30, 2026, Vishal Garg and the other participants in his consent solicitation delivered "
     "to Better Home & Finance Holding Company (the “Company”) written consents of stockholders.",
     ["Vishal Garg"], "Better Home & Finance Holding Co", {}),
    ("no day at all",
     "On December 16, 2026, Patrick Byrne, Chairman of the Board, notified the Company of his resignation as a member of the "
     "Board, as Chairman of the Board, and as a member of each committee of the Board on which he serves, effective immediately "
     "prior to the 2027 Annual Meeting.",
     ["Patrick J Byrne"], "VERRA MOBILITY Corp", {}),
    ("a plan without a day",
     "On December 12, 2022, Roland A. Caputo, Executive Vice President and Chief Financial Officer of The New York Times Company "
     "(the “Company”), informed the Company of his intention to retire next year.",
     ["Roland A Caputo"], "NEW YORK TIMES CO", {}),
    ("a day another one's resignation has",
     "Effective February 6, 2024, Jim Fellows will be appointed Co-President of FEAC and is expected to share that title with "
     "Mr. Flynn until Mr. Flynn’s resignation takes effect, at which point Mr. Fellows is expected to serve as President.",
     ["Christopher Flynn"], "First Eagle Private Credit Fund", {}),
    ("not longer than a sentence can be",
     "Ms. Roe resigned on May 4, 2026 " + "and the Company thanked everybody " * 200, ["Jane Roe"], None, {}),
    ("the son, not the father", "On May 4, 2026, Thomas S. Murphy, Jr. resigned from the Board.",
     ["Thomas S Murphy", "Thomas S Murphy Jr"], "BERKSHIRE HATHAWAY INC", {"Thomas S Murphy Jr": {"Director": "2026-05-04"}}),
    ("a given name that begins like the surname", "On May 4, 2026, Mary Martin resigned from the Board.", ["John Martin"], None, {}),
    ("Mr. and somebody else's given names", "On May 4, 2026, Mr. J. Gerald Smith resigned from the Board.",
     ["Wayne Thomas Smith"], "ONEOK INC /NEW/", {}),
    ("a surname that is a month is somebody all the same",
     "On May 4, 2026, Jane Roe was appointed as a director and Dr. May resigned from the Board.", ["Jane Roe"], None, {}),
    ("behind a comma without an “and” the sentence goes on with somebody else",
     "Effective May 4, 2026, in connection with the resignation of Jane Roe, Paula Mathews was appointed Treasurer of the Company.",
     ["Jane Roe", "Paula Mathews", "Paula M. Mathews"], None, {"Jane Roe": {None: "2026-05-04"}}),
    ("a verb between the word and the next name",
     "On May 4, 2026, John Doe succeeded as Treasurer and will report to Jane Roe.", ["John Doe", "Jane Roe"], None, {}),
    ("another employer", "On May 4, 2026, Jane Roe retired from Stanford University.", ["Jane Roe"], "Example Corp", {}),
    ("another employer, without a “from”", "On May 4, 2026, Jane Roe departed Stanford University.", ["Jane Roe"], "Example Corp", {}),
    ("a contract that ends with the employment",
     "In connection with Mr. Keyser’s appointment, the Compensation Committee of the Board (the “Compensation Committee”) approved "
     "an increase in Mr. Keyser’s annual base salary to $650,000, effective as of June 2, 2026 and continuing until the earlier of "
     "(a) the date on which a successor Chief Executive Officer is found, and (b) the date on which Mr. Keyser’s employment with the "
     "Company terminates.",
     ["Jonathan Keyser"], "VERRA MOBILITY Corp", {}),
)
def test_nobody_else_leaves(text, names, issuer, expected):
    assert _read(text, *names, issuer=issuer) == expected


# ── How a person is called ───────────────────────────────────────────────────

@_cases(
    ("a short name", "On September 10, 2019, Bob Iger resigned from the Board of Directors of Apple Inc.",
     ["Robert A Iger"], "APPLE INC", {"Robert A Iger": {"Director": "2019-09-10"}}),
    ("the second given name",
     "On October 1, 2024, T. Rowe Price Group, Inc. (the “Company”) announced that Justin Thomson, will step down as Head of "
     "International Equity, effective December 31, 2024.",
     ["Andrew Justin Mackenzie Thomson"], "PRICE T ROWE GROUP INC",
     {"Andrew Justin Mackenzie Thomson": {OTHER_OFFICE: "2024-12-31"}}),
    ("listed with a Jr. the 8-K leaves out", "Mr. Suerken is anticipated to depart the Company effective August 31, 2026.",
     ["Peter J. Suerken JR"], "Wendy's Co", {"Peter J. Suerken JR": {None: "2026-08-31"}}),
    ("a doctor", "Dr. Last will be retiring from his position on September 5, 2024.",
     ["Andrew J. Last"], "BIO RAD LABORATORIES INC", {"Andrew J. Last": {None: "2024-09-05"}}),
    ("one mention, two entries of one person",
     "On June 30, 2025, Paula Mathews gave notice of her retirement as a member of the Board of Directors (the “Board”) of "
     "SmartStop Self Storage REIT, Inc. (the “Company”) and, accordingly, tendered her resignation from the Board, effective "
     "immediately.",
     ["Paula Mathews", "Paula M. Mathews"], "SmartStop Self Storage REIT, Inc.",
     {"Paula Mathews": {"Director": "2025-06-30"}, "Paula M. Mathews": {"Director": "2025-06-30"}}),
    ("the words of a contract are nobody",
     "On May 4, 2026, Jane Roe, after the Separation Date and the Release Period, resigned from the Board.",
     ["Jane Roe"], None, {"Jane Roe": {"Director": "2026-05-04"}}),
    ("nor are the company's own",
     "On May 4, 2026, Jane Roe of Example Poe resigned from the Board.", ["Jane Roe"], "Example Poe Inc",
     {"Jane Roe": {"Director": "2026-05-04"}}),
    ("one mention behind the word, two entries of one person",
     "The Company reported the resignation of Paula Mathews from the Board, effective June 30, 2025.",
     ["Paula Mathews", "Paula M. Mathews"], None,
     {"Paula Mathews": {"Director": "2025-06-30"}, "Paula M. Mathews": {"Director": "2025-06-30"}}),
    ("a first name of two letters", "On May 4, 2026, Ed Mueller resigned from the Board.", ["Ed Mueller"], "VERISIGN INC/CA",
     {"Ed Mueller": {"Director": "2026-05-04"}}),
    ("an initial is nobody else's", "On May 4, 2026, Mr. D. Colvin resigned from the Board.", ["Donald A Colvin"], None,
     {"Donald A Colvin": {"Director": "2026-05-04"}}),
    ("listed without the capital inside the surname", "In addition, on September 10, 2021, Gerard J. DeMuro resigned from the Board.",
     ["Gerard J Demuro"], "Zanite Acquisition Corp.", {"Gerard J Demuro": {"Director": "2021-09-10"}}),
    ("the letters of a legal form are no surname",
     "On May 4, 2026, Ms. Sa, who joined the Company from Example SA, resigned from the Board.", ["Jane Sa"], None,
     {"Jane Sa": {"Director": "2026-05-04"}}),
)
def test_the_person_is_found_under_the_name_the_item_uses(text, names, issuer, expected):
    assert _read(text, *names, issuer=issuer) == expected


# ── When ─────────────────────────────────────────────────────────────────────

@_cases(
    ("the day it takes effect, not the day it was said",
     "Robert Kirkwood resigned from his position as a Director of Energy Fuels Inc. (the \" Company \") on September 22, 2025, "
     "effective as of October 15, 2025.",
     ["Robert W. Kirkwood"], "ENERGY FUELS INC", {"Robert W. Kirkwood": {"Director": "2025-10-15"}}),
    ("the day behind the word, not the one at the head",
     "Seiji Inagaki, a director of the Board of Directors (“Board”) of Janus Capital Group Inc. (“Company”) informed the Board on "
     "July 23, 2015, that he is resigning from the Board effective July 24, 2015.",
     ["Seiji Inagaki"], "JANUS CAPITAL GROUP INC", {"Seiji Inagaki": {"Director": "2015-07-24"}}),
    ("effective at the head",
     "Effective October 15, 2025, Adam Spector will resign as the Company’s Executive Vice President and Head of Global Distribution.",
     ["Adam Benjamin Spector"], "FRANKLIN RESOURCES INC", {"Adam Benjamin Spector": {OTHER_OFFICE: "2025-10-15"}}),
    ("the successor's first day",
     "Effective July 1, 2026, the Board appointed Misty Lavender to succeed Denise McWatters as Executive Vice President, General "
     "Counsel and Corporate Secretary of the Company and the general partner of the Partnership.",
     ["Denise Clark McWatters"], "Delek US Holdings, Inc.", {"Denise Clark McWatters": {"General Counsel": "2026-07-01"}}),
    ("the successor's first day, told in the sentence before",
     "Apple’s Board of Directors appointed Ben Borders, 45, as Apple’s Principal Accounting Officer, effective January 1, 2026. "
     "Mr. Borders succeeds Chris Kondo in the role of Principal Accounting Officer.",
     ["Chris Kondo"], "APPLE INC", {"Chris Kondo": {OTHER_OFFICE: "2026-01-01"}}),
    ("the sentence before tells of somebody else",
     "The Board appointed Jane Poe as Treasurer, effective January 1, 2026. Mr. Borders succeeds Chris Kondo in the role of "
     "Principal Accounting Officer.",
     ["Chris Kondo"], "APPLE INC", {"Chris Kondo": {OTHER_OFFICE: "2099-01-01"}}),
    ("the one who goes is the day, the one who comes is not",
     "On July 8, 2024, the Board of Directors (the “Board”) of Dril-Quip, Inc. (the “Company”) appointed Benjamin M. Fink as a "
     "director to fill the vacancy resulting from the resignation of Amy B. Schwetz on May 17, 2024, effective July 8, 2024.",
     ["Amy B Schwetz"], "Innovex International, Inc.", {"Amy B Schwetz": {None: "2024-05-17"}}),
    ("a day with a name",
     "On February 10, 2026, the Board of Directors (the “Board”) of Constellation Brands, Inc. (“Constellation” or the "
     "“Company”) appointed Nicholas I. Fink to serve as the Company’s President and Chief Executive Officer (“CEO”), effective "
     "April 13, 2026 (the “Effective Date”). On February 10, 2026, the Board and William A. Newlands agreed that Mr. Newlands "
     "will step down from the role of President and CEO, effective as of the Effective Date.",
     ["William A Newlands", "Nicholas I. Fink"], "CONSTELLATION BRANDS, INC.",
     {"William A Newlands": {"President": "2026-04-13", "CEO": "2026-04-13"}}),
    ("two ends in one sentence, each with a day",
     "(b) In connection with the appointment of Pete Suerken as President, U.S. of the Company, effective July 22, 2025 (the "
     "“Effective Date”), Abigail E. Pringle will cease to be President, U.S. of the Company as of the Effective Date and on "
     "July 21, 2025, her employment with the Company was terminated, without cause, effective as of August 15, 2025.",
     ["Abigail E. Pringle"], "Wendy's Co", {"Abigail E. Pringle": {OTHER_OFFICE: "2025-07-22", None: "2025-08-15"}}),
    ("at once: the day of the sentence",
     "On March 23, 2026, Ms. Falberg informed the Company of her decision to resign from the Board, effective immediately.",
     ["Kathryn E Falberg"], "Trade Desk, Inc.", {"Kathryn E Falberg": {"Director": "2026-03-23"}}),
    ("it has happened: the day of the sentence",
     "On March 17, 2025, James E. Meyer resigned as a member of our Board of Directors.",
     ["James E Meyer"], "SIRIUS XM HOLDINGS INC.", {"James E Meyer": {"Director": "2025-03-17"}}),
    ("it has happened, on no day the text gives",
     "Mr. Kirkhorn stepped down as of August 4, after a thirteen-year tenure with the company, the last four years of which he "
     "has served as Master of Coin and Chief Financial Officer.",
     ["Zachary Kirkhorn"], "TESLA MOTORS INC", {"Zachary Kirkhorn": {None: "2099-01-01"}}),
    ("it has happened, but a meeting decides the day",
     "On May 4, 2026, Jane Roe resigned from the Board, effective as of the 2026 annual meeting of stockholders.",
     ["Jane Roe"], None, {}),
    ("what is told by an end is not on its day",
     "On May 4, 2026, Jane Roe, a director until she resigned, was thanked by the Board.", ["Jane Roe"], None, {}),
    ("a day the sentence only starts from",
     "Since May 4, 2020, Jane Roe has served as Treasurer and has now resigned.", ["Jane Roe"], None,
     {"Jane Roe": {None: "2099-01-01"}}),
    ("what else begins has its own day",
     "On May 4, 2026, Jane Roe resigned from the Board and was appointed Chief Executive Officer of the Company, effective "
     "June 1, 2026.",
     ["Jane Roe"], None, {"Jane Roe": {"Director": "2026-05-04"}}),
    ("a stated day beats the day of the announcement",
     "On December 31, 2025, Cathy Friedman resigned as a director. Ms. Friedman’s resignation as a director of the Fund is "
     "effective as of January 1, 2026.",
     ["Cathy Friedman"], "Altaba Inc.", {"Cathy Friedman": {"Director": "2026-01-01"}}),
    ("the earliest of two stated days",
     "Mr. Roe will resign as Treasurer effective June 30, 2026. Mr. Roe will resign as Treasurer effective May 31, 2026.",
     ["John Roe"], None, {"John Roe": {OTHER_OFFICE: "2026-05-31"}}),
    ("said on one day, effective on another",
     "Ms. Roe notified the Company of her resignation from the Board on May 4, 2026, effective June 30, 2026.",
     ["Jane Roe"], None, {"Jane Roe": {"Director": "2026-06-30"}}),
    ("the successor has no name", "The new Principal Accounting Officer succeeds Chris Kondo.", ["Chris Kondo"], "APPLE INC",
     {"Chris Kondo": {None: "2099-01-01"}}),
    ("two seats, a day for one of them",
     "On May 4, 2026, John Doe resigned as Treasurer. Mr. Doe will retire from the Board effective June 30, 2026.",
     ["John Doe"], None, {"John Doe": {OTHER_OFFICE: "2026-05-04", "Director": "2026-06-30"}}),
)
def test_the_day_is_the_one_that_belongs_to_the_word(text, names, issuer, expected):
    assert _read(text, *names, issuer=issuer) == expected


# ── What is left ─────────────────────────────────────────────────────────────

@_cases(
    ("behind a legal form with a full stop",
     "Effective as of June 1, 2023, Samuel Altman resigned from the Expedia Group, Inc. (the “Company”) Board of Directors (the "
     "“Board”).",
     ["Samuel H. Altman"], "Expedia Group, Inc.", {"Samuel H. Altman": {"Director": "2023-06-01"}}),
    ("before a legal form with a full stop",
     "Brian J. Doerger, Vice President, Chief Accounting Officer of eBay Inc. (the “Company”) will step down from his role "
     "effective March 31, 2023.",
     ["Brian J. Doerger"], "EBAY INC", {"Brian J. Doerger": {None: "2023-03-31"}}),
    ("p.m. ends no sentence, and the day stands before the posts",
     "On November 11, 2024, Brian Mitts resigned effective as of 11:59 p.m. Central Time on December 31, 2024 from his positions "
     "as Chief Financial Officer, Executive VP-Finance, Secretary and Treasurer of NexPoint Residential Trust, Inc. (the "
     "“Company”) and from all officer, director and other positions of the Company’s subsidiaries.",
     ["Brian Mitts"], "NexPoint Residential Trust, Inc.", {"Brian Mitts": {"CFO": "2024-12-31", "Director": "2024-12-31"}}),
    ("the chair of the board, not the seat on it",
     "Eric Brandt, the current Chairman of the Board, has elected to step down from his position as Chairman of the Board "
     "effective December 31, 2021.",
     ["Eric Brandt"], "Altaba Inc.", {"Eric Brandt": {"Chairman": "2021-12-31"}}),
    ("the board and its committees",
     "On July 2, 2026, Jeffrey Rhodes notified the LifeStance Health Group, Inc. (the “Company”) board of directors (the “Board”) "
     "of his resignation from the Board and all of its committees, effective immediately.",
     ["Jeffrey K. Rhodes"], "LifeStance Health Group, Inc.", {"Jeffrey K. Rhodes": {"Director": "2026-07-02"}}),
    ("one office of several",
     "Mark A. Nelson, currently Chevron’s Vice Chairman and Executive Vice President of Oil, Products & Gas, will remain Vice "
     "Chairman with responsibility for Strategy and Business Development in addition to his corporate duties, and will no longer "
     "serve as Executive Vice President, Oil, Products & Gas, in each case, effective January 1, 2027.",
     ["Mark A Nelson"], "CHEVRON CORP", {"Mark A Nelson": {OTHER_OFFICE: "2027-01-01"}}),
    ("a rank and the company: everything",
     "On June 5, 2014, Pzena Investment Management, Inc. (the “Company) announced that Antonio DeSpirito, III has submitted his "
     "notice of intent to resign as Executive Vice President of the Company, effective June 27, 2014.",
     ["Antonio DeSpirito III"], "Pzena Investment Management, Inc.", {"Antonio DeSpirito III": {None: "2014-06-27"}}),
    ("a rank with a task: that office",
     "On August 11, 2025, Cogent Communications Holdings, Inc. (the “Company”) was notified by James Bubeck of his intent to "
     "retire as Vice President of Global Sales and Chief Revenue Officer of the Company, effective September 2, 2025.",
     ["James Bubeck"], "COGENT COMMUNICATIONS HOLDINGS, INC.", {"James Bubeck": {OTHER_OFFICE: "2025-09-02"}}),
    ("the company by its name: everything",
     "(b) As of June 3, 2021, Jerome Guillen, President, Tesla Heavy Trucking, of Tesla, Inc. (“ Tesla ”), departed Tesla.",
     ["Jerome M Guillen"], "TESLA MOTORS INC", {"Jerome M Guillen": {None: "2021-06-03"}}),
    ("the board at one meeting, the employment on a day",
     "In connection with the foregoing transition, David A. Brandon has informed the Company that he will not stand for "
     "re-election to the Board at the Company’s 2027 annual meeting of shareholders and will retire from the Board and his "
     "employment with the Company effective as of the expiration of his current term on or about April 27, 2027.",
     ["David Brandon"], "DOMINOS PIZZA INC", {"David Brandon": {"Director": "2027-04-27", None: "2027-04-27"}}),
    ("a managing director is not on the board",
     "Ms. Roe will step down as managing director effective May 4, 2026.", ["Jane Roe"], None, {"Jane Roe": {None: "2026-05-04"}}),
    ("a successor without an office: every seat",
     "Mr. Denny succeeds Dione R. Sturgeon, who assumed the role of Vice President, Treasurer and Tax of Valvoline.",
     ["Dione Sturgeon"], "VALVOLINE INC", {"Dione Sturgeon": {None: "2099-01-01"}}),
    ("a successor, and the office the sentence names",
     "Mr. Byrne succeeds Michael Comparato, who resigned as the Company’s Chief Executive Officer on September 15, 2026.",
     ["Michael Comparato"], "Franklin BSP Realty Trust, Inc.", {"Michael Comparato": {"CEO": "2026-09-15"}}),
    ("the title right behind the successor's name",
     "On May 4, 2026, the Board appointed Jane Roe President and Chief Executive Officer, effective June 1, 2026, to succeed John Doe.",
     ["Jane Roe", "John Doe"], None, {"John Doe": {"President": "2026-06-01", "CEO": "2026-06-01"}}),
    ("director and chairman",
     "On May 4, 2026, John Doe tendered his resignation from his positions as director and Chairman, effective June 30, 2026.",
     ["John Doe"], None, {"John Doe": {"Director": "2026-06-30", "Chairman": "2026-06-30"}}),
)
def test_what_is_left_is_what_the_item_names(text, names, issuer, expected):
    assert _read(text, *names, issuer=issuer) == expected


@_cases(
    ("on the board",
     "Mr. Rush served as President & Chief Executive Officer since November 2022 and is retiring after 25 years of dedicated "
     "service to the Company, effective November 6, 2024. Mr. Rush will remain on the Builders FirstSource Board of Directors "
     "and continue as a special advisor to the Company through March 2025 to ensure a smooth transition.",
     ["David E Rush"], "Builders FirstSource, Inc.", {"David E Rush": {EVERY_OFFICE: "2024-11-06"}}),
    ("a member of the board",
     "On April 30, 2026, Vicki Hollub, President and Chief Executive Officer (“CEO”) of Occidental Petroleum Corporation "
     "(“Occidental”), informed the Board of Directors of Occidental (the “Board”) of her decision to retire, effective as of "
     "June 1, 2026 (the “Transition Date”). Following her retirement as President and CEO, Ms. Hollub, who was elected as a "
     "member of the Board at Occidental’s 2026 Annual Meeting of Shareholders, will continue to serve as a member of the Board.",
     ["Vicki A. Hollub"], "OCCIDENTAL PETROLEUM CORP /DE/", {"Vicki A. Hollub": {EVERY_OFFICE: "2026-06-01"}}),
    ("a vice chairman",
     "On May 16, 2023, Todd F. Clossin, President and Chief Executive Officer of Wesbanco, Inc. (the “Company”), informed the "
     "Company of his intention to retire from employment with the Company effective August 1, 2023. Following his retirement, Mr. "
     "Clossin will continue as a Vice Chairman of the Board of Directors and will serve on its Executive Committee.",
     ["Todd Clossin"], "WESBANCO INC", {"Todd Clossin": {EVERY_OFFICE: "2023-08-01"}}),
    ("a member until a later day",
     "Ms. Roe will retire effective June 30, 2026. Ms. Roe will continue to serve as a director until December 31, 2026.",
     ["Jane Roe"], None, {"Jane Roe": {EVERY_OFFICE: "2026-06-30"}}),
    ("only until the same day",
     "Ms. Roe will retire effective June 30, 2026. Ms. Roe will continue to serve as a director until June 30, 2026.",
     ["Jane Roe"], None, {"Jane Roe": {None: "2026-06-30"}}),
    ("only until then",
     "Ms. Roe will retire effective June 30, 2026. Ms. Roe will continue to serve as a director until her retirement.",
     ["Jane Roe"], None, {"Jane Roe": {None: "2026-06-30"}}),
    ("a consultant to the board is not on it",
     "Mr. Doe will retire effective May 14, 2026. Mr. Doe will serve as a consultant to Altria and its Board of Directors "
     "following his retirement.",
     ["John Doe"], None, {"John Doe": {None: "2026-05-14"}}),
    ("nor is a managing director",
     "Mr. Doe will retire effective May 14, 2026. Mr. Doe will become a managing director of a bank.",
     ["John Doe"], None, {"John Doe": {None: "2026-05-14"}}),
    ("nor whom a formula names",
     "Ms. Roe will retire effective June 30, 2026. There are no family relationships between Ms. Roe and any director or person "
     "nominated or chosen to become a director of the Company.",
     ["Jane Roe"], None, {"Jane Roe": {None: "2026-06-30"}}),
    ("on the board, and a colleague named behind",
     "Ms. Roe will retire effective June 30, 2026. Ms. Roe will continue to serve as a director beside Mr. Doe.",
     ["Jane Roe", "John Doe"], None, {"Jane Roe": {EVERY_OFFICE: "2026-06-30"}}),
    ("somebody else's seat",
     "Ms. Roe will retire effective June 30, 2026. Mr. Doe will continue to serve as a director.",
     ["Jane Roe", "John Doe"], None, {"Jane Roe": {None: "2026-06-30"}}),
)
def test_who_retires_may_stay_on_the_board(text, names, issuer, expected):
    assert _read(text, *names, issuer=issuer) == expected


@pytest.mark.parametrize("goes_on, ends", [
    ("will transition from Chief Executive Officer to Executive Chairman", {"CEO"}),
    ("will transition from his role as Chief Executive Officer to the role of Executive Chairman", {"CEO"}),
    ("will transition from President and Chief Operating Officer to President and Chief Executive Officer", {"COO"}),
    ("will transition from that role to Chairman of the Board", {EVERY_OFFICE}),
    ("will transition from his role as Chief Financial Officer to chair of the Audit Committee", {"CFO"}),
    ("will step down as Chief Executive Officer and serve as Executive Chairman of the Board", {"CEO"}),
    ("will step down as Chief Executive Officer to serve as Executive Chairman of the Board", {"CEO"}),
    ("will step down as Chief Executive Officer and will move into the role of Executive Chair", {"CEO"}),
    ("resigned as Chief Executive Officer but not as a director", {"CEO"}),
    ("resigned as Chief Executive Officer and retains the position of Chairman of the Board", {"CEO"}),
    ("resigned as Chief Executive Officer while keeping his seat on the Board of Directors", {"CEO"}),
    ("will cease to serve as Chief Executive Officer", {"CEO"}),
])
def test_the_next_post_is_not_left(goes_on, ends):
    assert _read(f"Effective June 30, 2026, John Doe {goes_on}.", "John Doe") == {"John Doe": {role: "2026-06-30" for role in ends}}


@_cases(
    ("a new post, effective the same day, for the successor",
     "On April 20, 2026, Apple Inc. (“Apple”) announced that Tim Cook will transition from his role as Chief Executive Officer to "
     "Executive Chair of Apple’s Board of Directors (the “Board”), effective September 1, 2026 (the “Transition Date”). On April "
     "17, 2026, the Board appointed John Ternus, Apple’s Senior Vice President of Hardware Engineering, as Chief Executive "
     "Officer and a member of the Board, in each case effective on the Transition Date.",
     ["Timothy D Cook", "John Ternus"], "APPLE INC", {"Timothy D Cook": {"CEO": "2026-09-01"}}),
    ("until a meeting whose day the item does not give",
     "(b) On June 2, 2026, Reid Hoffman, a member of the Board of Directors of Microsoft Corporation (the “Company”) since 2017, "
     "informed the Company of his decision not to stand for re-election at the Company’s 2026 annual shareholder meeting (the "
     "“Annual Meeting”). Mr. Hoffman will continue to serve as a director until the Annual Meeting.",
     ["Reid Hoffman"], "MICROSOFT CORP", {}),
    ("each lettered paragraph is about its own person",
     "a) Mr. Roe resigned effective March 1, 2026. b) Ms. Doe was appointed Chief Financial Officer effective March 1, 2026. (c) "
     "Mr. Poe was elected a director.",
     ["Richard Roe", "Jane Doe", "Edgar Poe"], None, {"Richard Roe": {None: "2026-03-01"}}),
    ("a surname in another name", "On May 1, 2026, the Company's head of Cook County operations resigned.",
     ["Timothy D Cook"], "APPLE INC", {}),
)
def test_what_the_first_reader_knew(text, names, issuer, expected):
    assert _read(text, *names, issuer=issuer) == expected


# ── The rest ─────────────────────────────────────────────────────────────────

_REAL = json.loads((Path(__file__).parent / "fixtures" / "8k_item_502_sentences.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("item", _REAL, ids=[f"{i['issuer'][:30]} {i['reported']}" for i in _REAL])
def test_real_items(item):
    """Of 713 real items the few, cut to the sentences that decide, in which a
    word or a condition of the reader does something the cases above do not show."""
    read = _read(item["text"], *item["names"], issuer=item["issuer"], reported=item["reported"])
    assert {who: {role or "every seat": day for role, day in seats.items()} for who, seats in read.items()} == item["leaves"]


@pytest.mark.parametrize("said, elsewhere", [("in May 2026", False), ("in 2026", False), ("in April 2026", True), ("in 2025", True)])
def test_what_was_over_before_the_report_was_elsewhere(said, elsewhere):
    read = _read(f"Ms. Roe retired {said} after thirty years.", "Jane Roe", reported="2026-05-10")
    assert read == ({} if elsewhere else {"Jane Roe": {None: "2026-05-10"}})


def test_without_the_company_s_name_no_other_company_is_known():
    assert _read("On May 4, 2026, Ms. Roe retired from Widgets Inc.", "Jane Roe") == {"Jane Roe": {None: "2026-05-04"}}


@_cases(
    ("nobody of ours in the sentence, only \"his\"", "In connection with his resignation, the Company will pay a severance.",
     ["John Doe"], None, {}),
    ("a listed name without a surname", "On May 4, 2026, Ms. Roe resigned.", ["Roe", "", "Jane Roe"], None, {"Jane Roe": {None: "2026-05-04"}}),
    ("another firm, no year said", "Ms. Roe retired as a partner of Example & Sons LLP.", ["Jane Roe"], "Widgets Corp", {}),
    ("somebody else is named behind the new post",
     "Effective June 30, 2026, Ms. Roe will transition from Chief Executive Officer to Executive Chair and Mr. Doe will succeed her.",
     ["Jane Roe", "John Doe"], None, {"Jane Roe": {"CEO": "2026-06-30"}}),
    ("the day a post began, in the sentence before",
     "The Board appointed Jane Roe as Vice Chair, effective January 1, 2026. Ms. Roe resigned as President.",
     ["Jane Roe"], None, {"Jane Roe": {"President": "2099-01-01"}}),
    ("first without a day, then from everything on one",
     "Ms. Roe resigned as President. Ms. Roe will leave the Company effective September 30, 2026.",
     ["Jane Roe"], None, {"Jane Roe": {None: "2026-09-30"}}),
)
def test_what_is_easily_overlooked(text, names, issuer, expected):
    assert _read(text, *names, issuer=issuer) == expected


def test_the_sentence_is_kept_with_what_was_read():
    [d] = leavers("Nothing here. On March 17, 2025, James E. Meyer resigned as a member of our Board of Directors. Nor here.",
                  ["James E Meyer"], "2025-03-20")
    assert d == {"name": "James E Meyer", "until": "2025-03-17", "role": "Director",
                 "sentence": "On March 17, 2025, James E. Meyer resigned as a member of our Board of Directors."}


def test_the_earliest_comes_first():
    text = ("Ms. Roe will resign as Treasurer effective December 31, 2026. Ms. Roe will resign from the Board effective "
            "May 31, 2026.")
    assert [d["until"] for d in leavers(text, ["Jane Roe"], None)] == ["2026-05-31", "2026-12-31"]


@pytest.mark.parametrize("text", ["Ms. Roe resigned from the Board.", "Ms. Roe resigned from the Board in 2026."])
def test_an_event_on_no_day_and_no_report_day_is_nothing(text):
    assert leavers(text, ["Jane Roe"], None) == []


@pytest.mark.parametrize("text", [
    "Ms. Roe resigned as " + "Audit Compensation Nominating Member and Chair " * 1000,
    "the resignation of " * 3000 + "Ms. Roe",
    "Ms. Roe, " * 4000 + "and Mr. Doe resigned on May 2, 2025.",
    "Ms. Roe resigned as " + "Executive Senior Group " * 2000 + "Vice President",
])
def test_a_text_that_is_no_prose_takes_no_time(text):
    start = time.monotonic()
    leavers(text, ["Jane Roe", "John Doe"], "2025-05-05", "Example Corp")
    assert time.monotonic() - start < 5
