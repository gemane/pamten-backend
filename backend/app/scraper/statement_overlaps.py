"""The same shares in several holders' own statements — found, kept, and read by a model.

A holder's statement of beneficial ownership counts every share the holder
can vote or sell, whoever else reports it too. América Móvil's CEO files a
Form 3 whose row "By Spouse" is 29,762,794,676 Series B shares; its footnote
says they are the Control Trust's 17,742,515,522, Control Empresarial's
10,933,355,873, GFI's 196,009,735 and his spouse's own — three holders that
file their own statements. Added up, the Series B came to 103.3 %. At Dick's
Sporting Goods three Schedules 13D each count Overbrook235 LLC's 12,056,390
shares (findings items 134(3) and 170).

No table lists these holders side by side, so `proxy_footnotes` — which reads
ONE filing's footnotes — never sees them. This module reads the statements
themselves, behind the same locks:

1. **The model proposes, code checks** (`check`): both names are holders in
   question, the quote stands word for word in ONE passage of one of the
   statements and is prose, and the share counts bear it out — a holder said
   to be wholly inside another does not report more shares, and its count
   stands in that other holder's statement.
2. **A minimum model** (`proxy_footnotes.meets_minimum`), every answer with
   its model, prompt version and who asked.
3. **Nothing is asked twice**: a case — the holders and the very statements
   they stand on — is one record in the bucket under ``footnotes/statements/``
   (`key_for`), texts and answers. A rebuild reads it and spends no token;
   a holder's NEW statement makes a new case, and the old answer goes out of
   force with the statement it read.

Which companies are looked at (`find_cases`) — no model is asked about the
rest:

* ``over_100``: one security's stated holders add up past 100 %;
* ``count``: one holder's share count stands in ANOTHER holder's statement
  (a Schedule 13D or a Form 3/4/5 — the statements of insiders) — the cheap
  sign of one block reported twice (Dick's adds up to less than 100 %).

What is sent is the statement's primary document without addresses, phone
numbers, signatures and filer credentials (`statement_text`).

The model is asked by `manage.py statement-overlaps` only. What the answers
DO: `manage.py mark-statement-overlaps` (a finishing step, no model, no
EDGAR) puts the `counted_in*` mark (`edge_schema.COUNTED_IN`,
``counted_in_read_from`` = "statement") on the inner holder's edge, and a
company's total leaves that holder out (`ownership_summary._looked_through`).
The stake stays as filed.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone

from app import objectstore
from app.config import settings
from app.db.anchors import edges_sql
from app.scraper.proxy_footnotes import BASES, EXTENTS, WHOLLY, _squash, meets_minimum, model_rank

log = logging.getLogger(__name__)

PREFIX = "footnotes/statements/"
#: the cases the bucket holds, by key: the marking pass reads this one object
#: instead of asking the bucket about every company
INDEX = PREFIX + "_index.json"
RECORD_VERSION = 1
#: bump with every change of `PROMPT`
PROMPT_VERSION = 1
#: what the marks of this reader say they were read from (`counted_in_read_from`)
READ_FROM = "statement"

#: the statements of holders: Schedules 13D/G and the ownership forms (an
#: edge from a Form 3 or 5 is written as "Form 4" today; the others are named
#: for the day that changes)
BENEFICIAL = ("13D", "13D/A", "13G", "13G/A")
INSIDER = ("13D", "13D/A", "Form 3", "Form 4", "Form 5")
KINDS = tuple(dict.fromkeys(BENEFICIAL + INSIDER))
#: a holder below this adds nothing worth a request (GFI's 0.33 % of América
#: Móvil is the smallest block seen that another statement counts again)
MIN_PCT = 0.1
#: the largest holders of a case — what bounds a request
HOLDERS_MAX = 12
#: characters kept of one statement's primary document
STATEMENT_MAX = 20_000
#: a share count smaller than this is found in any text by chance
MIN_COUNT = 10_000
_OVER_100_TOL = 0.5
#: how far the inner holder's count may pass the outer's (statements of
#: different days), and how far two counts of "one block" may differ
_COUNT_TOL = 0.01

PROMPT = """\
You read the statements of beneficial ownership that several holders of one \
US-listed company filed with the SEC (Schedule 13D or 13G, Forms 3, 4, 5), and \
decide which holders report the same shares.

