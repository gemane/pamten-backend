"""What a Schedule 13D/G's own words say its share count is made of (findings
item 253) — read by a model, checked here, used by the 13D/G reader.

A holder's count may hold shares that do not exist yet: warrants, options,
convertible notes, behind a cap ("blocker") or not. The reader knows such a
statement only by its words (`sec_13dg_text.counts_unissued_shares`, a broad
guard on purpose, findings items 248 and 256) and then leaves it as filed:
its count must not be divided by a class total that does not include those
shares. The guard cannot say more — not that the words were boilerplate ("if
any"), not how many of the shares are held and how many are still to be
issued. The explanation says both, in prose.

- `keep` — the explanation of every statement the guard holds back goes to the
  bucket (`footnotes/explanations/<accession>.json`), asked about or not.
- `read_explanations` (`manage.py statement-explanations`, manual, spends
  tokens) asks the model about each — through `footnote_model.ask`, so under
  the one token budget — and stores the answer in the record.
- `check` — nothing the model says is used unchecked: every number it names
  must stand in a sentence it quotes verbatim from the explanation or follow
  from those that do, held + unissued must BE the cover's count, and a total
  it names must give the filed percent. Without such a total "no unissued
  share" is no answer (findings item 260), and nothing follows (259, 491).
- `verdict_for` — what the reader may do (`sec_13dg._read_structured`):
  ``plain`` (the count holds no unissued share: restated like any other),
  ``split`` (held + unissued, no cap: recalculated on its own basis, the
  count over the class total plus its own unissued shares), ``capped`` (the
  percent is a cap: as filed). No answer, an unclear one, another class to
  convert (item 176's field) or a failed check: as filed, as before.

No model is asked in a scrape or a rebuild; the answers are in the bucket and
survive both.
"""
from __future__ import annotations

import json
import logging
import re
from itertools import combinations
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel

from app import objectstore
from app.config import settings

log = logging.getLogger(__name__)

PREFIX = "footnotes/explanations/"
RECORD_VERSION = 1
#: a changed prompt asks again: an answer is of the prompt it was given
PROMPT_VERSION = 1
#: the longest answer: six fields and four quoted sentences — and what the model
#: writes before them. Of the first 62 answers the median took 800 tokens, the
#: longest 1,691, and one was cut off at the 2,000 this stood at (item 258)
MAX_TOKENS = 4_000
#: the longest explanation sent (the longest seen: 10,500 characters)
TEXT_MAX = 16_000
#: a percent recomputed from the quoted numbers may differ from the filed one by rounding
PCT_TOLERANCE = 0.1

PLAIN, SPLIT, CAPPED = "plain", "split", "capped"

PROMPT = """\
You read the explanatory text of one Schedule 13D or 13G filed with the SEC. On its cover the \
reporting person states a number of shares beneficially owned and a percent of the class. Under \
SEC Rule 13d-3 that number may include shares that do not exist yet: shares the person can acquire \
within 60 days by exercising warrants or options or converting notes or preferred stock. Decide \
what the reported number is made of, from the text only.

You are given the reporting person, the class, the reported number, the reported percent and the text.

Answer with:
- counts_unissued: "yes" when the reported number includes shares of THIS class that are not yet \
issued (issuable on exercise of warrants, pre-funded warrants or options, or on conversion of \
notes or preferred stock). "no" when the text shows it does not: the text only says such \
securities are excluded, or speaks of them hypothetically ("if any"), or the shares were already \
issued on an exercise, or the right is to acquire EXISTING shares from somebody else. "unclear" \
when the text does not let you decide.
- held: the number of issued, outstanding shares of this class within the reported number; \
unissued: the number of not-yet-issued shares within it. Give both only when the text states them \
(or states one and the other follows by subtracting from the reported number) and they add up \
exactly to the reported number. Otherwise null. Never estimate.
- capped: true when the reported percent or number is limited by a beneficial ownership \
limitation ("blocker", e.g. 4.99 %, 9.99 %, 19.99 %), so that it is what the cap allows and not \
everything the person could acquire.
- other_class: true when the reported number includes shares issuable on conversion or exchange \
of ANOTHER class of the issuer's stock or of partnership units (Class B into Class A, OpCo units).
- stated_total: the number of shares of this class the text says are outstanding and the percent \
is based on, without the person's own unissued shares; null when it states none.
- quote_held, quote_unissued, quote_total: for each number you give, one sentence or clause of \
the text that states it, copied character for character. quote_reason: for "no", the passage \
that shows the count holds no unissued share; when capped, the passage that states the cap.

Copy quotes exactly; do not correct or shorten inside a quote. If unsure, answer "unclear" with nulls.
"""


