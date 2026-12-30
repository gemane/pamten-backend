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

#: jobs that are none of these offices and limit none either; "CLO" is the chief
#: legal officer of one company and the chief lending officer of another
_JOBS = "|".join((
    # a rank: "EVP", "Sr. Executive Vice President", "E.V.P."
    r"(?:(?:senior|sr|executive|exec|first|corporate|corp|assistant|asst|global)\b\.?\s*)*(?:vice\b[\s-]*pres(?:ident)?|(?:s?e|s)?\.?v\.?p)\b\.?",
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
