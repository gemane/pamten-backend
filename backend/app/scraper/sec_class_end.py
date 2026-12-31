"""When the shares a Schedule 13D/G statement is about ceased to exist (findings item 99).

A 13D/G statement says "I hold N % of this issuer's common stock" and stays the
holder's word until a newer statement replaces it. After a takeover nobody files
again: the shares are gone, the acquirer owns the company, and the duty to file
ends with the registration. So silence proves nothing either way (Roche's 100 %
of Foundation Medicine, 2018, is still true; SoftBank's 83.8 % of Sprint ended
when Sprint merged into T-Mobile on 2020-04-01), and the graph kept every such
statement live — Sprint's, LinkedIn's (Microsoft, 2016), NV Energy's (Berkshire
Hathaway Energy, 2013) holders added up as current owners.

The evidence that a class ended is on the issuer's own EDGAR list:

- **Form 25-NSE under Rule 12d2-2(a)** — the exchange removes the class because
  it was redeemed, retired or exchanged into other securities (a merger: Sprint's
  "Common Stock", 2020-04-01, 12d2-2(a)(3)). Rule 12d2-2(b) is a removal for
  failing the listing rules; the stock lives on over the counter, so it is no end.
- **Form 15 for a common/ordinary class with at most two holders of record** —
  the acquirer (and the depository) are all that is left (Foundation Medicine's
  15-12B, "Two"; Dreyer's 15-12G, "-0-"). A Form 15 with "fewer than 300"
  holders is a company going dark: the shares still exist, so it is no end.

The form must name an equity class: a Form 15 or 25 for notes, preferred stock,
warrants or a savings plan (Sprint's 2020 Form 15 covered only its notes;
WesBanco's 2025 one its preferred) says nothing about the common stock. Naming
the common stock is not enough — it must be the security itself, not what
another one buys, turns into or stands for (findings item 246): Southwest's
25-NSE of 2024 struck its "Common Stock Purchase Rights", Chesapeake's Form 15
of 2026 its "Warrants, each exercisable for one share of common stock",
Weyerhaeuser's 25-NSE its "Mandatory Convertible Preference Shares".

A depositary receipt is the listed paper of a foreign issuer's shares, and a
25-NSE that names only the receipts ("American Depositary Shares, each
representing one Ordinary Share") says the receipts ended (findings item 235).
The shares ended with them when the registrant also gave up its registration —
a Form 15 within 30 days, as every take-private files (Youku Tudou, Qihoo 360,
Credit Suisse). Without one the company ended a programme and lives on: Teva
(2026, listing moved to the ordinary shares), América Móvil (2023, share
classes unified), Fresenius Medical Care (2023, change of legal form).

Two guards keep a class end that is no end of the holdings:

- **A successor issuer.** An 8-K12B / 8-K12G3 within 30 days registers a successor
  that took the class over — a holding-company reorganisation converts every
  share 1:1 (ONEOK, 2026-09; the holders keep their stake) and Sirius XM's 2024
  merger ran through it too. The forms cannot tell those apart, so neither ends
  here; the issuer's own proxy table (findings item 86) can.
  A successor may file them on its own list alone. The old registrant's 8-K
  names it then: "each share … converted into … one share of common stock of
  Sysco Holdings Corporation, which became the successor issuer to the
  Registrant pursuant to Rule 12g-3(a)" (Sysco, 2026-12-16; findings item 484).
  Its holders hold on, and report on the new company from then on, so the end
  waits until they have had the time to: the grace of the next guard.
- **Still a 13D/G subject.** A new 13D or 13G filed on the issuer after the end,
  or an amendment more than 60 days after it — and after the next February 20,
  when the annual 13G/As (the holders' exits) are in — means its shares are still held and reported (a multi-class
  issuer that retired one class: Constellation Brands' Class B, 2022; Liberty
  Media's Braves tracking stock, 2023; one iShares fund of hundreds).
  Such a statement is READ before it counts (findings item 244): it proves the
  issuer is still held only when it reports a position as of a day AFTER the
  end. Semler Scientific merged into Strive on 2026-01-16; Weiss filed its
  first 13G on 2026-02-11 about 2025-12-31, and its exit on 2026-05-11 —
  neither says anybody held Semler shares after the merger, and both kept
  Citadel, BlackRock and Morgan Stanley its owners. A statement that cannot
  be read counts by its filing date, as before — unless it states its date of
  event and that day is up to the end (a cover whose percentage defeats the
  reader still says which day it is about); and a statement the company filed
  ITSELF, about another company, is no statement on it at all, whoever's
  accession number it carries (findings item 247).

**A class of its own may end while the issuer is held on** (findings item 351).
The second guard asks about the issuer, and its answer stands for a notice that
names the "Common Stock". One that names a lettered class or a tracking stock
says which: Liberty Media's 25-NSE of 2025-12-15 struck "Series A Liberty Live
Common Stock & Series C Liberty Live Common Stock", exchanged into another
company's shares, and because Formula One's shares are still held, Linonia's
9 % of the Series C Liberty Live stood as a holding of today. Such an end is
handed back apart (``refused``) and ends the holdings of exactly that class
(`its_class_ended`) — unless a statement about a day after it may name the same
class: the notice of 2023-08-03 lists Formula One's Series A and C too, which
were exchanged for new ones of the same name.

A fund trust (it files N-CEN / N-CSR / N-PORT) is skipped: a 25-NSE retires one
of its hundreds of series, and a statement does not say which one it is about.

**A company that is gone without such a proof** (findings item 444): a bankrupt
one, one struck off for the listing rules, one gone dark. Its shares may live on,
so nothing ends here. But it files no proxy any more, and its last ownership
table is judged by the day it left, not by today (`left_on`).

Nothing here writes: `class_ends` answers what EDGAR says, and
`sec_writer.close_at_class_end` applies it.
"""
from __future__ import annotations

