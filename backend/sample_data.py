"""The sample data for a developer's own database: `python manage.py sample-data`.
What there is to see in it: docs/sample-data.md.

**Nobody in here exists.** The names are invented, and on 2026-12-28 neither the world register
of companies (GLEIF) nor the UK register nor EDGAR knew one of them. The numbers cannot exist
(`lei`, `cik`, `item`, the UK numbers beginning with ZZ), so nothing here can ever be taken for a
real company's, and a link to a register leads to its "not found" page.

The rows come first, the writing after them. It goes the way real data goes: the registers' part
is put into small files in the registers' own formats and read by the importers; the SEC's and
Wikidata's part is handed to the functions the scrapers write with. A change to a reader or a
writer shows here, and nobody outside is asked.

To see a case that is missing, add a row.
"""
from __future__ import annotations

import csv
import io
import json
import os
import uuid
import zipfile
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

#: the day the registers' files say they are of
FILE_DAY = "2026-12-01"


# ── Numbers that cannot exist ────────────────────────────────────────────────

def lei(key: str) -> str:
    """An LEI ends in two check digits from 02 to 98; these end in 00."""
    return f"SAMPLE{key:0<12}00"


def cik(n: int) -> str:
    """EDGAR counts its filers up and is at about 2,100,000."""
    return f"{9_999_999_900 + n}"


def item(n: int) -> str:
    """Wikidata counts its items up and is at about 140,000,000."""
    return f"Q{99_900_000_000 + n}"


# ── Places ───────────────────────────────────────────────────────────────────

#: city → country, state, the business register there (its code in GLEIF's list), postcode, latitude, longitude
PLACES = {
    "Wilmington": ("US", "US-DE", "RA000602", "19801", 39.7459, -75.5466),
    "Austin":     ("US", "US-TX", "RA000637", "78701", 30.2672, -97.7431),
    "New York":   ("US", "US-NY", "RA000628", "10001", 40.7506, -73.9972),
    "London":     ("GB", None, "RA000585", "EC1A 1ZZ", 51.5155, -0.0986),
    "York":       ("GB", None, "RA000585", "YO1 7ZZ", 53.9590, -1.0815),
    "Dublin":     ("IE", None, "RA000402", "D02 ZZ00", 53.3441, -6.2675),
    "Amsterdam":  ("NL", None, "RA000463", "1012 ZZ", 52.3728, 4.8936),
    "Rotterdam":  ("NL", None, "RA000463", "3011 ZZ", 51.9225, 4.4792),
    "Munich":     ("DE", None, "RA000304", "80331", 48.1374, 11.5755),
    "Stuttgart":  ("DE", None, "RA000351", "70173", 48.7784, 9.1800),
    "Chemnitz":   ("DE", None, "RA000224", "09111", 50.8322, 12.9252),
    "Graz":       ("AT", None, "RA000017", "8010", 47.0707, 15.4395),
    "Linz":       ("AT", None, "RA000017", "4020", 48.3059, 14.2862),
    "Lyon":       ("FR", None, "RA000189", "69001", 45.7676, 4.8344),
    "Wroclaw":    ("PL", None, "RA000484", "50-001", 51.1079, 17.0385),
    "Zurich":     ("CH", None, "RA000549", "8001", 47.3717, 8.5423),
    "Kyoto":      ("JP", None, "RA000412", "600-8001", 35.0036, 135.7681),
}


# ── The world register of companies (GLEIF) ──────────────────────────────────

def company(key: str, name: str, form: str | None, city: str, created: str, **more) -> dict:
    """A company with an LEI. ``form`` is its legal form's code in GLEIF's list. ``more``: `hq`
    (the city it is run from, when another), `number` (in its business register), `words` (the legal
    form as the record writes it: what tells a foundation), `latin` (its name in Latin letters),
    `formerly` + `renamed`, `state` (a proceeding and its day), `merged` (into whom, and the day),
    `dissolved` (the day)."""
    return {"key": key, "name": name, "form": form, "city": city, "created": created, **more}


