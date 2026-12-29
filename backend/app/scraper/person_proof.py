"""A filing that names a person with the other company (findings item 276, option
B, the user's choice of 2026-12-23).

Two entries of one name at two companies stay two, whatever a reader knows:
EDGAR gives an insider no birth date, Companies House an officer no SEC number,
Wikidata neither. But companies say in their own filings what else their
directors do. Unilever, 2025-01-16: "Judith McKenna, non-executive director of
the Company, has been appointed as a director of Delta Air Lines, Inc." — and
the officer of Unilever and Delta's insider are one person, with a document that
says so. The duplicate check leaves such pairs to a human
(`person_dedup.scan_duplicate_groups`); this pass takes them from its review
list, asks EDGAR's full-text index for the filings of either company that name
the person's surname and the other company, and joins the two where a passage
gives the person a post there. The filing stays on the merge log's line.

What counts as such a passage is `proof_in`: ONE block of text (a paragraph, a
table's row) in which the person is named, then a post tied to the other
company, and nobody else in between. Two companies' names in one document
prove nothing — an exhibit to Wendy's 13D/A of 2026-10-28 has Nelson Peltz's
signature on one line and Unilever in a list of Trian's investments on another.

It never overrules the check's own certainty: two SEC numbers, two Wikidata
items, a Jr. and a Sr. are two people whatever a filing says. A birth month it
does overrule within one year — Vishal Sikka, 1967-05 at Companies House and
1967-06-01 at Wikidata, whom GSK's annual report calls the former CEO of
Infosys — and not beyond.
"""
from __future__ import annotations

import html
import logging
import re

import httpx

from app import merge_quality
from app.database import db
from app.scraper import sec_client

log = logging.getLogger(__name__)

#: the merge log's line, with `merge_quality`'s phrase for this evidence
REASON = f"same name, and {merge_quality.FILING}"
#: how the check ends the reason of a group it is certain about (two numbers,
#: two items, two marks): never asked about
_CERTAIN = ("— distinct filers", "— distinct people")

#: pairs asked about in one run, and the most requests one pair may cost: the
#: review list of a graph with a whole register in it is long
MAX_PAIRS = 100
MAX_SEARCHES, MAX_DOCUMENTS = 10, 16
#: documents opened of one search: the next company's filings may say it at once
DOCUMENTS_PER_SEARCH = 5
#: companies of one person asked about, the posts first
MAX_COMPANIES = 4
#: a name shorter than this finds everything ("BP", "3M")
MIN_COMPANY_NAME = 4

#: documents that present a company's own people, the short ones first — an
#: annual report of ten megabytes is opened when nothing else is there
_FORM_ORDER = (("8-K", "6-K"), ("SCHEDULE 13D", "SC 13D"), ("DEF 14A", "DEFC14A", "PRE 14A"), ("S-1", "F-1", "424B"),
               ("10-K", "20-F", "40-F"))

# ── What a passage says ──────────────────────────────────────────────────────

_BLOCK_END = re.compile(
    r"</?(?:p|div|tr|li|ul|ol|table|h[1-6]|title|dt|dd)\b[^>]*>|<br\s*/?>(?:\s|&nbsp;|&#160;)*<br\s*/?>|\n\s*\n", re.I)
_NOT_TEXT = re.compile(r"<(script|style|ix:header)\b.*?</\1\s*>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")

#: a post: what somebody is or was at a company
_POST = re.compile(
    r"\b(?:directors?|directorships?|chair(?:man|woman|person)?|chief|ceo|cfo|coo|president|partner|(?:co-?)?founder|"
    r"(?:co-?)?founded|officer|trustee|boards?|member|executive|head|governor|treasurer|secretary|principal|manager|managing|"
    r"advis[eo]r|counsel|ned)\b", re.I)
_TITLE = r"(?:Mr|Mrs|Ms|Miss|Dr|Sir|Dame|Lord|Lady|Professor|Prof)\b\.?"
_PRONOUN = re.compile(r"\b(?:he|she|they|his|her|their)\b", re.I)
#: where a sentence ends — not after a title, an initial or a legal form
_SENTENCE_END = re.compile(r"(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bSt)(?<!\bInc)(?<!\bCorp)(?<!\bCo)(?<!\bLtd)(?<!\b[A-Z])"
                           r"[.!?;]\s+(?=[A-Z“\"(])")
