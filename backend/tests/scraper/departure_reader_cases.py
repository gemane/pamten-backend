"""Pieces of real Item 5.02s with the answers a model should give to them, written here by the text. No model was asked.

Each: the company's names, the day of the report, the people we list, the text, the answer, and what is read then:
{who: {role: (day, whether the model's name stands at it)}}. ``OURS`` holds what our own reader makes of the same text."""
from app.scraper import departure_reader as dr
from app.scraper.officer_title import EVERY_OFFICE, OTHER_OFFICE

MODEL = dr.MIN_MODEL
URL = "https://www.sec.gov/Archives/edgar/data/1650164/000165016426000123/tost-20261028.htm"


def leaves(name, quote, day=None, posts=(), keeps=(), everything=False, open=False):
    """One entry of an answer."""
    return {"name": name, "everything": everything, "posts": list(posts), "keeps": list(keeps), "day": day, "open": open, "quote": quote}


def answered(text, reported, leaving=(), others=(), company="Example Corp", url=URL, model=MODEL):
    """The record of a filing as the bucket keeps it, with one answer in force."""
    said = {"model": model, "prompt": dr.PROMPT_VERSION, "asked_at": "2026-12-30T12:00:00+00:00", "input_tokens": 1_900, "output_tokens": 300,
            "leaving": list(leaving), "others": list(others)}
    return {"v": dr.RECORD_VERSION, "url": url, "link": url.rsplit("/", 1)[0] + "/0001650164-26-000123-index.htm", "form": "8-K",
            "filed": reported, "reported": reported, "cik": "1650164", "company": company, "text": text, "answers": [said], "answer": said}


TOAST = (
    "On October 28, 2026, Elena Gomez notified the Company of her decision to step away as the Company’s President and Chief Financial "
    "Officer, effective December 31, 2026 (the “Effective Date”). Ms. Gomez’s resignation was not due to any disagreement relating to the "
    "Company’s management, policies or practices. Following the Effective Date, Ms. Gomez will continue to serve in an advisory role as a "
    "non-executive employee of the Company through July 2, 2027. On October 28, 2026, the Board of Directors (the “Board”) of the Company "
    "appointed Michael Senno, the Company’s current Senior Vice President of Finance, to succeed Ms. Gomez as the Company’s Chief Financial "
    "Officer and the principal financial officer, effective January 1, 2027.")
GOMEZ = [
    leaves("Elena Gomez", "On October 28, 2026, Elena Gomez notified the Company of her decision to step away as the Company’s President and "
           "Chief Financial Officer, effective December 31, 2026", "December 31, 2026", ["President and Chief Financial Officer"]),
    leaves("Elena Gomez", "Ms. Gomez will continue to serve in an advisory role as a non-executive employee of the Company through July 2, 2027.",
           "July 2, 2027", everything=True)]
EVE = (
    "On Ju ly 31 , 2023, the Board of Directors (the “ Board ” ) of Eve Holding, Inc. (the “ Company ” ) appointed Johann Bordais as the "
    "Company ’ s Chief Executive Officer, effective September 1, 2023. Gerard J. DeMuro and André Duarte Stein will continue to serve as the "
    "Company’s Co-Chief Executive Officers until September 1, 2023, at which time they will each transition to new roles with the Company. "
    "Mr. DeMuro will serve as Executive Vice President of Corporate Development through the end of October 2023 , and Mr. Stein will serve "
    "as Chief Strategy Officer in the United States.")
_CO_CHIEFS = ("Gerard J. DeMuro and Andre Duarte Stein will continue to serve as the Company's Co-Chief Executive Officers until September 1, 2023, "
              "at which time they will each transition to new roles with the Company.")