COMPANIES = [
    # Tesselane, a listed group: the company to start with
    company("TESSELANE", "Tesselane Systems, Inc.", "XTIQ", "Wilmington", "2009-03-12", hq="Austin"),
    company("TESSEUROPE", "Tesselane Europe Holding B.V.", "54M6", "Amsterdam", "2012-05-07"),
    company("TESSGERMANY", "Tesselane Deutschland GmbH", "2HBR", "Munich", "2013-09-02"),
    company("TESSFRANCE", "Tesselane France SAS", "6CHY", "Lyon", "2015-01-19"),
    company("TESSUK", "Tesselane UK Limited", "H0PO", "London", "2012-11-30", number="ZZ100010"),
    company("QUENDREL", "Quendrel Robotics GmbH", "AXSB", "Graz", "2011-04-18"),
    company("TESSSENSORS", "テッセレーン砂森センサー株式会社", "T417", "Kyoto", "2021-10-01",
            latin="Tesselane Sunamori Sensors Co., Ltd."),
    # … and two of its holders
    company("VESPERHOLM", "Vesperholm Asset Management, Inc.", "XTIQ", "New York", "1987-06-15"),
    company("MERRIVANEAG", "Merrivane Bank AG", "MVII", "Zurich", "1969-02-11"),
    # Sunamori, whose legal names are Japanese
    company("SUNAMORI", "砂森電機株式会社", "T417", "Kyoto", "1948-10-01", latin="Sunamori Electric Co., Ltd."),
    company("SUNAMORISYS", "砂森システム株式会社", "T417", "Kyoto", "1986-04-01", latin="Sunamori Systems Co., Ltd."),
    # Grauwacker, a group a foundation holds: one company insolvent, one merged away, one dissolved
    company("GRAUSTIFTUNG", "Grauwacker-Stiftung", "V2YH", "Stuttgart", "1974-06-21", words="Stiftung"),
    company("GRAUWACKER", "Grauwacker Holding SE", "SGST", "Stuttgart", "1999-01-04",
            formerly="Grauwacker Industrie AG", renamed="2011-07-01"),
    company("GRAUMASCHINE", "Grauwacker Maschinenbau GmbH", "2HBR", "Stuttgart", "1951-03-29"),
    company("GRAUANTRIEB", "Grauwacker Antriebstechnik GmbH", "2HBR", "Chemnitz", "1992-08-10",
            state=("INSOLVENCY", "2026-09-14")),
    company("GRAUAUSTRIA", "Grauwacker Austria GmbH", "AXSB", "Linz", "2003-10-06"),
    company("GRAUPOLSKA", "Grauwacker Polska Sp. z o.o.", "O7XB", "Wroclaw", "2006-02-20"),
    company("LINDWURMTAL", "Lindwurmtal Werkzeuge GmbH", "2HBR", "Chemnitz", "1991-05-13",
            merged=("GRAUMASCHINE", "2022-08-31")),
    company("FENNIMARCH", "Fennimarch Pumpen GmbH", "2HBR", "Chemnitz", "1994-11-07", dissolved="2021-04-30"),
    # Ockelmoor, one group with two listed parents
    company("OCKELMOORPLC", "Ockelmoor plc", "B6ES", "London", "1929-09-02", number="ZZ100020"),
    company("OCKELMOORNV", "Ockelmoor N.V.", "B5PM", "Rotterdam", "1929-09-02"),
    company("OCKELENERGY", "Ockelmoor Energy B.V.", "54M6", "Rotterdam", "1964-04-17"),
    # the namesake of a company in the UK register
    company("NIGHTJARRE", "Nightjarre Trading Limited", "FHZY", "Dublin", "2016-03-22"),
]


def held(child: str, parent: str, kind: str, since: str, **more) -> dict:
    """``parent`` consolidates ``child`` in its accounts, as its "direct" or its "ultimate" parent.
    ``more``: `stake` in percent, `until`, `lapsed` (nobody keeps the record up to date any more)."""
    return {"child": child, "parent": parent, "kind": kind, "since": since, **more}


PARENTS = [
    held("TESSEUROPE", "TESSELANE", "direct", "2012-05-07"),
    held("TESSEUROPE", "TESSELANE", "ultimate", "2012-05-07"),
    *(row for child, since in (("TESSGERMANY", "2013-09-02"), ("TESSFRANCE", "2015-01-19"), ("TESSUK", "2012-11-30"))
      for row in (held(child, "TESSEUROPE", "direct", since), held(child, "TESSELANE", "ultimate", since))),
    held("QUENDREL", "TESSGERMANY", "direct", "2023-07-03"),
    held("QUENDREL", "TESSELANE", "ultimate", "2023-07-03"),
    held("TESSSENSORS", "SUNAMORI", "direct", "2021-10-01", stake=50.0),
    held("SUNAMORISYS", "SUNAMORI", "direct", "1986-04-01", stake=100.0),
    held("GRAUWACKER", "GRAUSTIFTUNG", "direct", "1999-01-04", stake=92.5),
    held("GRAUMASCHINE", "GRAUWACKER", "direct", "1999-01-04"),
    held("GRAUMASCHINE", "GRAUSTIFTUNG", "ultimate", "1999-01-04"),
    held("GRAUANTRIEB", "GRAUMASCHINE", "direct", "2001-06-01"),
    held("GRAUANTRIEB", "GRAUSTIFTUNG", "ultimate", "2001-06-01"),
    held("GRAUAUSTRIA", "GRAUWACKER", "direct", "2003-10-06"),
    held("GRAUPOLSKA", "GRAUAUSTRIA", "direct", "2006-02-20", lapsed=True),
    held("LINDWURMTAL", "GRAUWACKER", "direct", "2008-01-01", until="2022-08-31"),
    held("FENNIMARCH", "GRAUMASCHINE", "direct", "2004-07-01"),
    held("OCKELENERGY", "OCKELMOORNV", "direct", "1964-04-17"),
]

#: why a company names no parent, in GLEIF's words
NO_PARENT = [("GRAUSTIFTUNG", "NON_CONSOLIDATING"), ("VESPERHOLM", "NO_KNOWN_PERSON"),
             ("TESSELANE", "NO_KNOWN_PERSON"), ("NIGHTJARRE", "NATURAL_PERSONS")]


# ── The UK register of companies and its register of owners ──────────────────