import html
import logging
import re
from datetime import date, timedelta

import httpx

from app.scraper import sec_client
from app.share_class import class_name

log = logging.getLogger(__name__)

#: a 13D/G on the issuer filed this many days after the class end — or up to
#: the next SUBJECT_GRACE_FEB, whichever is later — still counts as the holders'
#: exit filings (a final 13G/A after the merger), not as proof the issuer is
#: still held. The annual 13G/A is due 45 days after the year's end: Akero's
#: holders filed theirs on 2026-02-10…17 after its 25-NSE of 2025-12-09.
SUBJECT_GRACE_DAYS = 60
SUBJECT_GRACE_FEB = "02-20"
#: a successor registration (8-K12B / 8-K12G3) this close to the end means the
#: class was taken over by a successor issuer, not ended
SUCCESSOR_WINDOW_DAYS = 30
#: what an 8-K reports whose company's shares are taken over: the end of their
#: listing, and the change of their holders' rights
_TAKEN_OVER_ITEMS = ("3.01", "3.03")
_SUCCESSOR_ISSUER = re.compile(r"\b12g-3\b|\bsuccessor\s+(?:issuer|registrant)\b")
#: a Form 15 of the issuer within this many days of a 25-NSE for its depositary
#: receipts: the registrant gave the registration up, so the shares under the
#: receipts ended with them (and for any class: the two are one end).
#: Measured over the 18 such 25-NSEs on dev's issuers
#: (2026-12-15): the eleven takeovers filed theirs 10–12 days after (Youku,
#: Qihoo, Qunar, Credit Suisse …), the companies that only ended the programme
#: — Teva, América Móvil, Fresenius Medical Care, Cango — filed none.
RECEIPT_WINDOW_DAYS = 30

#: how many statements filed after an end are read for one that proves the
#: issuer is still held; with more than these and no proof among the newest,
#: the issuer counts as held (nothing is closed on what was not read)
SUBJECT_READ_MAX = 6
#: … and for one that names the class a notice struck, where the issuer is held
#: on: all of them, or nothing is said (Liberty Media: 71 since July 2023)
CLASS_READ_MAX = 100

#: the reports a registrant owes for as long as it is one. Before 2009 a small
#: company's had names of their own (10-KSB, 10QSB)
_PERIODIC = re.compile(r"^(10-?[KQ](405|SB|SB40|T)?|20-F|40-F|6-K)$")
#: the notices that a registration or a listing ends, whatever the reason
_NOTICE = re.compile(r"^(15-.*|15F-.*|25|25-NSE|REVOKED)$")
#: this long without a report, a registrant is none any more. The longest gap of
#: one that still files is under five months, from its third quarter's report to
#: the year's
SILENT_DAYS = 180