You get: a list "HOLDERS IN QUESTION" (name, percent of the class, share \
count, and the statement the figure comes from), then the text of each \
statement. A statement from a structured filing is shown as lines \
"field: value"; its footnotes and remarks are lines of their own.

A holder reports as beneficially owned every share it can vote or sell, so \
the same shares often stand in two statements: a person and the trust or \
company they control, a parent and its subsidiary, co-trustees, spouses, a \
manager and the fund it manages, the parties to a voting agreement. The \
statements say so — in a footnote ("By Spouse", "held by …"), in the remarks, \
or in Items 2 to 6 of a Schedule 13D.

There is NO overlap when each holder only counts its own shares — also when \
the percentages add up to more than 100 % because each statement counts the \
holder's own options, warrants or exchangeable units in its own denominator. \
Then report nothing and set independent to true.

Decide ONLY from the text given. Do not use outside knowledge about the \
company or the people.

For every pair of HOLDERS IN QUESTION whose shares overlap, report one relation:
- inner: the holder whose shares are (wholly or partly) counted in the other's
- outer: the holder whose statement includes them. When two holders report one \
identical block and neither is inside the other, use extent "same_block" and \
put either one as inner.
- extent: "full" (all of inner's shares are in outer's count), "partial" (only \
some of them), "same_block", or "unclear"
- basis: "stated" when a statement says the relation outright, naming the \
other party (by name or by a term the text defines); "inferred" when you join \
a statement with a matching share count, or with a party it does not name
- quote: ONE sentence or clause copied character for character from ONE \
passage of one of the statements that states or supports the relation — \
running text, never a "field: value" line of numbers. No ellipsis, no \
paraphrase, no corrected typos.

Use the names exactly as written under HOLDERS IN QUESTION. Report a relation \
only when the text supports it; when in doubt, leave it out. not_a_holder \
stays empty unless a name in the list is plainly no holder.
"""


# ── a statement as text ───────────────────────────────────────────────────────

_INDEX_URL = re.compile(r"-index\.html?$")
_ACCESSION = re.compile(r"(?<!\d)(\d{10})-?(\d{2})-?(\d{6})(?!\d)")
#: subtrees and fields of a structured filing that say nothing about who owns
#: what and name people's homes and phone numbers
_SKIP = re.compile(r"address|street|city$|zipcode|phone|credential|^ccc$|signature|authorizedpersons|notificationinfo"
                   r"|statedescription|ownercountry|stateorcountry|^email|contact", re.IGNORECASE)
#: a leaf called this takes its parent's name ("sharesOwnedFollowingTransaction: 57174804")
_BARE = ("value",)


def accession_of(url: str | None) -> str | None:
    """The accession number in a filing URL: "0001140361-26-010293"."""
    m = None
    for m in _ACCESSION.finditer(url or ""):
        pass                                  # the last one: the path's CIK folder can be ten digits too
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def submission_url(url: str | None) -> str | None:
    """A filing's complete submission text file, from its index page's URL —
    what an edge's `source_url` is for a statement."""
    return _INDEX_URL.sub(".txt", url) if url and _INDEX_URL.search(url) else None


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _xml_lines(xml: str) -> list[str]:
    from lxml import etree
    root = etree.fromstring(xml.encode(), parser=etree.XMLParser(recover=True, resolve_entities=False, no_network=True))
    if root is None:
        return []
    lines: list[str] = []

    def walk(el, parent: str) -> None:
        tag = _local(el.tag)
        if not tag or _SKIP.search(tag):
            return
        children = [c for c in el if isinstance(c.tag, str)]
        label = parent if tag in _BARE and parent else tag
        mark = el.get("id")
        text = _squash(el.text or "")
        if not children:
            if text:
                lines.append(f"{label}{' ' + mark if mark else ''}: {text}")
            elif mark:
                lines.append(f"{label}: {mark}")
            return
        # a record of several fields gets a heading; a wrapper around one value does not
        if len(children) > 1 and not all(_local(c.tag) in _BARE or _local(c.tag) == "footnoteId" for c in children):
            lines.append(f"[{tag}]")
        for c in children:
            walk(c, tag)

    walk(root, "")
    return lines