#: number, name, category, status, founded, street, town, activity codes, (former name, its last day)
UK_COMPANIES = [
    ("ZZ100001", "TULLWICK PRESERVES LIMITED", "Private Limited Company", "Active", "14/02/2009",
     "5 Example Row", "York", ["10390 - Other processing and preserving of fruit and vegetables"],
     ("VALE AND TULLWICK JAMS LIMITED", "03/06/2014")),
    ("ZZ100002", "TULLWICK HOLDINGS LIMITED", "Private Limited Company", "Active", "09/01/2009",
     "5 Example Row", "York", ["64209 - Activities of other holding companies n.e.c."], None),
    ("ZZ100003", "NIGHTJARRE TRADING LIMITED", "Private Limited Company", "Active", "21/09/2017",
     "5 Example Row", "York", ["46900 - Non-specialised wholesale trade"], None),
    ("ZZ100004", "YARROWFEN NOMINEES LIMITED", "Private Limited Company", "Active", "30/10/2012",
     "5 Example Row", "York", ["99999 - Dormant Company"], None),
    ("ZZ100005", "TULLWICK ORCHARDS LIMITED", "Private Limited Company", "Active", "11/05/2015",
     "Mill Lane", "York", ["01240 - Growing of pome fruits and stone fruits"], None),
    ("ZZ100006", "TULLWICK HAULAGE LIMITED", "Private Limited Company", "Liquidation", "02/08/2016",
     "Mill Lane", "York", ["49410 - Freight transport by road"], None),
    ("ZZ100010", "TESSELANE UK LIMITED", "Private Limited Company", "Active", "30/11/2012",
     "20 Example Square", "London", ["62012 - Business and domestic software development"], None),
    ("ZZ100020", "OCKELMOOR PLC", "Public Limited Company", "Active", "02/09/1929",
     "1 Example Dock", "London", ["64209 - Activities of other holding companies n.e.c."], None),
]

#: who controls a UK company: number, owner, band in percent, notified, ceased. The owner is a company
#: (its name, its UK number or None) or a person of PEOPLE_UK.
UK_OWNERS = [
    ("ZZ100001", ("Tullwick Holdings Limited", "ZZ100002"), "50-to-75", "2016-04-06", None),
    ("ZZ100001", "samuel", "25-to-50", "2016-04-06", None),
    ("ZZ100002", "edith", "75-to-100", "2021-12-01", None),
    ("ZZ100002", "harold", "75-to-100", "2016-04-06", "2021-12-01"),
    ("ZZ100003", "samuel", "75-to-100", "2017-09-21", None),        # a second entry of one person: joined below
    ("ZZ100004", ("Tullwick Holdings Limited", "ZZ100002"), "75-to-100", "2016-04-06", None),
    ("ZZ100005", ("Tullwick Holdings Limited", "ZZ100002"), "75-to-100", "2016-04-06", None),
    ("ZZ100006", ("Tullwick Holdings Limited", "ZZ100002"), "75-to-100", "2016-08-02", None),
    ("ZZ100010", ("Tesselane Europe Holding B.V.", None), "75-to-100", "2016-04-06", None),
]

#: forename, surname, month and year of birth, nationality
PEOPLE_UK = {
    "samuel": ("Samuel", "Okonjo-Vail", 4, 1968, "British"),
    "edith": ("Edith", "Tullwick-Marsh", 11, 1959, "British"),
    "harold": ("Harold", "Tullwick-Marsh", 2, 1931, "British"),
    "priya": ("Priya Anand", "Ketteridge-Moss", 8, 1972, "Irish"),
}

#: the directors of Tullwick Preserves: who, appointed, resigned
UK_OFFICERS = [("samuel", "2014-02-10", None), ("edith", "2009-02-14", None), ("priya", "2020-10-01", None),
               ("harold", "2009-02-14", "2021-11-30")]


# ── What was filed with the SEC ──────────────────────────────────────────────

#: people who file there: name, number, the day of their last report
PEOPLE = {
    "mara": ("Mara Brennigan-Voss", 1, "2026-06-03"), "tobias": ("Tobias Etcheverry-Quade", 2, "2023-05-12"),
    "ines": ("Ines Ashgrove-Tull", 3, "2026-03-17"), "desmond": ("Desmond Varnhagen-Pryce", 4, "2025-06-02"),
    "priya": ("Priya Anand Ketteridge-Moss", 5, "2026-05-20"),
}
#: companies that file there: name, number, country, the key of their LEI
FILERS = {
    "tesselane": ("Tesselane Systems, Inc.", 21, "US", "TESSELANE"),
    "vesperholm": ("Vesperholm Asset Management, Inc.", 22, "US", "VESPERHOLM"),
    "merrivane": ("Merrivane Bank AG", 23, "CH", "MERRIVANEAG"),
    "corvantic": ("Corvantic Capital Management LP", 24, "US", None),
    "pellworth": ("Pellworth Global Investors LLC", 25, "US", None),
    "yarrowfen": ("Yarrowfen Partners Fund LP", 26, "KY", None),
    "torvalind": ("Torvalind Growth Fund LP", 27, "US", None),
    "trust": ("Brennigan-Voss Family Trust", 28, "US", None),
}
#: SIC code, title — the SEC's word on what a filer does
ACTIVITY = {"tesselane": ("7372", "Services-Prepackaged Software"), "vesperholm": ("6282", "Investment Advice"),
            "merrivane": ("6029", "Commercial Banks, NEC")}

#: positions at Tesselane: who, position, since, until. The last one ends on a day that was announced.
POSITIONS = [
    ("mara", "Chief Executive Officer", "2009-03-12", None), ("mara", "Chairman of the Board", "2016-05-02", None),
    ("tobias", "Chief Technology Officer", "2009-03-12", "2024-11-19"),
    ("ines", "Chief Financial Officer", "2025-02-03", None),
    ("desmond", "Chief Financial Officer", "2016-04-04", "2025-02-03"),
    ("priya", "Director", "2019-05-22", None), ("desmond", "Director", "2016-04-04", "2031-05-31"),
]

