"""A language model reads who leaves in an 8-K's Item 5.02, beside our own reader.

`who_leaves` reads these announcements by rules, and the rules never end: "the
effective date of his retirement will be December 31, 2022", "step away as",
"Dipchand “Deep” Nishar". Of 713 items about a dozen real departures were still
unread when it was finished (findings item 471). So a text may be read twice, and
where the two readings differ about a person the model's counts
(`second_reading`). The locks are those of the ownership tables' second reader
(`second_reader`):

1. **The model copies, code decides.** Its answer is a name, posts, a day and the
   passage, each word for word from the text (`_refused`). Which seats the posts
   are and which date the day is, code says, by the rules it has for its own
   reading. Where an entry fails a check, our own reading of that person stays.
2. **A minimum model** (`MIN_MODEL`).
3. **Nothing is asked twice, and nothing by a scrape or a rebuild.** The text as
   sent and the answer as given lie in the shared bucket by filing (`SHELF`);
   `manage.py departure-reader` alone asks (`departure_reader_ask`).
4. **One budget** with the other readers (`footnote_model`).

What it may do: end a seat of somebody the graph lists, on the day the text gives,
or say that a person stays whom our reader sends away. The claim then says who read
it (`until_read_by_model`). What it may not: add a person or a seat. Whom it does
not mention our own reading decides, so an empty answer changes nothing. And a seat
whose holder reported as an insider about a later day stays open, whoever read the
prose (`sec_insiders.fetch_departures`).
"""
from __future__ import annotations

import logging
import re
from datetime import date

from pydantic import BaseModel

from app.scraper.model_answers import Shelf
from app.scraper.officer_title import EVERY_OFFICE, OTHER_OFFICE
from app.scraper.person_proof import _plain, _words
from app.scraper.who_leaves import _MONTHS, _firm_words, _People, _seats

log = logging.getLogger(__name__)

#: the record's shape; bump when `as_text` changes what is sent
RECORD_VERSION = 1
#: bump with every change of `PROMPT` — an answer names the prompt it answered
PROMPT_VERSION = 1
#: the least capable model whose answer is used
MIN_MODEL = "claude-opus-5-6"

PROMPT = """\
You read Item 5.02 of a Form 8-K, in which a US-listed company reports that directors and officers come and go. \
You say who gives up which post there, and on which day. A program checks every word of your answer against the text and then \
ends those posts in a database of who runs which company. So your answer holds words copied from the text, never words of your own.

You get the company's name, the day the report is about, and the text of the item.

"leaving": everybody who gives up a post at this company, or leaves it. One entry for each person and each day on which they give something up:
- name: the person's name, copied in the fullest form the text has, without "Mr." or "Dr.".
- everything: true when the text says that the person leaves the company itself: they retire or resign from the company, their employment ends, or they died. \
false when it names posts they give up and says no more. "Resigned from the Board" and "will retire as Chief Financial Officer" are false.
- posts: what they give up on that day, each copied as the text writes it: "President and Chief Executive Officer", "member of the Board". \
A seat on the board is a post. A seat on a committee is not: leave it out. When everything is true, the posts the text names, if any.
- keeps: posts at this company that they go on to hold after that day, or take up instead, copied: "Executive Chairman", "a member of the Board". \
Leave out advisers, consultants, employees without a post, and honorary titles.
- day: the day on which they stop, copied: "January 1, 2027". null when the text gives none.
- open: true when they have not stopped yet and the text gives no day for it, else false.
- quote: the passage that says it, copied from the sentence that names the person to the one that says they go. Nothing left out, no "...".

"others": the names of all other people in the text who hold, keep or take up a post at this company, copied the same way. \
Somebody with an entry in "leaving" does not belong here.

THE DAY
1. It is the day the change takes effect, not the day it was announced, decided or agreed. \
A resignation that was handed in, with no other day given, takes effect the day it was handed in.
2. When the text gives a day a name (June 30, 2027 (the "Separation Date")) and uses the name afterwards, copy the day.
3. When somebody serves until a successor begins, or until a shareholders' meeting, it is the day the text gives for that beginning or that meeting. \
When it gives none, open is true.
4. When the text sets a latest day ("no later than June 30, 2027", "on the earlier of June 30, 2027 and ..."), copy that one.
5. When they have stopped and the text gives no day, day is null and open is false. The day the report is about then counts.
6. A month or a year alone is no day.
7. Often somebody gives up a post and stays for a while as an adviser or an employee. That is one entry for the post with its day, \
and a second one, with everything true, for the day they leave, if the text gives that day.

NOT TO BE REPORTED
- What would happen under a contract or a plan, or only if something else happens: "if his employment is terminated", "will resign in the event that ...".
- How long a term lasts: "until his successor is elected and qualified, or until his earlier death, resignation or removal".
- What somebody gave up at another company, or here long before this report, as a biography tells it.

Go by the text alone, also where you know better. When nobody leaves, "leaving" is an empty list."""