def statement_text(raw: str) -> str:
    """The primary document of a complete submission text file as plain text:
    a structured filing (Form 3/4/5, a Schedule 13D/G since 2024) one "field:
    value" line per field, addresses, phone numbers, signatures and filer
    credentials left out (`_SKIP`); an older statement its running text, one
    line. At most STATEMENT_MAX characters."""
    m = re.search(r"<DOCUMENT>(.*?)</DOCUMENT>", raw or "", re.DOTALL)
    doc = m.group(1) if m else (raw or "")
    body = re.search(r"<TEXT>(.*)", doc, re.DOTALL)
    body = body.group(1) if body else doc
    xml = re.search(r"<XML>(.*?)</XML>", body, re.DOTALL)
    if xml:
        text = "\n".join(_xml_lines(xml.group(1).strip()))
    else:
        from app.scraper.sec_13dg_text import _plain_text
        text = _plain_text(body).strip()
    return text[:STATEMENT_MAX]


def fetch_text(url: str) -> str:
    """One statement's text from EDGAR (our copy of the filing first)."""
    from app.scraper import sec_client
    target = submission_url(url)
    return statement_text(sec_client._get_text(target)) if target else ""


# ── the holders the graph has, and the cases among them ───────────────────────

def holders_in_graph() -> dict[str, list[dict]]:
    """Issuer id → its holders by a statement: the open edges with a stated
    percent that are not stale and no shortcut, from a Schedule 13D/G or an
    ownership form — [{"issuer", "issuer_name", "id", "name", "pct", "shares",
    "share_class", "form", "url", "filed"}]."""
    from app.db.arcadedb import run_query
    forms = " OR ".join(f"r.filing_type = '{f}'" for f in KINDS)          # Cypher takes no list literal
    rows = run_query(
        f"MATCH (o)-[r:OWNS]->(e:Entity) WHERE ({forms}) AND r.until IS NULL AND r.stake_percent IS NOT NULL "
        "AND r.source_url IS NOT NULL AND COALESCE(r.shortcut, false) <> true AND COALESCE(r.stale, false) <> true "
        "RETURN e.id AS issuer, e.name AS issuer_name, o.id AS id, coalesce(o.name, o.full_name) AS name, "
        "r.stake_percent AS pct, r.shares AS shares, r.share_class AS share_class, r.filing_type AS form, "
        "r.source_url AS url, r.source_date AS filed") or []
    out: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("id") and r.get("name") and accession_of(r.get("url")):
            out.setdefault(r["issuer"], []).append({**dict(r), "filed": str(r.get("filed") or "")[:10]})
    return out


def _class_key(title: str | None) -> str | None:
    from app.ownership_summary import _class_key as key
    return key(title)


def _count_in(count, text: str) -> bool:
    """Whether a share count stands in a text, written with or without
    thousands separators, as a number of its own."""
    if not isinstance(count, (int, float)) or count < MIN_COUNT or count != int(count):
        return False
    n = int(count)
    return any(re.search(r"(?<![\d,.])" + re.escape(form) + r"(?![\d]|[,.]\d)", text) for form in (f"{n:,}", str(n)))


def _question(holders: list[dict]) -> list[dict]:
    """The holders a case asks about: the largest first, two of one name left
    out (the check could not tell them apart)."""
    seen: dict[str, int] = {}
    for h in holders:
        seen[_squash(h["name"]).casefold()] = seen.get(_squash(h["name"]).casefold(), 0) + 1
    unique = [h for h in holders if seen[_squash(h["name"]).casefold()] == 1]
    return sorted(unique, key=lambda h: (-h["pct"], h["name"]))[:HOLDERS_MAX]