_FORM15 = ("15-12B", "15-12G", "15-15D")
#: the exchange's notice only: a Form 25 the issuer files itself is a voluntary
#: withdrawal (Rule 12d2-2(c) — an exchange switch), never an end
_FORM25 = ("25-NSE",)
#: forms only an investment company files: a fund trust lists hundreds of series,
#: and a 25-NSE retires one fund (iShares Trust, 2026: ten ETFs) — no end of the
#: trust's other series, and a statement does not say which series it is about
_FUND_FORMS = re.compile(r"^(N-CEN|N-CSRS?|N-PORT|NPORT-P|N-Q|N-1A|485BPOS)")

# The issuer's equity, where a title names it …
_EQUITY = re.compile(
    r"common(?:\s+(?:stock|shares?|units?))?|ordinary\s+shares?|limited\s+partner(?:ship)?(?:\s+(?:units?|interests?))?"
    r"|shares\s+of\s+beneficial\s+interest|\bshares\b|all\s+securities",
    re.I)
# … as a security of its own — not as what ANOTHER security buys, turns into or
# stands for (findings item 246). "Common Stock Purchase Rights" is a rights plan,
# "Warrants, each exercisable for one share of common stock" a warrant, "Depositary
# Shares, each representing a 1/40th interest in … Preferred Stock" a preferred
# series, "Plan interests … and Common Stock purchasable pursuant to the Plan" a
# savings plan: each names the common stock, and none is it.
_BOUGHT_WITH = re.compile(r"\s*(?:purchase\s+)?(?:rights?|warrants?)\b|[^;]{0,60}\b(?:purchasable|issuable)\b", re.I)
#: governs every title up to the next one (a list on a Form 15 has no separators:
#: a title ends with its "… per share")
_OF_ANOTHER = re.compile(
    r"representing|exercisable\s+(?:for|into)|to\s+(?:purchase|acquire|receive)|convertible\s+into"
    r"|exchangeable\s+(?:for|into)|consisting\s+of|comprised\s+of|interests?\s+(?:in|under)\b|\bplan\b"
    r"|per\s+share\s+of\s*$", re.I)
_TITLE_ENDS = re.compile(r";|per\s+share\b(?!\s+of\b)", re.I)
#: governs its own noun only ("Preference Shares", "Depositary Shares")
_ANOTHER_KIND = re.compile(r"(?:prefer\w*|preference|depositary)[^,;]*$", re.I)
_AND = re.compile(r"\band\b", re.I)
_BETWEEN_TITLES = re.compile(r"[,&]|\band\b", re.I)
# A depositary receipt of the equity: the listed paper of a foreign issuer, whose
# shares live on when the receipt programme ends (findings item 235)
_RECEIPT = re.compile(r"american\s+depositary|depositary\s+(?:shares?|units?|receipts?)|\badss?\b", re.I)
_RECEIPT_ENDS = re.compile(r";|\)|\band\b", re.I)
_WARRANT_FIRST = re.compile(r"\s*(redeemable |public )?(warrants?|rights?)\b", re.I)
#: the end of the address block's caption on a Form 15 cover, the class follows it
_ADDRESS_CAPTION_END = re.compile(r"executive\s+offic(?:es|ers|e)\s*\)", re.I)
_HOLDER_WORDS = {"zero": 0, "none": 0, "nil": 0, "one": 1, "two": 2}


def _equity_titles(text: str) -> list[str]:
    """The titles in a notice's list that name the equity itself: "Series A
    Liberty SiriusXM Common Stock (LSXMA), Series B …, and Series C …" → three."""
    titles = []
    for m in _EQUITY.finditer(text):
        if _BOUGHT_WITH.match(text, m.end()):
            continue
        before = text[max(0, m.start() - 160):m.start()]
        title = _TITLE_ENDS.split(before)[-1]
        if _OF_ANOTHER.search(title) or _ANOTHER_KIND.search(_AND.split(title)[-1]):
            continue
        titles.append((_BETWEEN_TITLES.split(title)[-1] + m.group(0)).strip())
    return titles