class Answer(BaseModel):
    counts_unissued: Literal["yes", "no", "unclear"]
    held: int | None
    unissued: int | None
    capped: bool
    other_class: bool
    stated_total: int | None
    quote_held: str | None
    quote_unissued: str | None
    quote_total: str | None
    quote_reason: str | None


# ── the record ────────────────────────────────────────────────────────────────

_ACCESSION = re.compile(r"^(\d{10})-?(\d{2})-?(\d{6})$")
_SENTENCE = re.compile(r"(?<=[.;:])\s+")


def key_for(accession: str | None) -> str | None:
    m = _ACCESSION.match((accession or "").strip())
    return f"{PREFIX}{m.group(1)}-{m.group(2)}-{m.group(3)}.json" if m else None


def _squash(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def explanation_of(text: str | None) -> str:
    """The explanation as it is sent: every sentence once (a joint statement
    repeats its footnote for each reporting person), in the order written."""
    seen, out = set(), []
    for sentence in _SENTENCE.split(_squash(text)):
        if sentence and sentence not in seen:
            seen.add(sentence)
            out.append(sentence)
    return " ".join(out)[:TEXT_MAX]


def case_of(xml: dict, person: dict, accession: str | None) -> dict | None:
    """The case a statement is, when its words speak of shares still to be
    issued: {accession, issuer, issuer_cik, holder, share_class, aggregate,
    percent, text}; None for a statement the guard lets through, or one
    without a count and a percent to hold an answer against."""
    from app.scraper import sec_13dg_text
    explained = xml.get("explained_text") or xml.get("comment_text")
    aggregate, percent = person.get("aggregate"), person.get("percent")
    if not key_for(accession) or not aggregate or not percent:
        return None
    if not (sec_13dg_text.counts_unissued_shares(explained)
            or sec_13dg_text.assumes_own_conversion(explained, aggregate, percent)):
        return None
    return {"accession": accession, "issuer": xml.get("issuer_name"), "issuer_cik": xml.get("issuer_cik"),
            "holder": person.get("name"), "share_class": xml.get("class_title"),
            "aggregate": int(aggregate), "percent": float(percent), "text": explanation_of(explained)}


def load(accession: str | None) -> dict | None:
    key = key_for(accession)
    data = objectstore.get(key) if key else None
    if not data:
        return None
    try:
        record = json.loads(data)
    except ValueError:
        log.warning("statement explanations: %s is not JSON", key)
        return None
    return record if isinstance(record, dict) else None


def save(record: dict) -> bool:
    key = key_for(record.get("accession"))
    return bool(key) and objectstore.put(key, json.dumps(record, ensure_ascii=False).encode(), "application/json")


_kept: dict[str, dict | None] = {}


def keep(case: dict | None) -> dict | None:
    """Keep a case in the bucket — every statement the guard holds back,
    whether or not a model will ever be asked — and return its record with
    the answers given so far. Read once per statement and process. Best
    effort: None when the store is off or did not answer."""
    if not case or not objectstore.enabled():
        return None
    key = key_for(case["accession"])
    if key in _kept:
        return _kept[key]
    record = load(case["accession"])
    same = record and record.get("v") == RECORD_VERSION and all(record.get(k) == case[k] for k in ("aggregate", "percent", "text"))
    if not same:
        record = {"v": RECORD_VERSION, **case, "kept_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  # what a model said about it, newest last; `check` holds each against the case as it is now
                  "answers": (record or {}).get("answers") or []}
        if not save(record):
            record = None
    _kept[key] = record
    return record


def case_text(record: dict) -> str:
    return (f"Issuer: {record.get('issuer')}\nReporting person: {record.get('holder')}\n"
            f"Class: {record.get('share_class')}\nReported number of shares: {record['aggregate']:,}\n"
            f"Reported percent of class: {record['percent']}\n\nText:\n{record['text']}")


# ── the check ─────────────────────────────────────────────────────────────────

def _says(quote: str | None, text: str, *numbers: int) -> bool:
    """Is the quote verbatim in the text, and does it state each number
    (written with or without thousands separators)? A count may stand there
    with a part of a share ("1,555,555.57 shares", "338,614.00 shares"), which
    the cover's count, read as whole shares, leaves out."""
    quote = _squash(quote)
    if len(quote) < 12 or quote not in text:
        return False
    digits = re.sub(r"(?<=\d),(?=\d{3})", "", quote)
    part = {n: r"(?:\.\d+)?" if n >= 1000 else "" for n in numbers}      # "9.99" is no count of nine
    return all(re.search(rf"(?<![\d.]){n}{part[n]}(?![\d.]*\d)", digits) for n in numbers)


def _numbers(quote: str) -> list[int]:
    """The whole numbers a passage states, its dates and days among them."""
    found = re.findall(r"(?<![\d.])\d+(?![\d.]*\d)", re.sub(r"(?<=\d),(?=\d{3})", "", quote))
    return [n for n in map(int, found) if n]


#: the most numbers of one quote that are tried as the parts of a sum
_PARTS_MAX = 12


def _adds_up(quote: str | None, text: str, number: int) -> bool:
    """Is the quote verbatim in the text, and do two or more of the numbers it
    states add up to the number? CSS on Wolfspeed lists two convertible notes
    (1,655,693 and 1,380,810 shares) and never prints their sum. Numbers add up
    by chance — a year and "60 days" make 2,091 — so this alone admits nothing:
    `check` asks for the stated total's proof beside it (findings item 259)."""
    quote = _squash(quote)
    if len(quote) < 12 or quote not in text:
        return False
    parts = _numbers(quote)[:_PARTS_MAX]
    return any(sum(some) == number for r in range(2, len(parts) + 1) for some in combinations(parts, r))


def _speaks_of(unissued: int, held: int, capped: bool, quote: str | None, text: str) -> bool:
    """Is the quote a passage of the text on shares still to be issued, with no
    number in it that would be more of them than the answer says? It may name a
    part of them (Liberty 77 on Satellogic has two warrants in two sentences),
    or what they are the rest beside — and behind a cap all of them, of which
    the count has only what the cap lets in (Logos on Yarrow: warrants for
    1,267,556 shares, 647,511 of them in the count; findings item 491)."""
    from app.scraper.sec_13dg_text import counts_unissued_shares
    return (_says(quote, text) and counts_unissued_shares(quote)
            and (capped or all(n <= unissued or n in (held, held + unissued) for n in _numbers(quote))))


def _gives(count: int, total: int, percent: float) -> bool:
    return total > 0 and abs(count / total * 100 - percent) <= max(PCT_TOLERANCE, 0.01 * percent)


def _gives_exactly(count: int, total: int, percent: float) -> bool:
    """… to the last digit it is filed with."""
    places = len(repr(float(percent)).partition(".")[2])
    return total > 0 and abs(count / total * 100 - percent) <= 0.5 * 10 ** -places + 1e-9


def check(answer: dict, record: dict) -> dict | None:
    """What a model's answer lets the reader do, or None (as filed):
    {"kind": PLAIN, "stated_total"} | {"kind": SPLIT | CAPPED, "held", "unissued"},
    the split with "stated_total" where the text states one that gives the
    filed percent."""
    text, count, percent = _squash(record.get("text")), record["aggregate"], record["percent"]
    if answer.get("other_class") or answer.get("counts_unissued") not in ("yes", "no"):
        return None
    held, unissued, total = answer.get("held"), answer.get("unissued"), answer.get("stated_total")
    of_held, of_unissued, of_total = (answer.get(f"quote_{it}") for it in ("held", "unissued", "total"))
    # A total may stand there in its parts: "the 53,239,988 shares … outstanding as of March 24, 2026 … the 49,418,069
    # shares … issued at the Closing" (TPG on Achieve). Nothing below takes one that does not give the filed percent,
    # so numbers that add up by chance lead nowhere (findings item 491)
    stated = bool(total) and (_says(of_total, text, total) or _adds_up(of_total, text, total))
    if answer["counts_unissued"] == "no":
        if held not in (None, count) or unissued:
            return None
        # Beside a cap the count may be no more than the cap's share of the total, which then gives the percent for
        # nothing. Where the text states it as shares held, the cap is only why the rest is not in it: "(a) 10,555,507
        # shares of Common Stock directly held by Fund II … exclude shares … issuable" (Fairmount on Mentari, item 491)
        if answer.get("capped") and not (_says(of_held, text, count) or _adds_up(of_held, text, count)):
            return None
        if not _says(answer.get("quote_reason"), text):
            return None
        # The stated total is the proof: of a count with unissued shares in it the filed percent is not
        # the count over the class. Without one the "no" is the model's word alone, and the words it read
        # may say nothing either way: every statement of Millennium's has the percent "give effect to
        # shares deemed to be outstanding …, if any, presuming that all those warrants … are exercisable",
        # whether or not there are warrants in the count (findings item 260)
        if not (stated and _gives(count, total, percent)):
            return None
        # … and the total has to be of what exists: with the warrants in it too it gives the percent of any count ("a total
        # of 109,535,637 shares … which is the sum of … (iii) the 6,877,580 shares … issuable", TPG on Achieve; item 491)
        return None if re.search(r"\bissuable\b", of_total, re.IGNORECASE) else {"kind": PLAIN, "stated_total": total}
    if held is None or not unissued or held < 0 or unissued < 0 or held + unissued != count:
        return None
    # The statement's own total PROVES the split where the count is the filed
    # percent of the class plus these unissued shares, and is not of the class
    # alone — a split of other numbers would miss it. Then a number the text
    # never prints may stand: the held shares as what is left of the count
    # ("Includes 2,467,828 shares issuable upon exercise of warrants", Avoro
    # on Arrowhead), the unissued shares as the sum of the parts quoted. Of the
    # 298 answers of 2026-12-14, the check refused 30 such splits for a quote
    # alone (findings item 259). Or the unissued shares as what is left beside the
    # held ("(i) 3,136,465 Shares, and (ii) Shares issuable upon the exercise of
    # warrants", CVI on SEALSQ) and as all of it ("consists entirely of Common
    # Shares underlying warrants", MMCAP on POET), by a passage that speaks of them.
    # A cap's percent proves no less: the count is then the cap's share of both (RTW
    # on Stoke), and of other numbers it is not (Slate Path on Wolfspeed; item 491)
    # A small split shows in the last digit: Adage's 229,749 warrants on Pasithea are all there is between 9.99 and 10.09
    proved = stated and any(gives(count, total + unissued, percent) and not gives(count, total, percent)
                            for gives in (_gives, _gives_exactly))
    says_held = bool(held) and (_says(of_held, text, held) or _says(of_unissued, text, held))
    if not (_says(of_unissued, text, unissued) or proved and (
            _adds_up(of_unissued, text, unissued)
            or (says_held or not held) and _speaks_of(unissued, held, bool(answer.get("capped")), of_unissued, text))):
        return None
    if held and not (proved or says_held):
        return None
    out = {"held": held, "unissued": unissued}
    if answer.get("capped"):
        return {"kind": CAPPED, **out} if _says(answer.get("quote_reason"), text) else None
    if total:
        # Rule 13d-3(d)(1): the percent is of the class plus the holder's own unissued shares
        if not (stated and _gives(count, total + unissued, percent)):
            return None
        out["stated_total"] = total
    return {"kind": SPLIT, **out}


def _usable(answer: dict) -> bool:
    from app.scraper.proxy_footnotes import meets_minimum
    # an entry without an answer says the model was asked and gave none (`ask`)
    return (answer.get("answer") is not None and answer.get("prompt_version") == PROMPT_VERSION
            and meets_minimum(answer.get("model")))


def answer_for(record: dict | None) -> dict | None:
    """The newest answer to the current prompt by a model that meets the minimum."""
    for answer in reversed((record or {}).get("answers") or []):
        if _usable(answer):
            return answer
    return None


def verdict_for(record: dict | None, aggregate, percent) -> dict | None:
    """The checked verdict for a statement as the reader reads it now — None
    when nobody was asked, or the record is of other numbers."""
    answer = answer_for(record)
    if not answer or record.get("aggregate") != aggregate or record.get("percent") != percent:
        return None
    return check(answer["answer"], record)


# ── asking (manage.py statement-explanations) ─────────────────────────────────

#: what a run calls a case the model was asked about and gave no usable answer to
NO_ANSWER = "no answer"


def _asked(record: dict, model: str) -> bool:
    from app.scraper.proxy_footnotes import model_rank
    return any(a.get("prompt_version") == PROMPT_VERSION and model_rank(a.get("model")) == model_rank(model)
               for a in record.get("answers") or [])


def ask(record: dict, model: str | None = None, by: str = "operator", again: bool = False) -> dict:
    """Ask the model about one case and keep its answer in the record.
    Returns {"asked", "kind", "input_tokens", "output_tokens"}. Raises
    `footnote_model.Unavailable` when the model cannot be asked."""
    from app.scraper import footnote_model
    from app.scraper.proxy_footnotes import meets_minimum
    model = model or settings.FOOTNOTE_MODEL
    if not meets_minimum(model):
        raise footnote_model.Unavailable(f"{model} is below the minimum model {settings.FOOTNOTE_MIN_MODEL}")
    out = {"asked": 0, "kind": None, "input_tokens": 0, "output_tokens": 0}
    if not again and _asked(record, model):
        return out
    entry = {"prompt_version": PROMPT_VERSION, "by": by,
             "asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        reply = footnote_model.ask(case_text(record), model, prompt=PROMPT, schema=Answer, max_tokens=MAX_TOKENS)
    except footnote_model.NoAnswer as exc:
        # asked and paid for, nothing usable: kept with the case, so that the
        # next run does not pay for the same again (`--again` does), and the
        # run goes on — the statement stays as filed (findings item 258)
        reply, answer, verdict = {"model": exc.model, "input_tokens": exc.input_tokens,
                                  "output_tokens": exc.output_tokens}, None, None
        entry["no_answer"] = str(exc)
        out["kind"] = NO_ANSWER
    else:
        answer = {k: reply[k] for k in Answer.model_fields}
        verdict = check(answer, record)
        out["kind"] = (verdict or {}).get("kind")
    record.setdefault("answers", []).append({
        "model": reply["model"], **entry,
        "input_tokens": reply["input_tokens"], "output_tokens": reply["output_tokens"],
        "answer": answer,
        # as checked when asked — for whoever reads the record; the reader checks again
        "verdict": verdict,
    })
    if not save(record):
        raise footnote_model.Unavailable(f"the answer for {record['accession']} could not be kept")
    _kept[key_for(record["accession"])] = record
    out.update(asked=1, input_tokens=reply["input_tokens"], output_tokens=reply["output_tokens"])
    return out


_URL = re.compile(r"/data/(\d+)/(\d{10})(\d{2})(\d{6})/")


def statements_in_graph(company: str | None = None) -> list[dict]:
    """The open 13D/G holdings read from a structured schedule:
    [{issuer, issuer_cik, accession}], one per statement."""
    from app.db.arcadedb import run_command
    rows = run_command(
        "MATCH (h)-[r:OWNS]->(c:Entity) WHERE r.source_id = 'sec-edgar' AND r.read_from = 'field' "
        "AND r.until IS NULL AND (r.filing_type STARTS WITH '13D' OR r.filing_type STARTS WITH '13G') "
        "RETURN c.name AS issuer, r.source_url AS url", {})
    seen, out = set(), []
    for row in rows:
        m = _URL.search(row.get("url") or "")
        if not m or (company and company.lower() not in (row.get("issuer") or "").lower()):
            continue
        accession = f"{m.group(2)}-{m.group(3)}-{m.group(4)}"
        if accession not in seen:
            seen.add(accession)
            out.append({"issuer": row.get("issuer"), "issuer_cik": m.group(1), "accession": accession})
    return sorted(out, key=lambda s: (s["issuer"] or "", s["accession"]))


def _case_from_edgar(statement: dict) -> dict | None:
    """Read one statement as the 13D/G reader does and return its case."""
    from app.scraper import sec_13d_group, sec_13dg_xml, sec_filer
    xml = sec_13dg_xml._fetch_13dg_xml(statement["issuer_cik"], statement["accession"])
    person = sec_13dg_xml._select_person(xml, xml.get("filer_cik"), sec_filer.names_since) if xml else None
    return case_of(xml, sec_13d_group.line_of(xml, person), statement["accession"]) if person else None


def read_explanations(company: str | None = None, limit: int | None = None, dry_run: bool = False,
                      model: str | None = None, again: bool = False, case_from=_case_from_edgar) -> dict:
    """Find the graph's statements the guard holds back, keep each in the
    bucket, and ask the model about those it has not answered. ``dry_run``:
    say what would be asked, ask nobody, keep nothing. Stops at the first
    `Unavailable` (a missing key, a token limit) — not at a case the model
    gave no usable answer to: that one is kept as asked, and the next follows.
    Returns {"statements", "cases", "to_ask", "worst_case", "asked", "kinds",
    "input_tokens", "output_tokens", "stopped", "lines"}."""
    from app.scraper import footnote_model
    out = {"statements": 0, "cases": 0, "to_ask": 0, "worst_case": 0, "asked": 0, "kinds": {},
           "input_tokens": 0, "output_tokens": 0, "stopped": None, "lines": []}
    asked_model = model or settings.FOOTNOTE_MODEL
    for statement in statements_in_graph(company):
        if limit and out["cases"] >= limit:
            break
        out["statements"] += 1
        case = case_from(statement)
        if not case:
            continue
        out["cases"] += 1
        record = {"v": RECORD_VERSION, **case, "answers": (load(case["accession"]) or {}).get("answers") or []} if dry_run else keep(case)
        if record is None:
            out["stopped"] = f"the case of {case['accession']} could not be kept in the bucket"
            break
        have = verdict_for(record, case["aggregate"], case["percent"]) if answer_for(record) else None
        line = (f"{case['issuer']} — {case['holder']}: {case['aggregate']:,} = {case['percent']} % "
                f"({'answered: ' + (have or {}).get('kind', 'as filed') if answer_for(record) else 'asked: no answer' if _asked(record, asked_model) else 'no answer yet'})")
        if not again and _asked(record, asked_model):
            out["lines"].append(line)
            continue
        out["to_ask"] += 1
        out["worst_case"] += footnote_model.worst_case(case_text(record), prompt=PROMPT, max_tokens=MAX_TOKENS)
        if dry_run:
            out["lines"].append(line)
            continue
        try:
            res = ask(record, model=model, again=again)
        except footnote_model.Unavailable as exc:
            out["lines"].append(line)
            out["stopped"] = str(exc)
            break
        kind = res["kind"] or "as filed"
        out["asked"] += res["asked"]
        out["kinds"][kind] = out["kinds"].get(kind, 0) + 1
        out["input_tokens"] += res["input_tokens"]
        out["output_tokens"] += res["output_tokens"]
        out["lines"].append(f"{line} → {kind}")
    return out