def find_cases(by_issuer: dict[str, list[dict]], text_of=fetch_text, company: str | None = None) -> tuple[list[dict], list[str]]:
    """(the cases among the graph's holders, what could not be read).

    A case: {"issuer", "name", "share_class", "reason", "sum", "holders",
    "texts": {url: text}} — ``reason`` "over_100" (the class's holders add up
    past 100 %: all of them, the largest HOLDERS_MAX) or "count" (the holders
    one of whose share counts stands in another's insider statement, as far as
    such findings connect them). ``text_of`` is asked for the statements of the
    cases and for the insider statements of every company with two holders."""
    cases: list[dict] = []
    lost: list[str] = []
    texts: dict[str, str] = {}

    def text(url: str) -> str:
        if url not in texts:
            try:
                texts[url] = text_of(url) or ""
            except Exception as exc:  # noqa: BLE001 - one filing that cannot be read
                texts[url] = ""
                lost.append(f"{url}: {exc}")
        return texts[url]

    for issuer in sorted(by_issuer, key=lambda i: (by_issuer[i][0].get("issuer_name") or "", i)):
        rows = by_issuer[issuer]
        name = rows[0].get("issuer_name") or issuer
        if company and company.casefold() not in name.casefold() and company != issuer:
            continue
        by_class: dict = {}
        for h in rows:
            if h["pct"] >= MIN_PCT:
                by_class.setdefault(_class_key(h.get("share_class")), []).append(h)
        for group in by_class.values():
            if len(group) < 2:
                continue
            total = round(sum(h["pct"] for h in group), 2)
            base = {"issuer": issuer, "name": name, "share_class": max(group, key=lambda h: h["pct"]).get("share_class"),
                    "sum": total}
            if total > 100 + _OVER_100_TOL:
                holders = _question(group)
                if len(holders) > 1:
                    cases.append({**base, "reason": "over_100", "holders": holders,
                                  "texts": {h["url"]: text(h["url"]) for h in holders}})
                continue
            # one holder's count in another holder's insider statement
            linked: dict[int, set[int]] = {}
            for j, b in enumerate(group):
                if b["form"] not in INSIDER:
                    continue
                for i, a in enumerate(group):
                    if (i != j and a["id"] != b["id"] and accession_of(a["url"]) != accession_of(b["url"])
                            and _count_in(a.get("shares"), text(b["url"]))):
                        linked.setdefault(i, set()).add(j)
                        linked.setdefault(j, set()).add(i)
            done: set[int] = set()
            for start in sorted(linked):
                if start in done:
                    continue
                part, todo = set(), [start]
                while todo:
                    k = todo.pop()
                    if k not in part:
                        part.add(k)
                        todo.extend(linked[k] - part)
                done |= part
                holders = _question([group[k] for k in sorted(part)])
                if len(holders) > 1:
                    cases.append({**base, "reason": "count", "holders": holders,
                                  "texts": {h["url"]: text(h["url"]) for h in holders}})
    return cases, lost


# ── the record in the bucket ──────────────────────────────────────────────────

def _holder_key(name: str, url: str) -> str:
    return f"{accession_of(url)}|{_squash(name).casefold()}"


def key_for(holders: list[dict]) -> str:
    """``footnotes/statements/{digest}.json`` of a case: its holders by name
    and the accession of the statement each stands on — no node id, so the
    key outlives a rebuild, and a holder's newer statement is another case."""
    digest = hashlib.sha256("\n".join(sorted(_holder_key(h["name"], h["url"]) for h in holders)).encode()).hexdigest()
    return f"{PREFIX}{digest[:32]}.json"


def _read(key: str) -> dict | None:
    blob = objectstore.get(key)
    if not blob:
        return None
    try:
        return json.loads(blob)
    except ValueError:
        log.warning("statement overlaps: %s is not JSON — ignored", key)
        return None


def index() -> dict | None:
    """The cases kept, by key: {key: {"name", "share_class"}} — {} when none
    is, None when the bucket is off or its index cannot be read (which says
    nothing about the marks in the graph)."""
    if not objectstore.enabled():
        return None
    try:
        blob = objectstore.get(INDEX)
        return json.loads(blob) if blob else {}
    except Exception as exc:  # noqa: BLE001 - a bucket that does not answer
        log.warning("statement overlaps: the index could not be read: %s", exc)
        return None