class Leaving(BaseModel):
    name: str
    everything: bool
    posts: list[str]
    keeps: list[str]
    day: str | None
    open: bool
    quote: str


class DepartureAnswer(BaseModel):
    leaving: list[Leaving]
    others: list[str]


SHELF = Shelf("departures/", version=RECORD_VERSION, prompt=PROMPT_VERSION, min_model=MIN_MODEL, answered="leaving")


# ── What is sent ──────────────────────────────────────────────────────────────

def _written(day: str) -> str:
    """"2024-05-06" as the texts write it: "May 6, 2024"."""
    y, m, d = map(int, day.split("-"))
    return f"{next(name for name, i in _MONTHS.items() if i == m).capitalize()} {d}, {y}"


def as_text(record: dict) -> str:
    """What the model gets of a filing: the company, the day, the item's text."""
    return (f"COMPANY: {record['company']}\nTHE DAY THE REPORT IS ABOUT: {_written(record['reported'])}\n\n"
            f"ITEM 5.02\n{record['text']}")


def names_one_of(text: str, names: list[str], issuer: str | None) -> bool:
    """Whether an item names one of our people: about the others nobody is asked."""
    return any(name for _, _, name in _People(text, names, issuer).named_in(text))


#: somebody's health, not a contract's "health insurance" or "death or disability"
_OF_HEALTH = re.compile(
    r"\b(?:(?:health|medical)(?:[- ]related)?\s+(?:reasons?|grounds|issues?|conditions?|concerns?|problems?|matters?|challenges?|leaves?|"
    r"treatments?|procedures?|emergenc(?:y|ies)|diagnos[ie]s)"
    r"|(?:his|her|their|own|ill|poor|failing|declining|personal)\s+health(?!,?\s+(?:insurance|care|plans?|coverage|benefits?|and|dental|savings)\b)"
    r"|ill(?:ness(?:es)?)?|ailments?|hospitali[sz]ed|surger(?:y|ies)|heart\s+attack|disability\s+leave|diagnosed\s+with"
    r"|suffer(?:s|ed|ing)?\s+(?:from|a))\b", re.I)


def tells_of_health(text: str) -> bool:
    """Whether an item says how somebody's health is ("his resignation from the
    Board, effective immediately, due to health reasons": 1 of 713). The law
    protects that more than a name and a post, and nothing here needs it. So such
    a text is not sent, and our own reading of it counts."""
    return bool(_OF_HEALTH.search(text))


# ── What is checked ───────────────────────────────────────────────────────────

def _squeezed(text: str | None) -> str:
    """For the comparison of a copy with its text: one kind of quotation mark, no
    capitals, and no spaces, which some filings have inside their words ("On
    Ju ly 31 , 2023, the Board") and a copy rarely repeats."""
    return re.sub(r"\s+", "", re.sub("[“”„«»]", '"', _plain(text or ""))).casefold()