#: two or three words with a capital, initials among them: a person, or a company or a place. Each further part
#: of a word begins with a mark or a capital: when it need not, a word of n letters can be cut in 2^n ways, and
#: "Responsibilitiesoftheofficers", its spaces lost, takes hours
_WORD = r"(?:[A-Z][’'])?[A-Z][a-zà-öø-ÿ]+(?:(?:[’'-][A-Z]?|[A-Z])[a-zà-öø-ÿ]+)*"        # "O’Hanley", "McKenna", "Wendy’s"
_CAPITALS = re.compile(rf"\b{_WORD}(?:\s+[A-Z]\.?)*(?:\s+{_WORD}){{1,2}}\b")
#: words that make such a run something else than a person
_NOBODY = re.compile(
    r"\b(?:The|He|She|They|His|Her|Their|Our|We|It|In|On|At|As|From|Since|Prior|Before|After|During|Until|Upon|"
    r"Board|Boards|Committee|Company|Companies|Division|University|College|School|Institute|Foundation|Association|Council|"
    r"Industries|Services|Systems|Technolog\w+|Pharmaceuticals?|Therapeutics|Energy|Resources|International|Global|North|South|"
    r"East|West|New|United|States|Kingdom|Republic|America|American|Europe|European|Annual|Report|General|Meeting|Stock|Exchange|"
    r"Common|Current|Previous|External|Appointments?|Experience|Nationality|Independent|Audit|Risk|Business|Master|Bachelor|"
    r"January|February|March|April|May|June|July|August|September|October|November|December)\b")

#: how far before the company a sentence that says "he" may look for his name
_REACH = 900
#: how far before the company its post may stand, a list of boards between
_BEFORE = 200
#: a passage kept as the quote, and what of it follows the company
_QUOTE, _AFTER = 400, 70


def _plain(text: str) -> str:
    """Accents, dashes and apostrophes as a keyboard types them, on both sides
    of a comparison: "Estée Lauder" is ESTEE LAUDER, "Wendy’s" Wendy's."""
    from app.scraper.mapper import fold_marks
    return re.sub("[‘’ʼ]", "'", fold_marks(text or ""))


def blocks(raw: str) -> list[str]:
    """The document's text, one string per paragraph, row, item or heading."""
    out = []
    for piece in _BLOCK_END.split(_NOT_TEXT.sub(" ", raw or "")):
        text = _plain(html.unescape(html.unescape(_TAG.sub(" ", piece))))
        text = " ".join(text.split())
        if text:
            out.append(text)
    return out


def _words(name: str) -> tuple[str, str] | None:
    """(given name, surname) as a text writes them, without titles, initials
    and marks; None for a name of one word."""
    from app.generations import generation_marks
    words = [w.strip(".,") for w in re.sub(rf"^{_TITLE}\s+", "", _plain(name).strip()).split()]
    full = [w for w in words if len(w) > 1 and not generation_marks(w)]
    return (full[0], full[-1]) if len(full) >= 2 else None


def _full_name(given: str, surname: str) -> re.Pattern:
    return re.compile(rf"\b{re.escape(given)}\b(?:\s+[\w.’'-]+){{0,2}}?\s+{re.escape(surname)}\b", re.I)


def _only_one_of_the_surname(text: str, given: str, surname: str) -> bool:
    """Whether "Mr. Gould" can only be this one: nobody else of the surname is
    named in full (Trian's filings have three of the name Peltz)."""
    others = {m.group(1).casefold() for m in re.finditer(
        rf"\b([A-Z][\w’'-]+)(?:\s+[A-Z]\.?)*\s+{re.escape(surname)}\b", text)
        if not re.fullmatch(_TITLE, m.group(1)) and not _POST.fullmatch(m.group(1))}
    return others <= {given.casefold()}