def save(record: dict) -> bool:
    """Write a case and name it in the index."""
    if not objectstore.put(record["key"], json.dumps(record, ensure_ascii=False).encode(), "application/json"):
        return False
    known = index()
    if known is None:
        return False
    if record["key"] not in known:
        known[record["key"]] = {"name": record.get("name"), "share_class": record.get("share_class")}
        return bool(objectstore.put(INDEX, json.dumps(known, ensure_ascii=False, sort_keys=True).encode(), "application/json"))
    return True


def record_of(case: dict) -> dict:
    """The case's record: the one in the bucket, else a new one (not saved
    here) — holders without node ids, statements with their text."""
    key = key_for(case["holders"])
    record = _read(key) if objectstore.enabled() else None
    if record and record.get("v") == RECORD_VERSION:
        return record
    urls = list(dict.fromkeys(h["url"] for h in case["holders"]))
    return {
        "v": RECORD_VERSION, "key": key, "name": case["name"], "share_class": case.get("share_class"),
        "reason": case["reason"], "sum": case.get("sum"),
        "kept_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "holders": [{"name": h["name"], "pct": h["pct"], "shares": h.get("shares"), "form": h.get("form"),
                     "filed": h.get("filed"), "url": h["url"]} for h in case["holders"]],
        "statements": [{"url": u, "text": case["texts"].get(u) or ""} for u in urls],
        "answers": (record or {}).get("answers") or [],
    }


def case_text(record: dict) -> str:
    """What the model is given for one case."""
    number = {s["url"]: i for i, s in enumerate(record["statements"], 1)}

    def shares(h):
        return f"{int(h['shares']):,} shares" if isinstance(h.get("shares"), (int, float)) else "share count not stated"
    lines = [f"COMPANY: {record['name']}", f"SHARE CLASS IN QUESTION: {record.get('share_class') or 'not named'}",
             "HOLDERS IN QUESTION (holder : percent of the class : shares : statement):"]
    lines += [f"- {h['name']} : {h['pct']} : {shares(h)} : STATEMENT {number[h['url']]}" for h in record["holders"]]
    for s in record["statements"]:
        of = [h for h in record["holders"] if h["url"] == s["url"]]
        lines += ["", f"=== STATEMENT {number[s['url']]} ({of[0].get('form') or 'statement'}, filed {of[0].get('filed') or '?'}; "
                      f"the source of: {'; '.join(h['name'] for h in of)}) ===", s["text"]]
    return "\n".join(lines)


# ── the check ─────────────────────────────────────────────────────────────────

_WORD = re.compile(r"[A-Za-z]{3,}")


def _holder_of(name: str, holders: list[dict]) -> dict | None:
    want = _squash(name).casefold()
    hits = [h for h in holders if _squash(h["name"]).casefold() == want]
    return hits[0] if len(hits) == 1 else None


def _passage_of(quote: str, record: dict) -> str | None:
    """The statement (its URL) one passage of which holds the quote: one line
    of a structured filing — a quote cannot run from one field into the next —
    or the running text of an older one."""
    for s in record.get("statements") or []:
        if any(quote in _squash(line) for line in (s.get("text") or "").split("\n")):
            return s["url"]
    return None


def _counts_contradict(inner: dict, outer: dict, extent: str) -> bool:
    a, b = inner.get("shares"), outer.get("shares")
    if not all(isinstance(x, (int, float)) and x > 0 for x in (a, b)):
        return False
    if extent == "full":
        return a > b * (1 + _COUNT_TOL)
    if extent == "same_block":
        return abs(a - b) > max(a, b) * _COUNT_TOL
    return False


def _count_is_named(inner: dict, outer: dict, record: dict) -> bool:
    """Whether the outer holder's statement names the inner holder's share
    count — what makes "all of these shares are in that count" more than a
    sentence about control. Carlos Slim Domit's Form 3 says he "may be deemed
    to beneficially own the Series B Shares held by GFI", and its rows hold
    none of GFI's 196,009,735: the words alone would have put GFI inside a
    count that leaves it out. A holder without a stated count cannot be
    checked this way and passes."""
    if not isinstance(inner.get("shares"), (int, float)):
        return True
    text = next((s.get("text") or "" for s in record.get("statements") or [] if s["url"] == outer["url"]), "")
    return _count_in(inner["shares"], text)