_A_DAY = re.compile(rf"({'|'.join(_MONTHS)})(\d{{1,2}})(?:,(\d{{4}}))?(?!\d)")
#: a day may lie so far before the report and after it; 713 items: 143 and 388 days
_BEFORE, _AFTER = 400, 1_100
#: a day without its year is the one next to the report, when that is so near
_NEAR = 45


def _day_of(copied: str, reported: str) -> str | None:
    """The date the copied words name, or None: no day, two, or one too far off."""
    said, about = set(_A_DAY.findall(_squeezed(copied))), date.fromisoformat(reported)
    if len(said) != 1:
        return None
    [(month, day, year)] = said
    near = []
    for y in [int(year)] if year else [about.year - 1, about.year, about.year + 1]:
        try:
            near.append(date(y, _MONTHS[month], int(day)))
        except ValueError:                       # February 30
            continue
    found = min(near, key=lambda d: abs((d - about).days), default=None)
    if not found or not (-_BEFORE if year else -_NEAR) <= (found - about).days <= (_AFTER if year else _NEAR):
        return None
    return found.isoformat()


#: the seats on the board, as `who_leaves._seats` names them
_ON_THE_BOARD = {"Director", "Chairman", "Vice Chairman"}
#: a task among the directors, no seat of its own: who hands it on is still one
_LEAD_DIRECTOR = re.compile(r"\b(?:lead|presiding)\b.*\bdirector\b", re.I)
#: "Co-Chief Executive Officers", said of two
_OF_SEVERAL = re.compile(r"\b(officer|president|director|counsel|chair|treasurer|controller)s\b", re.I)


def _seats_of(posts: list[str], issuer: set[str]) -> list[tuple[str, str]]:
    """The seats some copied posts are, each with the words that say so. A rank
    ("Executive Vice President") is an office without a name, a committee's
    chair is no seat."""
    out = []
    for post in posts:
        words = _OF_SEVERAL.sub(r"\1", post.strip())
        # with a capital, as a title stands in a sentence: "non-executive Chairman of the Board"
        seats = None if _LEAD_DIRECTOR.search(words) else _seats(f" as {words[:1].upper()}{words[1:]}", issuer)
        out += [(seat, post) for seat in (() if seats is None else seats or (OTHER_OFFICE,))]
    return out


def _refused(entry: dict, words: str, reported: str, issuer: set[str]) -> str | None:
    """Why an entry of the answer does not count, or None. ``words``: the text, squeezed."""
    copied = [entry["name"], entry["quote"], *entry["posts"], *entry["keeps"], *([entry["day"]] if entry["day"] else [])]
    if any(not _squeezed(c) or _squeezed(c) not in words for c in copied):
        return "words that are not in the text"
    if _squeezed((_words(entry["name"]) or ("", entry["name"]))[1]) not in _squeezed(entry["quote"]):
        return "a passage that does not name the person"
    if not entry["everything"] and not entry["posts"]:
        return "nothing given up"
    if entry["day"] and entry["open"]:
        return "a day, and none"
    if entry["day"] and not _day_of(entry["day"], reported):
        return "no day, or one too far from the report"
    if entry["everything"] and {seat for seat, _ in _seats_of(entry["keeps"], issuer)} - _ON_THE_BOARD:
        return "gone from the company, and still in an office there"
    return None