def _is_somebody(words: str) -> bool:
    """Whether a run of capitalised words reads as a person's name. Rather one
    too many — a post is then not taken, and another filing says it too."""
    from app.scraper.mapper import is_person_name
    return is_person_name(words) and not _POST.search(words) and not _NOBODY.search(words)


def _about(block: str, start: int, ours: re.Pattern) -> tuple[int, int] | None:
    """Where our person is named for the sentence that names the company at
    ``start``, and where what it says of them begins; None when it speaks of
    nobody, or of somebody else.

    The sentence names the person before the company, with nobody else between:
    "Judith McKenna, non-executive director of the Company, has been appointed
    as a director of Delta Air Lines, Inc." Or it says "he", names nobody before
    the company, and the last one named before it is ours: "Mr. Gould served as
    Chairman of BG Group … He currently serves as a member of the Board of
    Directors of Saudi Aramco"."""
    def somebody_in(text: str) -> bool:
        return bool(re.search(rf"\b{_TITLE}\s+[A-Z]", text)) or any(_is_somebody(m.group(0)) for m in _CAPITALS.finditer(text))
    ends = [m.end() for m in _SENTENCE_END.finditer(block, 0, start)]
    begin = ends[-1] if ends else 0
    named = [m for m in ours.finditer(block, begin, start)]
    if named:
        return None if somebody_in(block[named[-1].end():start]) else (named[-1].start(), named[-1].end())
    if not _PRONOUN.search(block, begin, start) or somebody_in(block[begin:start]):
        return None
    earlier = [m for m in ours.finditer(block, max(0, start - _REACH), begin)]
    if not earlier:
        return None
    # … and no sentence since then speaks of another: by a title, or beginning with a name
    others = [_CAPITALS.match(block, e) for e in ends if e > earlier[-1].end()]
    if re.search(rf"\b{_TITLE}\s+[A-Z]", block[earlier[-1].end():begin]) or any(m and _is_somebody(m.group(0)) for m in others):
        return None
    return earlier[-1].start(), begin


#: the legal form after a name, which is part of it
_FORM_WORD = (r"(?:&\s+Co|Inc|Incorporated|Corp|Corporation|Co|Company|PLC|Plc|plc|Ltd|LTD|Limited|LLC|L\.L\.C|LP|L\.P|LLP|SA|S\.A|"
              r"NV|N\.V|AG|SE|Holdings?|Group)\b")


#: what may stand between a post and its company: "of", names of other companies
#: and committees, and no verb — "Chairman of Alpha, announced the merger with
#: Beta" gives nobody a post at Beta
_LEADS = re.compile(
    r"(?:[\s,&/().'\"-]+|[A-Z0-9][\w.&'-]*|(?:of|at|for|with|on|to|in|the|and|a|an|as|its|both|also|former|formerly|currently|"
    r"committees?|audit|risk|compensation|remuneration|nominating|nomination|governance|supervisory|advisory|independent|"
    r"non-executive|executive|corporate|global|de|la|du|von|van)\b)*")
_TIED = re.compile(r"\b(?:of|at|for|with|on|to|in)\b")
#: words after which a sentence is about something else than the person's post
_TURNS = re.compile(
    r"\b(?:said|says|noted|stated|states|announced|believes?|commented|added|that|which|whose|between|merger|acquisition|acquired|"
    r"agreement|transaction|supplier|customer|competitor|compared|versus)\b", re.I)


def _post_there(block: str, begin: int, there: re.Match) -> bool:
    """Whether what the sentence says of the person from ``begin`` on gives them
    a post at the company: a post tied to it ("Chairman of The Wendy's Company", "member of
    the Boards of Terminal Investment Limited and OpenAI"), its board or post
    after it ("a member of the remuneration committee of Unilever's board"), or
    a list's row ("Saudi Arabian Oil Company – President", "Delta Air Lines,
    Inc. (NED)")."""
    before, after = block[begin:there.start()], block[there.end():there.end() + _AFTER]
    if _TURNS.search(before[-_BEFORE:]):
        return False
    posts = list(_POST.finditer(before, max(0, len(before) - _BEFORE)))
    if posts and _TIED.search(gap := before[posts[-1].end():]) and _LEADS.fullmatch(gap):
        return True
    form = rf"(?:,?\s+{_FORM_WORD}\.?)?"
    if re.match(rf"{form}'s?\s+(?:[\w-]+\s+){{0,2}}?{_POST.pattern}", after, re.I):
        return bool(re.search(r"\b(?:of|on|to|as|join(?:ed|s|ing)?)\s+(?:the\s+)?$", before, re.I))
    return bool(re.match(rf"{form}\s*[-:|(]+\s*(?:[\w&,.-]+\s+){{0,4}}?{_POST.pattern}", after, re.I))