def check(answer: dict, record: dict) -> tuple[list[dict], list[dict]]:
    """(the relations that stand, those dropped with the reason). A relation
    stands when both names are holders in question, they differ, extent and
    basis are of the vocabulary, the quote is prose standing word for word in
    one passage of one statement, the two stand on different statements, and
    the share counts bear it out: a holder wholly inside another reports no
    more shares than that one and its count stands in that one's statement
    (`_count_is_named`); one block is one count."""
    holders = record.get("holders") or []
    good, bad = [], []
    seen: set[frozenset] = set()
    for r in answer.get("relations") or []:
        inner, outer = _holder_of(r.get("inner") or "", holders), _holder_of(r.get("outer") or "", holders)
        quote = _squash(r.get("quote") or "")
        where = _passage_of(quote, record) if len(quote) >= 20 else None
        why = None
        if not inner or not outer:
            why = "a name that is no holder in question"
        elif inner is outer:
            why = "a holder inside itself"
        elif accession_of(inner["url"]) == accession_of(outer["url"]):
            why = "both stand on one statement, which gives each its own count"
        elif r.get("extent") not in EXTENTS:
            why = "an unknown extent"
        elif r.get("basis") not in BASES:
            why = "an unknown basis"
        elif not where:
            why = "the quote is in no passage of the statements"
        elif len(_WORD.findall(quote.split(": ", 1)[-1])) < 4:
            why = "the quote is a line of figures, not a statement"
        elif _counts_contradict(inner, outer, r["extent"]):
            why = "the share counts contradict it"
        elif r["extent"] == "full" and not _count_is_named(inner, outer, record):
            why = "the outer holder's statement does not name the inner holder's share count"
        elif frozenset((inner["name"], outer["name"])) in seen:
            why = "the pair is reported twice"
        if why:
            bad.append({**r, "rejected": why})
            continue
        seen.add(frozenset((inner["name"], outer["name"])))
        good.append({"inner": inner["name"], "outer": outer["name"], "extent": r["extent"], "basis": r["basis"],
                     "quote": quote, "url": where})
    return good, bad


# ── asking, and what is used ──────────────────────────────────────────────────

def answer_for(record: dict | None) -> dict | None:
    """The answer in force for a case: of the answers to the CURRENT prompt by
    a model that meets the minimum, the most capable model's, the newest."""
    best = None
    for a in (record or {}).get("answers") or []:
        if a.get("prompt") != PROMPT_VERSION or not meets_minimum(a.get("model")):
            continue
        rank = (model_rank(a["model"]), a.get("asked_at") or "")
        if best is None or rank >= best[0]:
            best = (rank, a)
    return best[1] if best else None


def _asked(record: dict, model: str) -> bool:
    return any(a.get("prompt") == PROMPT_VERSION and a.get("model") == model for a in record.get("answers") or [])


def ask(record: dict, model: str | None = None, by: str = "operator", again: bool = False) -> dict:
    """Ask the model about a case this model has not answered at this prompt
    yet (``again``: ask anyway), check the answer and store it with the case.
    Returns {"asked", "kept", "relations", "rejected", "input_tokens",
    "output_tokens"}. Raises `footnote_model.Unavailable` when the model cannot
    be asked — no answer is stored then, the holders stay as filed."""
    from app.scraper import footnote_model
    model = model or settings.FOOTNOTE_MODEL
    if not meets_minimum(model):
        raise footnote_model.Unavailable(f"{model} is below the minimum model {settings.FOOTNOTE_MIN_MODEL}")
    out = {"asked": 0, "kept": 0, "relations": 0, "rejected": 0, "input_tokens": 0, "output_tokens": 0}
    if _asked(record, model) and not again:
        out["kept"] = 1
        return out
    reply = footnote_model.ask(case_text(record), model, prompt=PROMPT)
    good, bad = check(reply, record)
    record.setdefault("answers", []).append({
        "model": model, "served_by": reply.get("model"), "prompt": PROMPT_VERSION, "by": by,
        "asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "relations": good, "rejected": bad, "not_a_holder": reply.get("not_a_holder") or [],
        "independent": bool(reply.get("independent")),
        "input_tokens": reply.get("input_tokens"), "output_tokens": reply.get("output_tokens"),
    })
    save(record)
    out.update(asked=1, relations=len(good), rejected=len(bad),
               input_tokens=reply.get("input_tokens") or 0, output_tokens=reply.get("output_tokens") or 0)
    return out


