"""Which offices of the company an officer's title names (findings items 468, 471).

A title is free text, in the thirty characters of a Form 4's box as in the
sentence of an 8-K: "Chairman and CEO", "EVP, CFO and Treasurer", "President,
Automotive". It may name several offices of the company, or none: the
president of a division is not the president of the company. Until 2026-12-29
a title was one office, whichever word the code looked for first, and 29
companies on dev had no chief executive ("President & CEO" was the President).

So the title is read word by word. What is known is an office (`_OFFICES`) or
another job (`_JOBS`: a rank, the secretary, a chief of something else); every
other word may be a division, a subsidiary or an "Interim", and an office it
limits is not the company's:

- a word right before the office ("KFC Division CEO", "Interim CEO"), or before
  a dash ("OKS - COO");
- a word behind it that no "and" puts there ("CEO CCB", "President, Upstream",
  "COO-Designate"). "GC and Government Affairs" is a second task, no limit.

Offices in one row share the limit ("Chairman & CEO, ACE USA", "Interim
President and CEO"). A semicolon ends the row ("Co-President; CEO CIB"), and a
dash without spaces belongs to its one word ("COO and President-Domino's US").
Behind a job the words are the job's own ("SVP Finance & CFO").
"""
from __future__ import annotations

import re
from collections.abc import Iterable

#: an office that has no name of its own on the graph ("Head of Global Sales"), as `sec_insiders` calls a title it cannot read
OTHER_OFFICE = "Officer"
#: said of who leaves: whatever they were, but not their seat on the board
EVERY_OFFICE = "every office"

_OFFICER = r"(?:officer|offic|offi|off|offcr|offr|ofcr|ofr|ofc)\b\.?"
#: "Chief Legal/Admin Officer", "Chief Financial & Admn Officer": two tasks, one office
_SHARED = rf"(?:\s*(?:&|/|\band\b)\s*(?:[\w.']+\s+){{1,3}}?(?={_OFFICER}))?"
_CHAIR = r"(?:chair(?:man|woman|person)?|chrmn|chrm|chmn|chm)\b\.?(?:\s+of\s+(?:the\s+)?(?:board|bd)\b\.?(?:\s+of\s+dir(?:ectors)?\b\.?)?)?"
_WIDE = r"(?:(?:global|corporate|corp)\b\.?\s+)?(?:co\b-?\s*)?"


def _chief(of: str, short: str) -> str:
    return rf"{_WIDE}(?:chief\s+(?:{of})\b{_SHARED}(?:\s*{_OFFICER})?|{short}\b\.?)"


#: group in `_TOKEN` → the office as the graph calls it, and how filers write it
_OFFICES = {
    "vice":  ("Vice Chairman", rf"(?:vice|v\b\.?)[\s-]*{_CHAIR}"),
    "chair": ("Chairman", rf"(?:co\b-?\s*)?(?:(?:non-?\s*)?(?:executive|exec)\b\.?\s*|board\s+)?{_CHAIR}"),
    "ceo":   ("CEO", _chief("executive", r"c\.?e\.?o")),
    "cfo":   ("CFO", _chief("financial", r"c\.?f\.?o")),
    "coo":   ("COO", _chief("operating", r"c\.?o\.?o")),
    "cto":   ("CTO", _chief("technology|technical", r"c\.?t\.?o")),
    "gc":    ("General Counsel", rf"{_WIDE}(?:gen(?:eral|'l|\b\.?)\s*counsel\b|chief\s+legal\b{_SHARED}(?:\s*(?:{_OFFICER}|counsel\b))?|g\.?c\b\.?)"),
    "pres":  ("President", rf"{_WIDE}(?:president|pres)\b\.?"),
}

#: a rank: "EVP", "Sr. Executive Vice President", "E.V.P."
_RANK = r"(?:(?:senior|sr|executive|exec|first|corporate|corp|assistant|asst|global)\b\.?\s*)*(?:vice\b[\s-]*pres(?:ident)?|(?:s?e|s)?\.?v\.?p)\b\.?"
#: jobs that are none of these offices and limit none either; "CLO" is the chief
#: legal officer of one company and the chief lending officer of another
_JOBS = "|".join((
    _RANK,
    r"(?:(?:corporate|corp|company|assistant|asst|general)\b\.?\s+)*(?:secretary|secr|secty|secy|sec|treasurer|treas|controller|comptroller)\b\.?",
    r"(?:(?:senior|sr|executive|exec|managing|representative|corporate)\b\.?\s+|co-?\s*)*(?:director|trustee|publisher|founder|partner|executive|officer|counsel)\b",
    r"(?:chief|chf|principal|head|hd)\b(?:(?!\band\b)[^,;&/()–—-])*",
    r"(?:co-?\s*)?(?:c(?:[a-z]|hr|is|of)o|p[aef]o)\b",
))
_TOKEN = re.compile(
    r"(?P<sep>\s*(?:[,;:/(–—-]\s*)*(?:&|\band\b|\+)\s*|\s*[,;:/(–—-]\s*)|"
    + "|".join(rf"(?P<{key}>\b{rx})" for key, (_, rx) in _OFFICES.items() if key != "pres")
    + rf"|(?P<job>\b(?:{_JOBS}))|(?P<pres>\b{_OFFICES['pres'][1]})|(?P<word>[^\s,;:/&()+–—-]+)", re.IGNORECASE)