SHARES_A = 412_000_000      # Tesselane's Class A shares outstanding
#: what holders reported of Tesselane's Class A shares, oldest first: who, form, day, percent, what else
STATEMENTS = [
    ("torvalind", "13G", "2019-02-14", 7.8, {}),
    ("torvalind", "13G/A", "2023-02-10", 0.0, {"until": "2022-12-31"}),               # sold
    ("corvantic", "13G", "2022-02-14", 5.6, {}),
    ("corvantic", "13G/A", "2026-02-13", 4.1, {"final_report": "2025-12-31"}),        # its last report
    ("vesperholm", "13G", "2022-02-09", 5.2, {}),
    ("vesperholm", "13G/A", "2024-02-13", 7.4, {}),
    ("vesperholm", "13G/A", "2026-02-12", 9.1, {"co_filers": [
        {"name": "Vesperholm Fund Advisors LLC", "type": "IA"},
        {"name": "Vesperholm Trust Company", "type": "BK", "shares": 8_240_000, "percent": 2.0}]}),
    ("pellworth", "13G/A", "2026-02-11", 5.0, {"stake_is_upper_bound": True}),        # "less than 5 %"
    ("yarrowfen", "13G", "2025-08-08", 9.9, {"held": 3.2}),                           # the rest are warrants
]
#: the shares insiders reported with it: who, shares
INSIDERS = [("mara", 46_350_000), ("ines", 84_300)]

#: the companies Tesselane's annual report lists: name, country, state
SUBSIDIARIES = [
    ("Tesselane Cloud LLC", "US", "US-DE"), ("Tesselane Federal LLC", "US", "US-VA"),
    ("Tesselane Payments, Inc.", "US", "US-NY"), ("Tesselane Canada Inc.", "CA", "CA-ON"),
    ("Tesselane Brasil Ltda.", "BR", None), ("Tesselane India Private Limited", "IN", None),
    ("Tesselane Singapore Pte. Ltd.", "SG", None), ("Tesselane Japan K.K.", "JP", None),
    ("Tesselane Mexico S. de R.L. de C.V.", "MX", None),
]


def edgar(who: int, document: str) -> str:
    """The address a filing would have. There is no such filer, so there is no such page."""
    return f"https://www.sec.gov/Archives/edgar/data/{cik(who)}/{document}"


# ── Wikidata: soft facts, and claims that draw nothing ───────────────────────

#: people: item, born, birthplace, died, what they are
WIKIDATA_PEOPLE = {
    "mara": (1, "1974-05-11", ("Tulsa", "US"), None, "American software entrepreneur"),
    "tobias": (2, "1971-09-30", ("Pau", "FR"), "2024-11-19", "French-American computer scientist"),
}
#: companies: item, label, the key of the LEI, founded, revenue, employees, as of, other names, what it is
WIKIDATA_COMPANIES = [
    (11, "Tesselane", "TESSELANE", 2008, 2.14e9, 8400, 2025, ["Tesselane Systems"], "American software company"),
    (12, "Sunamori Electric", "SUNAMORI", 1931, 6.9e9, 31200, 2025, ["Sunamori"], "Japanese electronics company"),
    (13, "Grauwacker", "GRAUWACKER", 1951, 1.3e9, 5600, 2024, [], "German machine builder"),
]

# ── Accounts ─────────────────────────────────────────────────────────────────

#: one account per level of rights, all with this password. It is no secret: the sample goes into a
#: database on the developer's own computer and into no other (`wrong_place`).
PASSWORD = "Tesselane-Sample-1"
ACCOUNTS = {"viewer@example.com": "viewer", "contributor@example.com": "contributor",
            "moderator@example.com": "moderator", "admin@example.com": "admin"}


# ═════════════════════════════════════════════════════════════════════════════
# Writing it
# ═════════════════════════════════════════════════════════════════════════════

def wrong_place() -> str | None:
    """Why the configured database is no place for the sample data, or None."""
    from app.config import settings
    host = urlsplit(settings.ARCADEDB_URL).hostname
    if host not in ("localhost", "127.0.0.1", "::1"):
        return f"the database is on {host}, and the sample data goes into a database on this computer only"
    if not settings.DEBUG:
        return "DEBUG is off, so this is no developer's setup"
    return None


def not_empty() -> str | None:
    """Beside real companies nobody could tell what is invented, so the database has to be empty."""
    from app.db.arcadedb import run_sql
    there = run_sql("SELECT count(*) AS n FROM Entity")[0]["n"]
    return (f"the database holds {there:,} companies already, and the sample data goes into an empty one. "
            "To start over: docker compose down -v, docker compose up -d --wait, python manage.py sample-data"
            ) if there else None


def already_there() -> bool:
    """Whether a run has finished here: the accounts are the last thing it writes."""
    from app.db.arcadedb import run_sql
    return bool(run_sql("SELECT email FROM User WHERE email = :e", {"e": list(ACCOUNTS)[-1]})
                and run_sql("SELECT id FROM Entity WHERE id = :id", {"id": f"lei:{lei('TESSELANE')}"}))


def write() -> dict:
    """Write everything, in the order a real database is filled; the number of rows per kind."""
    from app.config import settings
    from app.db.arcadedb import run_sql
    # whatever .env says: no step below may ask a register, or the geocoder, about what does not exist
    settings.SCRAPER_ENABLED = settings.GEOCODING_ENABLED = False
    with TemporaryDirectory() as folder:
        _gleif(folder)
        _uk(folder)
    _sec()
    _wikidata()
    _finish()
    _places()
    _reports()
    _accounts()
    return {kind: run_sql(f"SELECT count(*) AS n FROM {kind}")[0]["n"]
            for kind in ("Entity", "Person", "OWNS", "HAS_ROLE", "Claim", "User")}