def _names_the_equity(text: str) -> bool:
    return bool(_equity_titles(text))


def class_kind(text: str | None) -> str | None:
    """What a Form 15/25's class says about the issuer's voting equity:

    - ``"equity"`` — it names the common or ordinary shares, LP units or shares
      of beneficial interest themselves, alone or in a list ("Common Stock;
      Depositary Shares, each representing a 1/40th … Preferred");
    - ``"receipt"`` — it names only a depositary receipt of them ("American
      Depositary Shares, each representing one Ordinary Share");
    - None — notes, preferred stock, warrants, purchase rights, plan interests
      or a SPAC's units: securities that name the common stock as what they
      buy, turn into or consist of, while the shares live on."""
    if not text or _WARRANT_FIRST.match(text):
        return None
    if _names_the_equity(text):
        return "equity"
    for m in _RECEIPT.finditer(text):
        if "prefer" not in _RECEIPT_ENDS.split(text[m.end():m.end() + 160])[0].lower():
            return "receipt"
    return None


def is_equity_class(text: str | None) -> bool:
    """True when the class a Form 15/25 names is the issuer's voting equity or
    a depositary receipt of it (`class_kind`)."""
    return class_kind(text) is not None


def few_holders(text: str | None) -> bool:
    """True when a Form 15's "approximate number of holders of record" is at
    most two ("one", "Two", "-0-", "None", "1*"): only the acquirer is left.
    Anything else — "fewer than 300", "approximately 150" — is going dark."""
    if not text:
        return False
    t = text.lower().split(":", 1)[-1].replace("-", "").strip(" :.\xa0*")
    m = re.match(r"(\d+|zero|none|nil|one|two)\b", t)
    if not m:
        return False
    v = m.group(1)
    return (int(v) if v.isdigit() else _HOLDER_WORDS[v]) <= 2


def class_ceased(rule: str | None) -> bool:
    """True for a 25-NSE under Rule 12d2-2(a): the class was redeemed, retired
    or exchanged. 12d2-2(b) (delisted for the listing rules) and (c) (the
    issuer's own withdrawal) leave the shares in existence."""
    return bool(rule) and "12d2-2(a)" in rule.replace(" ", "")


def form15_fields(text: str) -> tuple[str | None, str | None]:
    """(the class it covers, the holders of record) from a Form 15's text:
    the class sits between the address block and "(Title of each class …";
    the holders after "number of holders of record"."""
    t = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)))
    low = t.lower()
    cls = None
    i = low.find("(title of each class")
    if i > 0:
        head = t[:i]
        # after the address block's caption, "(Address … of registrant's principal
        # executive offices)" — or "officers)", "office)" as some filers type it:
        # PartnerRe's 2016 Form 15 kept the caption in its class (findings item 206)
        caption = list(_ADDRESS_CAPTION_END.finditer(head))
        cls = (head[caption[-1].end():] if caption else head[-160:]).strip(" -\xa0") or None
    holders = None
    k = low.find("number of holders of record")
    if k > 0:
        holders = t[k + 27:k + 120].strip()
    return cls, holders


def form25_fields(xml: str) -> tuple[str | None, str | None]:
    """(the class, the rule) from a 25-NSE's primary_doc.xml."""
    c = re.search(r"<descriptionClassSecurity>(.*?)</descriptionClassSecurity>", xml, re.S)
    r = re.search(r"<ruleProvision>(.*?)</ruleProvision>", xml, re.S)
    return (html.unescape(c.group(1).strip()) if c else None), (r.group(1).strip() if r else None)