def _is_the_company(block: str, there: re.Match, ordinary: bool) -> bool:
    """Whether these words are the company, and not a word of the language or
    the beginning of another name. ``ordinary``: the document uses the word in
    lower case too, so "Target" alone may be a bonus — then only with its legal
    form. "Delta Dental" is not Delta, "Shell Oil Products" not Shell."""
    if not block[there.start()].isupper() and not block[there.start()].isdigit():
        return False
    after = block[there.end():there.end() + 40]
    if re.match(rf",?\s+{_FORM_WORD}", after):
        return True
    if ordinary:
        return False
    follows = re.match(r"\s+([A-Z][\w&-]*)", after)
    return not follows or bool(_POST.fullmatch(follows.group(1)))


def _quote(block: str, named: int, there: re.Match) -> str:
    """The passage in the document's words: from the name to past the company,
    the middle left out where a biography lies between."""
    end = min(len(block), there.end() + _AFTER)
    if end - named <= _QUOTE:
        return block[named:end].strip()
    return f"{block[named:named + 80].strip()} … {block[max(named, there.start() - 200):end].strip()}"


def proof_in(raw: str, names: list[str], companies: list[str]) -> str | None:
    """The passage of a document that gives the person a post at the other
    company, or None. ``names``: the person as either entry spells them;
    ``companies``: what the other company is called (`company_names`)."""
    text = blocks(raw)
    whole = " \n ".join(text)
    for given, surname in dict.fromkeys(w for n in names if (w := _words(n))):
        if not _full_name(given, surname).search(whole):
            continue                                            # the surname alone is somebody of that name
        ours = _full_name(given, surname).pattern
        if _only_one_of_the_surname(whole, given, surname):     # … and then "Mr. Gould", and "Vishal" of one colleague
            ours += rf"|\b{_TITLE}\s+{re.escape(surname)}\b|(?<=[.!?]\s){re.escape(given)}\b"
        ours = re.compile(ours, re.I)
        for company in companies:
            ordinary = " " not in company and re.search(rf"\b{re.escape(company.lower())}\b", whole) is not None
            pattern, low = re.compile(rf"\b{re.escape(company)}\b", re.I), company.casefold()
            for block in text:
                if low not in block.casefold():
                    continue
                for there in pattern.finditer(block):
                    if not _is_the_company(block, there, ordinary):
                        continue
                    about = _about(block, there.start(), ours)
                    if about and _post_there(block, about[1], there):
                        return _quote(block, about[0], there)
    return None


# ── Whom and what to ask about ───────────────────────────────────────────────

_FORM = re.compile(r"[\s,]+(?:&\s*)?(?:inc|incorporated|corp|corporation|co|company|plc|ltd|limited|llc|l\.l\.c|lp|l\.p|llp|sa|s\.a|"
                   r"nv|n\.v|ag|se|holdings?|sab de cv|s\.a\.b\. de c\.v)\.?$", re.I)


def company_names(name: str, others: list[str] | None = None) -> list[str]:
    """What a filing may call a company: its name without EDGAR's tag and the
    legal form ("OCCIDENTAL PETROLEUM CORP /DE/" → "OCCIDENTAL PETROLEUM"), and
    the first two of its other names that are not that name again ("Saudi
    Aramco" beside Saudi Arabian Oil)."""
    out: list[str] = []
    for n in [name, *(others or [])]:
        short = re.sub(r"\s*/[A-Za-z]{2,3}/?\s*$", "", _plain(n)).strip(" .,/")
        while (cut := _FORM.sub("", short).strip(" .,")) != short and len(cut) >= MIN_COMPANY_NAME:
            short = cut
        if len(short) >= MIN_COMPANY_NAME and short.isascii() and not any(
                short.casefold() in o.casefold() or o.casefold() in short.casefold() for o in out):
            out.append(short)
        if len(out) == 3:
            break
    return out