# ── The registers' files ─────────────────────────────────────────────────────

def _v(value):
    """A value as GLEIF's JSON wraps it."""
    return {"$": value}


def _address(city: str, street: str) -> dict:
    country, _state, _register, postcode, _lat, _lng = PLACES[city]
    return {"FirstAddressLine": _v(street), "City": _v(city), "Country": _v(country), "PostalCode": _v(postcode)}


def _event(kind: str, status: str, day: str) -> dict:
    return {"@event_status": status, "LegalEntityEventType": _v(kind),
            "LegalEntityEventEffectiveDate": _v(f"{day}T00:00:00Z"),
            "LegalEntityEventRecordedDate": _v(f"{day}T00:00:00Z")}


def lei_record(c: dict, n: int) -> dict:
    """A company as GLEIF's file of all LEIs (the LEI-CDF golden copy) states it."""
    country, state, register, *_ = PLACES[c["city"]]
    names = [{"@type": kind, "$": c[field]} for kind, field in (
        ("ALTERNATIVE_LANGUAGE_LEGAL_NAME", "latin"), ("PREVIOUS_LEGAL_NAME", "formerly")) if c.get(field)]
    into, ended = c.get("merged") or (None, c.get("dissolved"))
    events = []
    if c.get("renamed"):
        events.append(_event("CHANGE_LEGAL_NAME", "COMPLETED", c["renamed"]))
    if c.get("state"):
        events.append(_event(c["state"][0], "IN_PROGRESS", c["state"][1]))
    if ended:
        events.append(_event("MERGERS_AND_ACQUISITIONS" if into else "DISSOLUTION", "COMPLETED", ended))
    return {"LEI": _v(lei(c["key"])), "Entity": {
        "LegalName": _v(c["name"]),
        "OtherEntityNames": {"OtherEntityName": names},
        "LegalAddress": _address(c["city"], f"{n} Sample Street"),
        "HeadquartersAddress": _address(c.get("hq") or c["city"], f"{n} Sample Street" if not c.get("hq") else "1 Example Avenue"),
        "RegistrationAuthority": {"RegistrationAuthorityID": _v(register),
                                  "RegistrationAuthorityEntityID": _v(c.get("number") or f"SAMPLE-{n:04}")},
        "LegalJurisdiction": _v(state or country),
        "LegalForm": {"EntityLegalFormCode": _v(c["form"]), "OtherLegalForm": _v(c.get("words"))},
        "EntityStatus": _v("INACTIVE" if ended else "ACTIVE"),
        "EntityCreationDate": _v(f"{c['created']}T00:00:00Z"),
        "LegalEntityEvents": {"LegalEntityEvent": events},
        **({"SuccessorEntity": [{"SuccessorLEI": _v(lei(into))}]} if into else {}),
    }, "Registration": {
        "InitialRegistrationDate": _v("2013-06-03T00:00:00Z"), "LastUpdateDate": _v(f"{FILE_DAY}T00:00:00Z"),
        "RegistrationStatus": _v("MERGED" if into else "RETIRED" if ended else "ISSUED"),
        "ValidationSources": _v("FULLY_CORROBORATED")}}


def relationship_record(r: dict) -> dict:
    """Who consolidates whom, as GLEIF's file of relationships (the RR-CDF golden copy) states it."""
    end = {"EndDate": _v(f"{r['until']}T00:00:00Z")} if r.get("until") else {}
    share = {"RelationshipQuantifiers": {"RelationshipQuantifier": [
        {"MeasurementMethod": _v("ACCOUNTING_CONSOLIDATION"), "QuantifierAmount": _v(str(r["stake"])),
         "QuantifierUnits": _v("PERCENTAGE")}]}} if r.get("stake") else {}
    return {"RelationshipRecord": {"Relationship": {
        "StartNode": {"NodeID": _v(lei(r["child"])), "NodeIDType": _v("LEI")},
        "EndNode": {"NodeID": _v(lei(r["parent"])), "NodeIDType": _v("LEI")},
        "RelationshipType": _v(f"IS_{'DIRECTLY' if r['kind'] == 'direct' else 'ULTIMATELY'}_CONSOLIDATED_BY"),
        "RelationshipStatus": _v("INACTIVE" if r.get("until") else "ACTIVE"),
        "RelationshipPeriods": {"RelationshipPeriod": [
            {"PeriodType": _v("RELATIONSHIP_PERIOD"), "StartDate": _v(f"{r['since']}T00:00:00Z"), **end}]},
        **share,
    }, "Registration": {"RegistrationStatus": _v("LAPSED" if r.get("lapsed") else "PUBLISHED"),
                        "LastUpdateDate": _v(f"{'2021-05-04' if r.get('lapsed') else FILE_DAY}T00:00:00Z"),
                        "ValidationSources": _v("FULLY_CORROBORATED")}}}


def _gleif(folder: str) -> None:
    from app.scraper import graph_writer, sources
    from app.scraper.gleif_lei_cdf import import_lei_cdf_entities
    from app.scraper.gleif_repex import import_repex
    from app.scraper.gleif_rr import import_rr_cdf
    from app.scraper.gleif_succession import import_lei_cdf_succession
    source, credibility = graph_writer._ensure_source(
        sources.GLEIF_SOURCE_NAME, sources.GLEIF_SOURCE_URL, sources.BODS_GLEIF_CREDIBILITY), sources.BODS_GLEIF_CREDIBILITY

    def file(name: str, content: dict) -> str:
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(content, fh, ensure_ascii=False)
        return path
    companies = file("lei.json", {"records": [lei_record(c, n) for n, c in enumerate(COMPANIES, 1)]})
    import_lei_cdf_entities(companies, source, credibility)
    import_rr_cdf(file("rr.json", {"relations": [relationship_record(r) for r in PARENTS]}), source, credibility)
    import_lei_cdf_succession(companies, source, credibility)
    import_repex(file("repex.json", {"exceptions": [
        {"LEI": _v(lei(key)), "ExceptionCategory": _v("DIRECT_ACCOUNTING_CONSOLIDATION_PARENT"), "ExceptionReason": [_v(why)]}
        for key, why in NO_PARENT]}))