CASES = {
    "a nickname in the middle of the name": (
        "LINKEDIN CORP LINKEDIN LTD", "2014-08-19", ["Dipchand Nishar", "Jeff Weiner"],
        "On August 19, 2014, Dipchand “Deep” Nishar, Senior Vice President, Products and User Experience of LinkedIn Corporation (the “Company”) "
        "informed the Company that he would resign from the Company, effective October 3, 2014.",
        [leaves("Dipchand “Deep” Nishar", "Dipchand “Deep” Nishar, Senior Vice President, Products and User Experience of LinkedIn Corporation (the "
                "“Company”) informed the Company that he would resign from the Company, effective October 3, 2014.", "October 3, 2014",
                ["Senior Vice President, Products and User Experience"], everything=True)], [],
        {"Dipchand Nishar": {None: ("2014-10-03", True)}}),
    "a wording our rules do not know": (
        "ONEOK INC /NEW/", "2022-12-27", ["Robert F Martinovich"],
        "On December 27, 2022, Robert F. Martinovich, Executive Vice President and Chief Administrative Officer and a named executive officer in our "
        "most recent proxy statement notified us that the effective date of his retirement will be December 31, 2022.",
        [leaves("Robert F. Martinovich", "Robert F. Martinovich, Executive Vice President and Chief Administrative Officer and a named executive officer "
                "in our most recent proxy statement notified us that the effective date of his retirement will be December 31, 2022.",
                "December 31, 2022", ["Executive Vice President and Chief Administrative Officer"], everything=True)], [],
        {"Robert F Martinovich": {None: ("2022-12-31", True)}}),
    "no day yet": (
        "ONEOK INC /NEW/", "2022-02-16", ["Robert F Martinovich"],
        "On February 16, 2022, Robert F. Martinovich, Executive Vice President and Chief Administrative Officer and a named executive officer in our "
        "most recent proxy statement, provided notice of his intention to retire. Mr. Martinovich will remain in his current role until a successor "
        "is named, including any necessary transition period.",
        [leaves("Robert F. Martinovich", "Robert F. Martinovich, Executive Vice President and Chief Administrative Officer and a named executive officer "
                "in our most recent proxy statement, provided notice of his intention to retire.", None,
                ["Executive Vice President and Chief Administrative Officer"], everything=True, open=True)], [],
        {}),
    "two of one office, their next posts, and spaces inside the words": (
        "Eve Holding, Inc. Zanite Acquisition Corp.", "2023-07-31", ["Andre Duarte Stein", "Gerard J Demuro", "Johann Bordais"], EVE,
        [leaves("Gerard J. DeMuro", _CO_CHIEFS, "September 1, 2023", ["Co-Chief Executive Officers"], ["Executive Vice President of Corporate Development"]),
         leaves("André Duarte Stein", _CO_CHIEFS, "September 1, 2023", ["Co-Chief Executive Officers"], ["Chief Strategy Officer"])], ["Johann Bordais"],
        {"Andre Duarte Stein": {"CEO": ("2023-09-01", True)}, "Gerard J Demuro": {"CEO": ("2023-09-01", True)}}),
    "a post now, the company later": (
        "Toast, Inc.", "2026-10-28", ["Aman Narang", "Elena Gomez"], TOAST, GOMEZ, ["Michael Senno"],
        {"Elena Gomez": {"CFO": ("2026-12-31", True), "President": ("2026-12-31", True), None: ("2027-07-02", True)}}),
    "gone as an officer, still on the board": (
        "PBF Energy Inc.", "2025-03-10", ["Thomas J. Nimbley"],
        "On March 10, 2025, in connection with the transition of Executive Chairman Thomas J. Nimbley to the role of non-executive Chairman of the Board "
        "of Directors of PBF Energy Inc. (“PBF Energy”), a Non-Renewal Notice was provided by the Company to Mr. Nimbley advising him that the Employment "
        "Agreement will terminate upon the expiration of the Stated Term on June 30, 2025. As of that date, Mr. Nimbley will cease employment with PBF "
        "Energy and its subsidiaries but, subject to his re-election as a director at the 2025 Annual Meeting of Stockholders, will continue to serve on the Board.",
        [leaves("Thomas J. Nimbley", "As of that date, Mr. Nimbley will cease employment with PBF Energy and its subsidiaries", "June 30, 2025",
                ["Executive Chairman"], ["non-executive Chairman of the Board"], everything=True)], [],
        {"Thomas J. Nimbley": {EVERY_OFFICE: ("2025-06-30", True)}}),
    "one job of several without a name in the graph": (
        "Symbotic Inc. SVF Investment Corp. 3", "2022-06-20", ["Jacob Michael Gearwar"],
        "On June 20, 2022, Symbotic Inc. (the “Company”) appointed Santhosh P. Daniel to the position of Vice President and Controller, effective as of "
        "June 20, 2022. Upon the effective date of Mr. Daniel’s appointment, Jacob Gearwar will no longer serve as the Company’s principal accounting "
        "officer or Controller but continues to serve in his current role as the Company’s Vice President, Finance and Assistant Treasurer.",
        [leaves("Jacob Gearwar", "Jacob Gearwar will no longer serve as the Company’s principal accounting officer or Controller", "June 20, 2022",
                ["principal accounting officer", "Controller"], ["Vice President, Finance and Assistant Treasurer"])], ["Santhosh P. Daniel"],
        {"Jacob Michael Gearwar": {"principal accounting officer": ("2022-06-20", True), "Controller": ("2022-06-20", True)}}),
    "it has happened, on no day of its own": (
        "REPUBLIC AIRWAYS HOLDINGS INC. MESA AIR GROUP INC", "2020-05-05", ["G Grant Lyon"],
        "On May 5, 2020, the Board of Directors (the “Board”) of Mesa Air Group, Inc. (the “Company”) appointed Daniel McHugh to the Board, effective May 5, "
        "2020, to fill the vacancy created by the departure of G. Grant Lyon, who chose not to stand for re-election at the Company’s 2020 annual meeting "
        "of shareholders held in February 2020.",
        [leaves("G. Grant Lyon", "the departure of G. Grant Lyon, who chose not to stand for re-election at the Company’s 2020 annual meeting of shareholders "
                "held in February 2020", None, ["the Board"])], ["Daniel McHugh"],
        {"G Grant Lyon": {"Director": ("2020-05-05", True)}}),
    "only if something else happens": (
        "Better Home & Finance Holding Co Aurora Acquisition Corp.", "2026-08-27", ["Hugh R Frater", "Vishal Garg"],
        "On August 27, 2026, Hugh Frater, a member of the Board of Directors (the “Board”) of Better Home & Finance Holding Company (the “Company”), informed "
        "the Company of his intention to resign from the Board in the event that Vishal Garg, the Company’s former Chief Executive Officer and a current "
        "director, assumes any executive role with the Company.",
        [], ["Hugh Frater", "Vishal Garg"], {}),
    "the day a successor begins": (
        "Bank of New York Mellon Corp", "2024-06-12", ["Bridget E. Engle"],
        "On June 18, 2024, The Bank of New York Mellon Corporation (the “Company”) announced that Leigh-Ann Russell will join the Company as Chief Information "
        "Officer and Global Head of Engineering with an expected effective start date of September 15, 2024. Ms. Russell will succeed Bridget Engle, Senior "
        "Executive Vice President, Chief Information Officer and Global Head of Engineering and a named executive officer of the Company. On June 12, 2024, "
        "the Company determined the terms of Ms. Engle’s departure consistent with the Company’s applicable policies.",
        [leaves("Bridget Engle", "Ms. Russell will succeed Bridget Engle, Senior Executive Vice President, Chief Information Officer and Global Head of "
                "Engineering and a named executive officer of the Company. On June 12, 2024, the Company determined the terms of Ms. Engle’s departure",
                "September 15, 2024", ["Senior Executive Vice President, Chief Information Officer and Global Head of Engineering"], everything=True)],
        ["Leigh-Ann Russell"], {"Bridget E. Engle": {None: ("2024-09-15", True)}}),
    "one of the two ends is ours as well": (
        "VERRA MOBILITY Corp Gores Holdings II, Inc.", "2026-09-28", ["Jonathan Keyser"],
        "On September 30, 2026, the Board of Directors (the “Board”) of Verra Mobility Corporation (the “Company”) appointed Jon Newhard as President and Chief "
        "Executive Officer of the Company, effective November 1, 2026 (the “Commencement Date”) and as a member of the Board, effective as of the same date. "
        "Effective immediately prior to the Commencement Date, Jon Keyser, the Company’s current Interim President and Chief Executive Officer, will no longer "
        "serve as the Company’s Interim President and Chief Executive Officer. Mr. Keyser will serve in an advisory role until December 31, 2026, unless "
        "earlier terminated.",
        [leaves("Jon Keyser", "Jon Keyser, the Company’s current Interim President and Chief Executive Officer, will no longer serve as the Company’s Interim "
                "President and Chief Executive Officer.", "November 1, 2026", ["Interim President and Chief Executive Officer"]),
         leaves("Jon Keyser", "Mr. Keyser will serve in an advisory role until December 31, 2026", "December 31, 2026", everything=True)], ["Jon Newhard"],
        {"Jonathan Keyser": {OTHER_OFFICE: ("2026-11-01", False), None: ("2026-12-31", True)}}),
    "both read alike": (
        "ALTABA INC. YAHOO INC", "2021-11-12", ["Eric Brandt", "Thomas McInerney"],
        "On November 12 , 2021, Thomas J. McInerney elected to step down from his position as Chief Executive Officer of Altaba Inc., a Delaware corporation "
        "(“Altaba” or the “Fund”), effective December 31, 2021. Mr. McInerney will remain a member of the Board of Directors of the Fund (the “Board”) and has "
        "been appointed to serve as Chairman of the Board effective January 1, 2022. Eric Brandt, the current Chairman of the Board, has elected to step down "
        "from his position as Chairman of the Board effective December 31, 2021. Mr. Brandt will remain a member of the Board and has been appointed Lead "
        "Independent Director, effective January 1, 2022.",
        [leaves("Thomas J. McInerney", "Thomas J. McInerney elected to step down from his position as Chief Executive Officer of Altaba Inc.",
                "December 31, 2021", ["Chief Executive Officer"], ["Chairman of the Board", "member of the Board"]),
         leaves("Eric Brandt", "Eric Brandt, the current Chairman of the Board, has elected to step down from his position as Chairman of the Board effective "
                "December 31, 2021.", "December 31, 2021", ["Chairman of the Board"], ["a member of the Board", "Lead Independent Director"])], [],
        {"Eric Brandt": {"Chairman": ("2021-12-31", False)}, "Thomas McInerney": {"CEO": ("2021-12-31", False)}}),
}