def _ends(entry: dict, issuer: set[str]) -> list[str | None]:
    """The seats an entry ends, as `who_leaves.leavers` names them: an office,
    `OTHER_OFFICE`, `EVERY_OFFICE`, None for every seat, or a job in its own
    words, where the person goes on in another that has no name in the graph
    either (no longer "Controller", still "Vice President, Finance"): which seat
    that is, `officer_title.gives_up` says."""
    keeps = {seat for seat, _ in _seats_of(entry["keeps"], issuer)}
    if entry["everything"]:
        return [EVERY_OFFICE if keeps else None]
    given = _seats_of(entry["posts"], issuer)
    if keeps & _ON_THE_BOARD or any(map(_LEAD_DIRECTOR.search, entry["keeps"])):
        # "Executive Chairman of the Board of Directors" says whose chair it is, not that the person leaves the board
        chairs = {post for seat, post in given if seat in ("Chairman", "Vice Chairman")}
        given = [(seat, post) for seat, post in given if seat != "Director" or post not in chairs]
    return list(dict.fromkeys(post if seat in keeps else seat for seat, post in given if seat == OTHER_OFFICE or seat not in keeps))


def checked(record: dict, issuer: str | None) -> tuple[list[dict], list[dict]]:
    """The entries of a record's answer that stand up to its text, each with the
    seats it ends under "roles" and the date under "until" (none, if the text
    leaves the day open), and those that do not, with the reason under "rejected"."""
    words, firm, reported = _squeezed(record["text"]), _firm_words(issuer), record["reported"]
    good, refused = [], []
    for entry in record["answer"]["leaving"]:
        why = _refused(entry, words, reported, firm)
        if why:
            refused.append({**entry, "rejected": why})
        else:
            until = None if entry["open"] else _day_of(entry["day"], reported) if entry["day"] else reported
            good.append({**entry, "until": until, "roles": _ends(entry, firm) if until else []})
    return good, refused


# ── Two readings made one ─────────────────────────────────────────────────────

_NICKNAME = re.compile(r"\s*[\"“'‘(]([^\"”'’)]+)[\"”'’)]\s*")


def _whose(name: str, people: _People) -> list[str]:
    """Our name for a person the answer names: as copied, else without the
    nickname in its middle, else by the nickname (“Deep” Nishar)."""
    nick = _NICKNAME.search(name)
    for spelled in [name] + ([_NICKNAME.sub(" ", name), f"{nick.group(1)} {name[nick.end():]}"] if nick else []):
        if found := [ours for _, _, ours in people.named_in(spelled) if ours]:
            return list(dict.fromkeys(found))
    return []


def second_reading(ours: list[dict], record: dict | None, names: list[str], issuer: str | None = None) -> list[dict]:
    """``ours``, what `who_leaves.leavers` found about ``names`` in a filing,
    after the model's answer to it (`Shelf.in_force`), person by person:

    - an entry that fails a check, or a person the answer does not mention: ours;
    - else the model's, which can be nothing at all, for somebody it names among
      those who stay, or whose day the text leaves open. A seat both end on the
      same day is ours; any other bears the model's name under "read_by_model"."""
    if not record:
        return ours
    try:
        good, refused = checked(record, issuer)
        people, model = _People(record["text"], names, issuer), record["answer"]["model"]
        unsure = {name for entry in refused for name in _whose(entry["name"], people)}
        read: dict[str, dict] = {name: {} for other in record["answer"]["others"] for name in _whose(other, people)}
        for entry in sorted(good, key=lambda e: e["until"] or ""):
            for name in _whose(entry["name"], people):
                seats = read.setdefault(name, {})
                for role in entry["roles"]:
                    seats.setdefault(role, {"name": name, "until": entry["until"], "role": role, "keeps": tuple(entry["keeps"]),
                                            "sentence": entry["quote"][:300], "read_by_model": model})
        alike = {(d["name"], d["role"], d["until"]): d for d in ours}
        out = [d for d in ours if d["name"] in unsure or d["name"] not in read]
        out += [alike.get((name, role, d["until"]), d) for name, seats in read.items() if name not in unsure for role, d in seats.items()]
    except Exception as exc:  # noqa: BLE001 - an answer nobody can use must not cost the scrape its own reading
        log.warning("departure reader: %s, our own reading counts: %s", record.get("url"), exc)
        return ours
    return sorted(out, key=lambda d: (d["until"], d["name"], d["role"] or ""))