def _birth(who: str) -> dict:
    _first, _last, month, year, _nationality = PEOPLE_UK[who]
    return {"month": month, "year": year}


def owner_record(n: int, row: tuple) -> dict:
    """An owner as a line of the UK register's file of people with significant control."""
    number, owner, band, notified, ceased = row
    kind = "individual" if isinstance(owner, str) else "corporate-entity"
    data = {"kind": f"{kind}-person-with-significant-control", "notified_on": notified,
            "natures_of_control": [f"ownership-of-shares-{band}-percent", f"voting-rights-{band}-percent"],
            "links": {"self": f"/company/{number}/persons-with-significant-control/{kind}/sample-{n}"},
            **({"ceased_on": ceased} if ceased else {})}
    if isinstance(owner, str):
        first, last, _month, _year, nationality = PEOPLE_UK[owner]
        data.update(name=f"{first} {last}", name_elements={"forename": first, "surname": last},
                    date_of_birth=_birth(owner), nationality=nationality)
    else:
        name, uk_number = owner
        data.update(name=name, identification=(
            {"registration_number": uk_number, "country_registered": "England", "place_registered": "Companies House"}
            if uk_number else {"registration_number": next(f"SAMPLE-{i:04}" for i, c in enumerate(COMPANIES, 1) if c["name"] == name),
                               "country_registered": "Netherlands", "place_registered": "Kamer Van Koophandel"}))
    return {"company_number": number, "data": data}


def company_rows() -> str:
    """The UK companies as the register's own CSV file states them."""
    def row(r: tuple) -> dict:
        number, name, category, status, founded, street, town, codes, former = r
        return {"CompanyName": name, "CompanyNumber": number, "RegAddress.AddressLine1": street,
                "RegAddress.PostTown": town.upper(), "RegAddress.PostCode": PLACES[town][3],
                "CompanyCategory": category, "CompanyStatus": status, "IncorporationDate": founded,
                **{f"SICCode.SicText_{i}": code for i, code in enumerate(codes, 1)},
                **({"PreviousName_1.CompanyName": former[0], "PreviousName_1.CONDATE": former[1]} if former else {})}
    rows = [row(r) for r in UK_COMPANIES]
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(dict.fromkeys(k for r in rows for k in r)), restval="")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def _uk(folder: str) -> None:
    from app.scraper import graph_writer, sources
    from app.scraper.basic_company_data import import_basic_company_data
    from app.scraper.ch_officers import write_company_officers
    from app.scraper.companies_house_psc import import_ch_psc
    source = graph_writer._ensure_source(sources.UK_PSC_SOURCE_NAME, sources.UK_PSC_SOURCE_URL, sources.BODS_UK_PSC_CREDIBILITY)
    owners = os.path.join(folder, f"persons-with-significant-control-snapshot-{FILE_DAY}.txt")
    with open(owners, "w", encoding="utf-8") as fh:
        fh.writelines(json.dumps(owner_record(n, row)) + "\n" for n, row in enumerate(UK_OWNERS, 1))
    import_ch_psc(owners, source, sources.BODS_UK_PSC_CREDIBILITY)
    companies = os.path.join(folder, "companies.zip")
    with zipfile.ZipFile(companies, "w") as zf:
        zf.writestr(f"BasicCompanyDataAsOneFile-{FILE_DAY}.csv", company_rows())
    import_basic_company_data(companies, sources.CH_REGISTER_CREDIBILITY)
    officers = sources.KNOWN_SOURCES["ch_officers"]
    source = graph_writer._ensure_source(officers["label"], officers["url"], officers["credibility"])
    write_company_officers("gb-coh:ZZ100001", "ZZ100001", [
        {"name": f"{PEOPLE_UK[who][1].upper()}, {PEOPLE_UK[who][0]}", "officer_role": "director",
         "appointed_on": since, **({"resigned_on": until} if until else {}),
         "date_of_birth": _birth(who), "nationality": PEOPLE_UK[who][4],
         "links": {"officer": {"appointments": f"/officers/sample-{who}/appointments"}}}
        for who, since, until in UK_OFFICERS], source, officers["credibility"])


# ── EDGAR and Wikidata ───────────────────────────────────────────────────────