def _tokens(title: str) -> list[tuple[str, str]]:
    """The title as [(what it is, what stands before it)]: a key of `_OFFICES`,
    "job" or "word", behind "" (nothing but a space), "and", ";", "-" (a dash
    without spaces), " - " or ","."""
    out: list[tuple[str, str]] = []
    before = ""
    for m in _TOKEN.finditer(title.replace("’", "'")):
        if m.lastgroup != "sep":
            out.append((m.lastgroup or "word", before))
            before = ""
            continue
        text = m.group().strip()
        if re.search(r"&|\+|and", text, re.IGNORECASE):
            before = "and"
        elif text in "-–—":
            before = "-" if m.group() == text else " - "
        else:
            before = ";" if ";" in text else ","
    return out


def _is_the_jobs_own(tokens: list[tuple[str, str]], last: int) -> bool:
    """Whether the words that end at `last` stand behind a job, as its area."""
    while last and tokens[last] == ("word", ""):
        last -= 1
    return tokens[last][0] != "word"


def named_offices(title: str) -> list[str]:
    """The company's offices a title names, in its order: none in "SVP, Finance",
    none in "President, Automotive"."""
    tokens = _tokens(title)
    kinds = [kind for kind, _ in tokens] + [""]
    seps = [sep for _, sep in tokens] + [""]
    office = [i for i, kind in enumerate(kinds) if kind in _OFFICES]
    limited: set[int] = set()
    for i in reversed(office):                      # from behind, and on to the offices in one row before it
        if kinds[i + 1] == "word" and seps[i + 1] != "and" \
                or i + 1 in limited and seps[i + 1] != ";" and not (kinds[i + 2] == "word" and seps[i + 2] == "-"):
            limited.add(i)
    ahead: set[int] = set()
    for i in office:                                # from the front, and on to those in one row behind it
        if i and kinds[i - 1] == "word" and (not seps[i] or seps[i] in ("-", " - ") and not _is_the_jobs_own(tokens, i - 1)) \
                or i - 1 in ahead and seps[i] != ";":
            ahead.add(i)
    return list(dict.fromkeys(_OFFICES[kinds[i]][0] for i in office if i not in limited | ahead))


def offices_ahead(prose: str) -> list[str]:
    """The offices of the title a sentence goes on with: "Executive Vice President
    and Chief Financial Officer of the Company, effective …" is ["CFO"]. A
    title's own words begin with a capital, the first small one is the
    sentence's."""
    small = next((m.start() for m in _TOKEN.finditer(prose)
                  if m.lastgroup == "word" and m.group()[0].islower()), None)
    return named_offices(prose[:small])


#: what filers shorten in the title of a job, and the whole word
_SHORT = ((r"\b(?:corporate|corp|company)\b\.?\s*", ""), (r"\b(?:secr|secty|secy|sec)\b\.?", "secretary"), (r"\btreas\b\.?", "treasurer"),
          (r"\bcomptroller\b", "controller"), (r"\bchf\b\.?", "chief"), (rf"\b{_OFFICER}", "officer"))


def _ranks_and_jobs(title: str) -> tuple[set[str], set[str]]:
    """The ranks in a title and the jobs it joins, each in one spelling, a job with
    the words that limit it: "SVP, Chief Accounting Officer & Corp. Controller" is
    ({"svp"}, {"chief accounting officer", "controller"}), "President, Automotive"
    (set(), {"president automotive"}), "VP, Finance and Treasurer" ({"vp"}, {"finance",
    "treasurer"}). A seat on the board is no job ("EVP and Director")."""
    rows: list[tuple[str, list[str], bool]] = [("", [], False)]     # what stands before the words, they, and whether they name a job
    ranks: set[str] = set()
    for m in _TOKEN.finditer(re.sub(r"\(\s*[\"“]?[A-Z&]{2,5}[\"”]?\s*\)", " ", title.replace("’", "'"))):     # "Chief People Officer (CPO)"
        kind, said = m.lastgroup or "word", m.group().strip().lower()
        sep, words, named = rows[-1]
        if kind == "sep":
            rows.append((said, [], False))
        elif re.fullmatch(_RANK, said, re.IGNORECASE):
            ranks.add("".join(word if word.endswith("vp") else word[0] for word in re.findall(r"[a-z]+", said)))     # "Sr. Vice Pres.", "s.v.p."
        else:
            for short, whole in _SHORT if kind == "job" else ():
                said = re.sub(short, whole, said, flags=re.IGNORECASE)
            rows[-1] = (sep, [*words, _OFFICES[kind][0].lower() if kind in _OFFICES else said], named or kind != "word")
    jobs: list[str] = []
    limits = False                  # a word behind a job limits it, if no "and" puts it there
    for sep, words, named in rows:
        if words and limits and not named and not re.search(r"&|\band\b|\+|;", sep):
            jobs[-1] += " " + " ".join(words)
        elif words:
            jobs.append(" ".join(words))
            limits = named
    return ranks, set(jobs) - {"director"}


def gives_up(post: str, seat: str, keeps: Iterable[str] = ()) -> bool:
    """Whether who gives up ``post`` and goes on in ``keeps`` leaves this seat:
    each job it names is one of the post's, and one at least is not kept. Dione
    Sturgeon was no longer "Chief Accounting Officer and Controller" but "Vice
    President, Treasurer and Tax", and the seat is called "Chief Accounting
    Officer". The rank beside a job says nothing ("SVP, Chief Accounting
    Officer"); it counts for a seat that has nothing else ("EVP")."""
    ranks, jobs = _ranks_and_jobs(seat)
    mine, given, kept = jobs or ranks, _ranks_and_jobs(post), [_ranks_and_jobs(other) for other in keeps]
    return mine <= set().union(*given) and not mine <= set().union(*(part for both in kept for part in both))