def counted_in(record: dict | None, owners: dict[str, str]) -> dict[str, dict]:
    """What the answer in force says about the owners the graph holds: inner
    owner id → the mark (`edge_schema.COUNTED_IN`). ``owners``: holder name →
    owner id, for the holders of the case that still stand on the statement
    the case read. Only the relations a sum may act on (`WHOLLY`), and only
    between two such holders. A holder inside several others (Overbrook235's
    block in two persons' statements) is marked as counted in the largest."""
    answer = answer_for(record)
    pct = {h["name"]: h["pct"] for h in (record or {}).get("holders") or []}
    out: dict[str, dict] = {}
    best: dict[str, float] = {}
    for r in (answer or {}).get("relations") or []:
        me, other = owners.get(r["inner"]), owners.get(r["outer"])
        if r["extent"] not in WHOLLY or not me or not other or me == other:
            continue
        if me in out and pct.get(r["outer"], 0) <= best[me]:
            continue
        best[me] = pct.get(r["outer"], 0)
        out[me] = {"counted_in": other, "counted_in_extent": r["extent"], "counted_in_basis": r["basis"],
                   "counted_in_quote": r["quote"], "counted_in_via": None, "counted_in_model": answer["model"],
                   "counted_in_source_url": r.get("url"), "counted_in_read_from": READ_FROM}
    return out


# ── the manual pass (manage.py statement-overlaps) ────────────────────────────

def read_statements(company: str | None = None, limit: int | None = None, dry_run: bool = False,
                    model: str | None = None, again: bool = False) -> dict:
    """Find the cases among the graph's holders, keep each with its statements
    in the bucket, and ask the model about those it has not answered.
    ``dry_run``: say what would be asked, ask nobody, keep nothing. Stops at the
    first `Unavailable` (a missing key, a token limit).
    Returns {"companies", "cases", "asked", "kept", "relations", "rejected",
    "input_tokens", "output_tokens", "to_ask", "worst_case", "stopped", "lines"}."""
    from app.scraper import footnote_model
    out = {"companies": 0, "cases": 0, "asked": 0, "kept": 0, "relations": 0, "rejected": 0,
           "input_tokens": 0, "output_tokens": 0, "to_ask": 0, "worst_case": 0, "stopped": None, "lines": []}
    asked_model = model or settings.FOOTNOTE_MODEL
    by_issuer = holders_in_graph()
    out["companies"] = len(by_issuer)
    cases, lost = find_cases(by_issuer, company=company)
    out["lines"] += [f"not read: {x}" for x in lost]
    for case in cases[:limit] if limit else cases:
        out["cases"] += 1
        record = record_of(case)
        have = answer_for(record)
        why = (f"{case['sum']} %" if case["reason"] == "over_100"
               else "a holder's share count stands in another's statement")
        out["lines"].append(f"{case['name']} — {case.get('share_class') or 'class not named'}: {len(record['holders'])} holders, "
                            f"{len(record['statements'])} statements, {why} "
                            f"({'answered by ' + have['model'] if have else 'no answer yet'})")
        if again or not _asked(record, asked_model):
            out["to_ask"] += 1
            out["worst_case"] += footnote_model.worst_case(case_text(record), prompt=PROMPT)
        if dry_run:
            continue
        try:
            res = ask(record, model=model, again=again)
        except footnote_model.Unavailable as exc:
            out["stopped"] = str(exc)
            break
        for k in ("asked", "kept", "relations", "rejected", "input_tokens", "output_tokens"):
            out[k] += res[k]
        if res["asked"]:
            out["lines"].append(f"    asked: {res['relations']} relation(s) stand, {res['rejected']} dropped by the check")
    return out