def _sec() -> None:
    from app import industry
    from app.scraper import edge_schema, graph_writer, sec_writer, sources
    from app.scraper.mapper import derive_ownership_type
    from app.scraper.sec_acquisitions import FILING_TYPE
    source = graph_writer._ensure_source(sources.SEC_EDGAR_SOURCE_NAME, sources.SEC_EDGAR_SOURCE_URL, sources.SEC_EDGAR_CREDIBILITY)
    ids = {}
    for who, (name, number, country, key) in FILERS.items():
        ids[who] = graph_writer._upsert_entity_by_name(
            name, cik=cik(number), lei=lei(key) if key else None, country=country, source_id=source, register_name=True,
            former_names=["Orrinshaw Software, Inc.|2016-05-01"] if who == "tesselane" else None)
        if who in ACTIVITY:
            industry.record(ids[who], "us-sic", *ACTIVITY[who], source_id=source, source_url=edgar(number, ""), source_date=FILE_DAY)
    target = ids["tesselane"]
    for who, (name, number, _day) in PEOPLE.items():
        ids[who] = graph_writer._upsert_person_by_name(name, source_id=source, sec_cik=cik(number), company_id=target)

    for who, position, since, until in POSITIONS:
        _name, number, day = PEOPLE[who]
        sec_writer._upsert_role_sec(ids[who], target, position, source, source_url=edgar(number, f"{day}.xml"),
                                    source_date=day, since=since, until=until,
                                    filing_type="Form 4", read_from=edge_schema.READ_FIELD)

    def owns(owner: str, owned: str, day: str, percent: float | None, form: str, url: str, **more) -> None:
        sec_writer._upsert_owns_sec(owner, owned, source, more.pop("kind", None) or derive_ownership_type(percent), day,
                                    percent, source_url=url, filing_type=form,
                                    read_from=more.pop("read_from", edge_schema.READ_FIELD), **more)

    for who, form, day, percent, more in STATEMENTS:
        held_percent = more.get("held")
        owns(ids[who], target, day, percent, form, edgar(FILERS[who][1], f"{day}.xml"), share_class="Class A Common Stock",
             shares=round(SHARES_A * percent / 100), shares_outstanding=SHARES_A,
             **({"held_percent": held_percent, "held_shares": round(SHARES_A * held_percent / 100)} if held_percent else {}),
             **{k: v for k, v in more.items() if k != "held"})
    for who, shares in INSIDERS:
        _name, number, day = PEOPLE[who]
        owns(ids[who], target, day, round(shares / SHARES_A * 100, 2), "Form 4", edgar(number, f"{day}.xml"),
             owner_label="Person", share_class="Class A Common Stock", shares=shares, shares_outstanding=SHARES_A,
             filing_dates_the_stake=False)
    # a bank's quarterly list of positions
    owns(ids["merrivane"], target, "2026-09-30", 0.6, "13F", edgar(FILERS["merrivane"][1], "13f.xml"), shares=2_472_000,
         shares_outstanding=SHARES_A, value_usd=318_000_000, filing_dates_the_stake=False,
         since_date="2024-03-31", since_basis="first_reported")
    _voting_group(ids, target, source)

    # the annual report's list of subsidiaries: last year's, then this year's, where one is no longer named
    lists = {"2025-02-21": [*SUBSIDIARIES, ("Tesselane Australia Pty Ltd", "AU", None)], "2026-02-20": SUBSIDIARIES}
    for day, rows in lists.items():
        for name, country, state in rows:
            owned = graph_writer._upsert_entity_by_name(name, country=country, jurisdiction_code=state, source_id=source)
            owns(target, owned, day, None, "EX-21", edgar(21, f"{day}-ex21.htm"), kind="controlling",
                 read_from=edge_schema.READ_TABLE, filing_dates_the_stake=False)
        sec_writer.mark_ex21_stale({target}, edgar(21, f"{day}-ex21.htm"), day)
    owns(target, f"lei:{lei('TESSSENSORS')}", "2026-02-20", 50.0, "EX-21", edgar(21, "2026-02-20-ex21.htm"),
         read_from=edge_schema.READ_TABLE, filing_dates_the_stake=False, direct_or_indirect="direct", structure_basis="ex21_stated")
    # one bought, for a price; one sold
    sec_writer.write_acquisition_sec(target, f"lei:{lei('QUENDREL')}", source, closing="2023-07-03", value_usd=412_000_000,
                                     file_date="2024-02-22", source_url=edgar(21, "10k-2023.htm"), filing_type=FILING_TYPE["10-K"])
    sold = graph_writer._upsert_entity_by_name("Orrinshaw Learning, Inc.", country="US", jurisdiction_code="US-DE", source_id=source)
    owns(target, sold, "2022-02-18", 100.0, "EX-21", edgar(21, "2022-02-18-ex21.htm"), read_from=edge_schema.READ_TABLE,
         since_date="2011-08-15", until="2021-09-30")


def _voting_group(ids: dict, target: str, source: str) -> None:
    """The founders' pact over Tesselane's votes, stated twice: a party of the first statement died
    before the second."""
    from app.scraper import edge_schema, sec_writer
    from app.scraper.group_members import _member_key
    parties = {"mara": "Person", "tobias": "Person", "trust": "Entity"}
    for day, members, votes in (("2021-03-05", ["mara", "tobias", "trust"], 54.8), ("2024-12-20", ["mara", "trust"], 51.2)):
        names = [_member_key(*((PEOPLE.get(m) or FILERS.get(m))[0], cik((PEOPLE.get(m) or FILERS.get(m))[1]))) for m in members]
        group = sec_writer._upsert_voting_group(target, "Tesselane Systems, Inc.", names, source, filer=PEOPLE["mara"][0],
                                                continues=["2021-03-05"] if day != "2021-03-05" else None,
                                                share_class="Class B Common Stock")
        for m in members:
            sec_writer._upsert_group_membership(ids[m], group, parties[m], source, day)
        sec_writer._settle_group_membership(group, day, {ids[m] for m in members})
        sec_writer._upsert_owns_sec(group, target, source, "majority", day, None, source_url=edgar(1, f"{day}-13d.xml"),
                                    owner_label="VotingGroup", bloc_percent=votes, voting_power_pct=votes,
                                    share_class="Class B Common Stock", filing_type="13D" if day == "2021-03-05" else "13D/A",
                                    read_from=edge_schema.READ_FIELD)