def _days(day: str, n: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


def _grace_until(day: str) -> str:
    """The last day a 13D/G on the issuer still reads as an exit filing."""
    feb = f"{day[:4]}-{SUBJECT_GRACE_FEB}"
    if feb <= day:
        feb = f"{int(day[:4]) + 1}-{SUBJECT_GRACE_FEB}"
    return max(_days(day, SUBJECT_GRACE_DAYS), feb)


def statement_after(cik: str, name: str, form: str, filed: str,
                    accession: str) -> tuple[str | None, bool | None, str | None] | None:
    """What one Schedule 13D/G on the issuer says: (its date of event, whether
    it reports a position, the title of the class it is about) — None when
    nothing of it could be read. Read as the issuer's own scrape reads it
    (`sec_13dg.fetch_ownership_filings`), so a statement that names another
    issuer or reports nothing is judged the same way there and here.

    The position is None — not known — where the statement was read and not
    used but states its day (findings item 247): a cover without a readable
    percentage, or one naming an issuer this company is not known as; then
    the day alone can say that it speaks of a time before the end. A
    statement the company filed itself, or whose fields name another issuer's
    CIK, reports no holder's position here. (The company's statements about
    others, SINA's on Weibo three years after SINA's own shares had ceased, do
    not come this far: `sec_client.statements_about`, findings item 485.)"""
    from app.scraper import sec_13dg
    entry = {"index_url": sec_client._filing_index_url(cik, accession), "form_type": form,
             "file_date": filed, "accession": accession}
    exits: list = []
    aside: list = []
    try:
        got = sec_13dg.fetch_ownership_filings(name, cik, limit=1, entries=[entry], exits=exits, set_aside=aside)
    except Exception as exc:  # noqa: BLE001 — unread is not "no position"
        log.warning("SEC: could not read %s %s on CIK %s: %s", form, accession, cik, exc)
        return None
    if got:
        return got[0].get("event_date"), True, got[0].get("share_class")
    if exits:
        return None, False, None
    if not aside:
        return None
    why, event = aside[0]["why"], aside[0].get("event_date")
    if why in (sec_13dg.SET_ASIDE_OWN, sec_13dg.SET_ASIDE_OTHER):
        return None, False, None
    return (event, None, None) if event else None


def _still_held(cik: str, name: str, day: str, later: list[tuple], read: dict) -> bool:
    """True when a statement of `later` — (form, filing date, accession), the
    13D/G filed on the issuer after its class end of `day` — proves the shares
    are still held: a position as of a day after the end. Newest first, the
    first proof ends the reading; `read` keeps what was read for the issuer's
    next class end.

    A statement whose position could not be read counts by its day as one
    that reports a position would — nothing is closed on what was not read —
    so it is no proof only where it speaks of a day up to the end."""
    later = sorted(later, key=lambda r: r[1], reverse=True)
    for form, filed, acc in later[:SUBJECT_READ_MAX]:
        if acc not in read:
            read[acc] = statement_after(cik, name, form, filed, acc)
        said = read[acc]
        if said is None:
            return True          # not read: its filing date speaks, as it did before
        event, holds, _title = said
        if holds is not False and (event or filed) > day:
            return True
    return len(later) > SUBJECT_READ_MAX


def _may_name(title: str | None, company: str, letter: str, own_name: str) -> bool:
    """Whether a later statement's title may be the class a notice struck —
    generous, a wrong yes only keeps a holding open. A tracking stock is known
    by its name in any of its series: it lives on as a whole, and of a cover
    that lists several only the last 120 characters are read (John Malone's
    "… Series A Liberty Live Common Stock …; and Series B Liberty Live Common
    Stock" lost its first letter). A plain class is known by its letter, and by
    a title that names none ("Common Stock" may be the Class A). A title nobody
    could read may be any class."""
    if not title:
        return True
    letters, name = class_name(title, company)
    return own_name in name if own_name else not letters or letter in letters


def its_class_ended(title: str | None, end: dict) -> bool:
    """Whether the class a holding names is one that ``end`` — a notice
    `class_ends` refused because the issuer is held on — struck for good
    (findings item 351): it is one of the lettered classes the notice lists,
    no later notice strikes it again — Liberty SiriusXM's shares were exchanged
    for new ones of that name on 2023-08-03 and ended on 2024-09-09; a Form 15
    follows its own 25-NSE within the month — and no statement about a day after
    it may name it (`_may_name`). With a statement unread, or more than
    CLASS_READ_MAX of them, nothing is said."""
    cik, name, read = end["cik"], end["name"], end["read"]
    mine = class_name(title, name)
    if len(mine[0]) != 1 or mine not in [class_name(t, name) for t in _equity_titles(end["class"])]:
        return False
    again = [t for day, cls in end["struck"] if day > _days(end["date"], RECEIPT_WINDOW_DAYS) for t in _equity_titles(cls)]
    if any(_may_name(t, name, *mine[0], mine[1]) for t in again) or len(end["since"]) > CLASS_READ_MAX:
        return False
    for form, filed, acc in end["since"]:
        if acc not in read:
            read[acc] = statement_after(cik, name, form, filed, acc)
        said = read[acc]
        if said is None:
            return False
        event, holds, theirs = said
        if holds is not False and (event or filed) > end["date"] and _may_name(theirs, name, *mine[0], mine[1]):
            return False
    return True


def _names_a_successor(cik: str, submissions: dict, day: str) -> bool:
    """Whether the registrant says, in an 8-K within SUCCESSOR_WINDOW_DAYS of the
    end of its shares, that another company became their successor issuer. One
    that cannot be read may say so: nothing is closed on what was not read."""
    from app.scraper.sec_deals import _filings, _plain
    for f in _filings(submissions):
        if (f["form"] != "8-K" or not f["document"] or not any(i in f["items"] for i in _TAKEN_OVER_ITEMS)
                or not _days(day, -SUCCESSOR_WINDOW_DAYS) <= f["day"] <= _days(day, SUCCESSOR_WINDOW_DAYS)):
            continue
        try:
            text = sec_client._get_text(f"{sec_client.ARCHIVES_URL}/{sec_client._cik_int(cik)}/"
                                        f"{f['accession'].replace('-', '')}/{f['document']}")
        except httpx.HTTPError as exc:
            log.warning("SEC: could not read the 8-K %s of CIK %s: %s", f["accession"], cik, exc)
            return True
        if _SUCCESSOR_ISSUER.search(_plain(text)):
            return True
    return False


def class_ends(cik: str, submissions: dict | None = None, refused: list[dict] | None = None,
               today: date | None = None) -> list[dict]:
    """The days an equity class of `cik` ended, oldest first, as EDGAR states
    them: [{"date", "form", "class", "url", "given_up"}] — only ends that pass both
    guards (see the module docstring). One request for the submissions (unless
    given), one per Form 15 / 25 found, and the reading of the 13D/G filed
    after an end that passed the rest; a document that cannot be read is
    skipped, an unreadable submissions file raises (the caller decides).

    ``given_up``: the registration went with the class, there is a Form 15
    within RECEIPT_WINDOW_DAYS of the end.

    ``refused``: a list that receives the ends the second guard refused, the
    issuer being held on — with what `its_class_ended` needs to say whether one
    of them ended a class of its own.

    An end within the grace of ``today`` costs the 8-Ks around it as well, one or
    two a company: they say whether a successor issuer took the shares over."""
    subs = submissions if submissions is not None else sec_client._submissions(cik)
    recent = (subs.get("filings") or {}).get("recent") or {}
    rows = list(zip(recent.get("form") or [], recent.get("filingDate") or [],
                    recent.get("accessionNumber") or [], recent.get("primaryDocument") or []))
    if not rows:
        return []
    if any(_FUND_FORMS.match(f) for f, _, _, _ in rows):
        return []
    successors = sorted(d for f, d, _, _ in rows if f.startswith(("8-K12B", "8-K12G3")))
    deregistered = sorted(d for f, d, _, _ in rows if f.startswith("15"))
    # an amendment is how a holder files its exit after a merger, so it is
    # judged after the grace; a NEW statement means a new holder of the issuer
    # the 13D/G filed ON the issuer; its own about other companies say nothing
    # about who holds it — Arch Capital's newest "13G on it" was Arch's own
    statements = [(s["form"], s["date"], s["accession"]) for s in sec_client.statements_about(subs)]
    read: dict = {}
    struck: list[tuple[str, str]] = []      # every class end EDGAR lists, whatever the guards make of it
    base = f"{sec_client.ARCHIVES_URL}/{sec_client._cik_int(cik)}"
    ends = []
    for form, day, acc, doc in rows:
        if form not in _FORM15 and form not in _FORM25:
            continue
        folder = f"{base}/{acc.replace('-', '')}"
        given_up = any(_days(day, -RECEIPT_WINDOW_DAYS) <= d <= _days(day, RECEIPT_WINDOW_DAYS) for d in deregistered)
        try:
            if form in _FORM15:
                url = f"{folder}/{doc}"
                cls, holders = form15_fields(sec_client._get_text(url))
                # the registrant's own deregistration: of its shares or of their receipts
                ended = is_equity_class(cls) and few_holders(holders)
            else:
                url = f"{folder}/primary_doc.xml"
                cls, rule = form25_fields(sec_client._get_text(url))
                kind = class_kind(cls)
                ended = kind is not None and class_ceased(rule)
                # the exchange struck the RECEIPTS: the shares under them ended too only
                # when the registrant gave its registration up — Teva moved its listing
                # from ADSs to the ordinary shares (25-NSE 2026-09-14) and reports on,
                # and the notice closed Migdal's 13G on it (findings item 235)
                if ended and kind == "receipt" and not given_up:
                    log.info("SEC: CIK %s 25-NSE %s — its depositary receipts ended, the registration did not; "
                             "no end", cik, day)
                    ended = False
        except Exception as exc:  # noqa: BLE001 — one unreadable form is no end
            log.warning("SEC: could not read %s %s of CIK %s: %s", form, acc, cik, exc)
            continue
        if not ended:
            continue
        struck.append((day, cls or ""))
        if any(_days(day, -SUCCESSOR_WINDOW_DAYS) <= d <= _days(day, SUCCESSOR_WINDOW_DAYS)
               for d in successors):
            log.info("SEC: CIK %s %s %s — a successor issuer took the class over; no end", cik, form, day)
            continue
        later = [(f, d, a) for f, d, a in statements
                 if d > (_grace_until(day) if f.endswith("/A") else day)]
        if later and _still_held(cik, str(subs.get("name") or ""), day, later, read):
            log.info("SEC: CIK %s %s %s — a 13D/G reports it held since; no end", cik, form, day)
            if refused is not None:
                # every statement filed since, not only those past the grace: the one of
                # 2024-02-14 about the year's end shows a class the notice of 2023-08-03
                # listed lived on, and an exit says so itself
                since = sorted((r for r in statements if r[1] > day), key=lambda r: r[1], reverse=True)
                refused.append({"date": day, "form": form, "class": cls or "", "url": f"{folder}/{acc}-index.htm", "cik": cik,
                                "name": str(subs.get("name") or ""), "since": since, "read": read, "struck": struck})
            continue
        if (today or date.today()).isoformat() <= _grace_until(day) and _names_a_successor(cik, subs, day):
            log.info("SEC: CIK %s %s %s — another company became the successor issuer; its holders have until %s "
                     "to report on that one, no end before", cik, form, day, _grace_until(day))
            continue
        ends.append({"date": day, "form": form, "class": cls,
                     "url": f"{folder}/{acc}-index.htm", "given_up": given_up})
    return sorted(ends, key=lambda e: e["date"])


def left_on(cik: str, submissions: dict, today: date | None = None) -> str | None:
    """The day from which the holders of ``cik`` had nothing left to report on, or
    None for a company that goes on (findings item 444):

    - the newest day on which its shares ceased to exist (`class_ends`), also
      where it reports on for its bonds, as Avon did for three years;
    - without that proof the first notice after its last annual or quarterly
      report (a delisting, a deregistration, the SEC's revocation), at the latest
      SILENT_DAYS after that report: Divine went bankrupt in 2003, and its
      registration was revoked in 2010."""
    if ends := class_ends(cik, submissions, today=today):
        return ends[-1]["date"]
    recent = (submissions.get("filings") or {}).get("recent") or {}
    filed = list(zip(recent.get("form") or [], recent.get("filingDate") or []))
    last = max((day for form, day in filed if _PERIODIC.match(form)), default=None)
    if not last or _days(last, SILENT_DAYS) >= (today or date.today()).isoformat():
        return None
    return min([day for form, day in filed if _NOTICE.match(form) and day >= last] + [_days(last, SILENT_DAYS)])