def _companies(session, person_id: str) -> list[dict]:
    """The companies a person is tied to — the posts, then the holdings, then
    what a 13D filing group says: the company it holds and its other parties —
    each {id, cik, names}, `MAX_COMPANIES` at most of either kind."""
    def read(query: str) -> list[dict]:
        rows: dict[str, dict] = {}
        for r in session.run(query, id=person_id):
            rows.setdefault(r.get("id"), {"id": r.get("id"), "cik": r.get("cik"), "names": company_names(
                r.get("name") or "", [*(r.get("aliases") or []), *(r.get("others") or [])])})
        return [c for c in rows.values() if c["names"]]
    columns = "e.id AS id, e.name AS name, e.sec_cik AS cik, e.aliases AS aliases, e.other_names AS others"
    own = [*read(f"MATCH (p:Person {{id: $id}})-[:HAS_ROLE]->(e:Entity) RETURN {columns}"),
           *read(f"MATCH (p:Person {{id: $id}})-[:OWNS]->(e:Entity) RETURN {columns}")]
    group = [*read(f"MATCH (p:Person {{id: $id}})-[:MEMBER_OF]->(g:VotingGroup)-[:OWNS]->(e:Entity) RETURN {columns}"),
             *read(f"MATCH (p:Person {{id: $id}})-[:MEMBER_OF]->(g:VotingGroup)<-[:MEMBER_OF]-(e:Entity) RETURN {columns}")]
    out: dict[str, dict] = {}
    for c in [*own[:MAX_COMPANIES], *group[:MAX_COMPANIES]]:
        out.setdefault(c["id"], c)
    return list(out.values())


def _may_be_one(a: dict, b: dict) -> bool:
    """Whether a filing may decide the pair: birth dates that differ by a year
    or more are two people's, and no passage about one of them says otherwise."""
    years = {str(p.get("birth_date"))[:4] for p in (a, b) if p.get("birth_date")}
    return len(years) < 2


def pairs_to_ask(groups: list[dict]) -> list[tuple[dict, dict]]:
    """The pairs of the check's review list a filing can settle: one name,
    nothing in common but it, and no certainty that they are two."""
    out = []
    for g in groups:
        if g["confidence"] == "high" or not g["reason"].startswith("same name/alias") or any(c in g["reason"] for c in _CERTAIN):
            continue
        members = g["members"]
        out += [(a, b) for i, a in enumerate(members) for b in members[i + 1:] if _may_be_one(a, b)]
    return out


def _in_order(hits: list[dict]) -> list[dict]:
    """The hits as they are opened: by form (`_FORM_ORDER`), the newest first."""
    def rank(hit: dict) -> int:
        form = (hit.get("_source") or {}).get("form") or ""
        return next((i for i, forms in enumerate(_FORM_ORDER) if form.startswith(forms)), len(_FORM_ORDER))
    newest = sorted(hits, key=lambda h: (h.get("_source") or {}).get("file_date") or "", reverse=True)
    return sorted(newest, key=rank)


class _Asked:
    """What one pair has cost so far."""

    def __init__(self):
        self.searches, self.documents, self.seen = 0, 0, set()