def _wikidata() -> None:
    from app.claims import KIND_OWNS, record_claim
    from app.scraper import graph_writer, runner
    source = graph_writer._ensure_source(runner.WIKIDATA_SOURCE_NAME, runner.WIKIDATA_SOURCE_URL, runner.WIKIDATA_CREDIBILITY,
                                         "knowledge_base")
    ids = {}
    for number, label, key, founded, revenue, employees, year, aliases, what in WIKIDATA_COMPANIES:
        runner._upsert_entity(label, founded, revenue, what, item(number), employees=employees, employees_as_of=year,
                              aliases=[*aliases, next(c.get("latin") or c["name"] for c in COMPANIES if c["key"] == key)],
                              source_id=source, website="https://www.example.com", anchor=f"lei:{lei(key)}")
    for who, (number, born, (place, country), died, what) in WIKIDATA_PEOPLE.items():
        ids[who] = runner._upsert_person(PEOPLE[who][0], None, what, item(number), birth_date=born, death_date=died,
                                         birth_place=place, birth_country=country, nationalities=[country], source_id=source)
    tesselane = f"lei:{lei('TESSELANE')}"
    page = f"https://www.wikidata.org/wiki/{item(11)}"
    graph_writer._upsert_role(ids["mara"], tesselane, "CEO", source, since="2009-00-00", source_url=page)
    graph_writer._upsert_role(ids["tobias"], tesselane, "Founder", source, source_url=page)
    # Wikidata's word on two holdings is kept beside the filings' and draws nothing: one agrees, one does not
    with_lei = f"lei:{lei('VESPERHOLM')}"
    record_claim(kind=KIND_OWNS, from_id=with_lei, to_id=tesselane, source_id=source, stake_percent=5.2,
                 ownership_type="minority", since="2022-00-00", source_url=page, credibility_score=runner.WIKIDATA_CREDIBILITY)
    record_claim(kind=KIND_OWNS, from_id=tesselane, to_id=f"lei:{lei('QUENDREL')}", source_id=source,
                 ownership_type="full", since="2023-07-00", source_url=page, credibility_score=runner.WIKIDATA_CREDIBILITY)


# ── After the loading ────────────────────────────────────────────────────────

def _finish() -> None:
    """The passes a real load ends with (`app/finishing.py`), those that ask nobody; and the one
    link a contributor makes by hand."""
    from app.dissolution import heal_ends_at_dissolution
    from app.models.relationship import DualListedCreate
    from app.person_dedup import deduplicate_high_confidence
    from app.routers.relationships import create_dual_listed
    from app.scraper import maintenance
    maintenance.deduplicate_entities(limit=None)       # one company, two registers: Tesselane UK, Ockelmoor
    maintenance.deduplicate_owns_edges()
    heal_ends_at_dissolution(apply=True)
    deduplicate_high_confidence()                      # one person, two entries: see the merge log
    maintenance.mark_ownership_shortcuts()
    create_dual_listed(DualListedCreate(
        entity_a_id=f"lei:{lei('OCKELMOORPLC')}", entity_b_id=f"lei:{lei('OCKELMOORNV')}",
        source_url="https://www.example.com/ockelmoor", source_date=FILE_DAY), {})


def _places() -> None:
    """The pins on the map, which the geocoder would ask for outside."""
    from app import addresses
    from app.db.arcadedb import run_sql
    spots = [(f"lei:{lei(c['key'])}", c["city"], c.get("hq") or c["city"]) for c in COMPANIES]
    spots += [(f"gb-coh:{row[0]}", row[6], None) for row in UK_COMPANIES]
    for node, registered, headquarters in spots:
        for kind, city in ((addresses.REGISTERED, registered), (addresses.HEADQUARTERS, headquarters)):
            if city:
                f = addresses.fields(kind)
                run_sql(f"UPDATE Entity SET {f['lat']} = :lat, {f['lng']} = :lng, {f['precision']} = 'approx' WHERE id = :id",
                        {"lat": PLACES[city][4], "lng": PLACES[city][5], "id": node})


def _user_id(email: str) -> str:
    """The same in every sample database, so a browser stays signed in when it is made anew."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, email))


def _reports() -> None:
    """Two things a reader reported, for the moderators' list."""
    from starlette.requests import Request

    from app.models.flag import FlagCreate
    from app.routers.flags import create_flag
    here = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 0)})
    reader = {"sub": _user_id("viewer@example.com")}
    create_flag(FlagCreate(
        target_kind="owns", from_id=f"lei:{lei('VESPERHOLM')}", to_id=f"lei:{lei('TESSELANE')}", category="wrong-percent",
        note="The company's own page says 8.7 %, not 9.1 %."), here, reader)
    create_flag(FlagCreate(
        target_kind="entity", node_id=f"lei:{lei('GRAUANTRIEB')}", category="outdated",
        note="The insolvency proceedings ended in November."), here, reader)


def _accounts() -> None:
    from app.auth.security import hash_password
    from app.db.arcadedb import run_sql
    hashed = hash_password(PASSWORD)
    for email, role in ACCOUNTS.items():
        run_sql("INSERT INTO User SET id = :id, email = :e, password_hash = :h, role = :r, email_verified = true, "
                "created_at = :at", {"id": _user_id(email), "e": email, "h": hashed, "r": role, "at": f"{FILE_DAY}T00:00:00+00:00"})