# ── the marks (manage.py mark-statement-overlaps) ─────────────────────────────

def marks_wanted(by_issuer: dict[str, list[dict]], records: list[dict]) -> dict[tuple[str, str], dict]:
    """(owner id, issuer id) → the mark, from the cases whose holders still
    stand on the statements the case read. A relation is put in force only
    between two holders that both still do: a holder who has filed since, or
    sold, takes the relations about it out of force."""
    standing: dict[str, list[dict]] = {}
    for rows in by_issuer.values():
        for h in rows:
            standing.setdefault(_holder_key(h["name"], h["url"]), []).append(h)
    out: dict[tuple[str, str], dict] = {}
    for record in records:
        found = {h["name"]: standing.get(_holder_key(h["name"], h["url"])) or [] for h in record.get("holders") or []}
        issuers = {x["issuer"] for hits in found.values() for x in hits}
        for issuer in issuers:
            owners = {}
            for name, hits in found.items():
                here = [x for x in hits if x["issuer"] == issuer]
                if len(here) == 1:
                    owners[name] = here[0]["id"]
            for owner, mark in counted_in(record, owners).items():
                out[(owner, issuer)] = mark
    return out


def mark_in_graph(dry_run: bool = False) -> dict:
    """Put the stored answers in force on the graph's edges and take off every
    mark of this reader that no case supports any more. No model, no EDGAR:
    the cases are in the bucket. A mark the table reader put on an edge
    (`counted_in_read_from` other than "statement") is the table's and stays.
    With the bucket off or its index unreadable nothing is touched.
    Returns {"cases", "marked", "set", "cleared", "lines"}."""
    from app.db.arcadedb import run_sql
    from app.scraper.edge_schema import COUNTED_IN
    out = {"cases": 0, "marked": 0, "set": 0, "cleared": 0, "lines": []}
    known = index()
    if known is None:
        out["lines"].append("the bucket is off or its index could not be read: no mark was touched")
        return out
    records = []
    for key in sorted(known):
        record = _read(key)
        if record is None:
            out["lines"].append(f"{key} could not be read: no mark was touched")
            return out
        records.append(record)
    out["cases"] = len(records)
    wanted = marks_wanted(holders_in_graph(), records)
    fields = ", ".join(COUNTED_IN)
    # the marks of this reader no case supports now
    for e in run_sql(f"SELECT @rid AS rid, @out.id AS owner, @in.id AS issuer, {fields} FROM OWNS "
                     "WHERE counted_in_read_from = :kind AND until IS NULL", {"kind": READ_FROM}) or []:
        if (e.get("owner"), e.get("issuer")) in wanted:
            continue
        out["cleared"] += 1
        out["lines"].append(f"cleared: {e.get('owner')} in {e.get('counted_in')} at {e.get('issuer')}")
        if not dry_run:
            run_sql(f"UPDATE {e['rid']} SET " + ", ".join(f"{k} = :{k}" for k in COUNTED_IN), dict.fromkeys(COUNTED_IN))
    for (owner, issuer), mark in sorted(wanted.items()):
        for e in run_sql(f"SELECT @rid AS rid, {fields} FROM {edges_sql('OWNS', 'in')} WHERE @out.id = :owner AND until IS NULL",
                         {"id": issuer, "owner": owner}) or []:
            if e.get("counted_in") and e.get("counted_in_read_from") != READ_FROM:
                continue                  # the issuer's own table already says where these shares are counted
            out["marked"] += 1
            if all(e.get(k) == mark[k] for k in COUNTED_IN):
                continue
            out["set"] += 1
            out["lines"].append(f"marked: {owner} is counted in {mark['counted_in']} at {issuer} "
                                f"({mark['counted_in_extent']}, {mark['counted_in_basis']})")
            if not dry_run:
                run_sql(f"UPDATE {e['rid']} SET " + ", ".join(f"{k} = :{k}" for k in COUNTED_IN), mark)
    return out