def _find(names: list[str], filer: dict, other: dict, asked: _Asked) -> dict | None:
    """A filing by or about ``filer`` that gives the person a post at ``other``."""
    surnames = dict.fromkeys(w[1] for n in names if (w := _words(n)))
    for company in other["names"]:
        if any(company.casefold() in n.casefold() for n in filer["names"]):
            continue                                            # every filing of BlackRock's names BlackRock
        for surname in surnames:
            if asked.searches >= MAX_SEARCHES:
                return None
            asked.searches += 1
            found = sec_client.search({"q": f'"{surname}" "{company}"', "ciks": str(filer["cik"]).zfill(10)})
            hits = [h for h in (found.get("hits") or {}).get("hits") or [] if ":" in (h.get("_id") or "")]
            opened = 0
            for hit in _in_order(hits):
                accession, file = hit["_id"].split(":", 1)
                url = (f"https://www.sec.gov/Archives/edgar/data/{int(filer['cik'])}/{accession.replace('-', '')}/{file}")
                if url in asked.seen or not file.lower().endswith((".htm", ".html", ".txt", ".xml")):
                    continue
                if asked.documents >= MAX_DOCUMENTS or opened >= DOCUMENTS_PER_SEARCH:
                    break
                opened += 1
                asked.documents += 1
                asked.seen.add(url)
                quote = proof_in(sec_client._get_text(url), names, other["names"])
                if quote:
                    source = hit.get("_source") or {}
                    return {"url": url, "form": source.get("form"), "filed": source.get("file_date"), "quote": quote}
    return None


def prove(a: dict, b: dict) -> dict | None:
    """The filing that shows two entries of the check to be one person —
    {url, form, filed, quote} — or None. Either company's filings may say it."""
    with db.get_session() as session:
        mine, theirs = _companies(session, a["id"]), _companies(session, b["id"])
    if {c["id"] for c in mine} & {c["id"] for c in theirs}:
        return None                                             # one company: the check has judged that
    names, asked = [a.get("full_name") or "", b.get("full_name") or ""], _Asked()
    for filers, others in ((mine, theirs), (theirs, mine)):
        for filer in filers:
            for other in others if filer.get("cik") else []:
                proof = _find(names, filer, other, asked)
                if proof:
                    return proof
    return None


def join_proved_persons(apply: bool = True, seed_ids: list[str] | None = None, max_pairs: int = MAX_PAIRS) -> dict:
    """Ask about the pairs the duplicate check leaves to a human, and join those
    a filing proves; the merge log keeps the filing. The check then looks at the
    joined ones again: with the companies of both, a third entry may be theirs.
    Returns {"asked", "proved": [{keep_id, keep_name, name, url, form, filed,
    quote}], "followed": what the check joined after them, "lost", "left": pairs
    beyond ``max_pairs``}."""
    from app.person_dedup import deduplicate_high_confidence, scan_duplicate_groups
    from app.person_merge import merge_person_records
    pairs = pairs_to_ask(scan_duplicate_groups(seed_ids=seed_ids))
    out = {"asked": 0, "proved": [], "followed": 0, "lost": 0, "left": max(0, len(pairs) - max_pairs)}
    moved: dict[str, str] = {}                                  # an entry this run merged away or re-keyed → where it lives

    def now(entry: dict) -> dict:
        pid = entry["id"]
        while pid in moved:
            pid = moved[pid]
        return {**entry, "id": pid}
    for a, b in pairs[:max_pairs]:
        a, b = now(a), now(b)
        if a["id"] == b["id"]:
            continue
        out["asked"] += 1
        try:
            proof = prove(a, b)
        except httpx.HTTPError as exc:
            out["lost"] += 1
            log.warning("SEC EDGAR: %r at %s and %s not asked about — %s", a.get("full_name"), a["id"], b["id"], exc)
            continue
        if not proof:
            continue
        # the check's own order of who is kept: the Wikidata entry, whose label is the name
        keep, dup = (b, a) if b.get("wikidata_id") and not a.get("wikidata_id") else (a, b)
        kept = keep["id"]
        if apply:
            kept = merge_person_records(keep["id"], dup["id"], reason=REASON, evidence_url=proof["url"])
            moved.update({old: kept for old in (keep["id"], dup["id"]) if old != kept})
        out["proved"].append({"keep_id": kept, "keep_name": keep.get("full_name"), "name": dup.get("full_name"), **proof})
        log.info("%r (%s) and %r (%s) are one person: %s of %s — %s", keep.get("full_name"), keep["id"], dup.get("full_name"),
                 dup["id"], proof["form"], proof["filed"], proof["url"])
    if apply and out["proved"]:
        out["followed"] = deduplicate_high_confidence(
            apply=True, seed_ids=list({now({"id": p["keep_id"]})["id"] for p in out["proved"]}))["merged_count"]
    return out
