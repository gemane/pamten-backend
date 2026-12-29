"""The names and birth dates of two person entries, compared: the key a name is
matched by, the spellings it is looked up under, its surname, and whether two
dates can be one birth.

Nothing here asks the database. The duplicate check (`app.person_dedup`), the
rule for one person (`app.same_person`), the companies as evidence
(`app.person_evidence`) and a person's page (`app.person_identity`) all compare
with these functions."""
import re
import unicodedata
from collections import defaultdict
from itertools import combinations

from app.scraper.names import same_given_name
from app.searchable import fold, write_out


_HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "sir", "prof", "mx", "madam", "hon", "rev"}
#: a word of a name, in any script: what is left of it once the accents are folded
#: ("Muñoz" is "munoz"). Until 2026-12-24 a word was `[a-z0-9]+` of the name as
#: written, which broke "Muñoz" into "mu" and "oz" (findings item 352)
_WORD = re.compile(r"[^\W_]+")


def _name_key(full_name: str | None, spell=fold) -> tuple:
    """Order/case/honorific-insensitive token set — 'Page Lawrence' == 'Lawrence Page' —
    of the name in a plain spelling (`app.searchable`): "George Muñoz" is "George Munoz".

    Middle INITIALS are dropped: "Eric E. Schmidt" is not a different person from
    "Eric Schmidt", and treating the "e" as a distinguishing token kept SEC's
    initialled filings apart from their Wikidata nodes forever. Only when at
    least two substantive tokens remain — "J. Smith" keeps its initial, because
    reducing it to ("smith",) would match every Smith in the graph.
    """
    toks = [t for t in _WORD.findall(spell(full_name)) if t not in _HONORIFICS]
    substantive = [t for t in toks if len(t) > 1]
    return tuple(sorted(substantive if len(substantive) >= 2 else toks))


def _name_keys(full_name: str | None) -> set[tuple]:
    """The keys of both plain spellings: "Döpfner" is filed as "Dopfner" by one
    register and as "Doepfner" by another. One key for most names."""
    return {_name_key(full_name), _name_key(full_name, write_out)}


def _name_lookup_variants(name: str) -> set[str]:
    """Spellings of `name` to look up by exact (indexed) match, besides itself.

    The scan matches on `_name_key`, but the scoped candidate set can only be
    fetched by exact string — so a seed could never RETRIEVE the node it would
    then have matched. SEC writes "Eric E. Schmidt" and "Page Lawrence";
    Wikidata holds "Eric Schmidt" and "Larry Page". Both differences are
    mechanical, so the variants are generated the same way rather than guessed:
    drop the initials, and swap a two-token name's order.

    Deliberately not exhaustive — no string can enumerate every spelling with a
    given key: every variant here is SHORTER than the name, so a seed written
    under the fuller spelling finds its twin and one written under the shorter
    never did. `_fulltext_name_candidates` fetches that direction. Nickname
    matches against pre-existing persons stay the full scan's job.
    """
    toks = [t for t in re.findall(r"[\w.'-]+", name or "") if t.lower().strip(".") not in _HONORIFICS]
    full = [t for t in toks if len(t.strip(".")) > 1]
    out = set()
    if len(full) >= 2:
        out.add(" ".join(full))                    # "Eric E. Schmidt" → "Eric Schmidt"
        if len(full) == 2:
            out.add(f"{full[1]} {full[0]}")        # "Page Lawrence" → "Lawrence Page"
    if len(toks) == 2:
        out.add(f"{toks[1]} {toks[0]}")
    out.discard(name)
    return out


#: A name's grounds (`Person.name_basis`, `sec_13dg_text.NAME_*`), weakest first.
#: Not listed, and so weakest: EDGAR's record turned on a guess ("record"), and a
#: name no reader graded.
_NAME_GROUNDS = {"typed": 1, "order": 2, "document": 3}


def name_grounds(basis: str | None) -> int:
    """How well a person's name is grounded: 0 for EDGAR's record turned on a
    guess or a name nobody graded, more for one a schedule types, for a
    document's order of the record's words, for the person's own document."""
    return _NAME_GROUNDS.get(basis or "", 0)


def name_order(name: str | None, basis: str | None) -> tuple:
    """The fixed order two names of one person are compared by, the greater one
    stands: the better grounded; of two equally grounded the longer ("Neil D.
    Hunt" before "Neil D Hunt"), then the later in code-point order ("dos Anjos"
    before "Dos Anjos"). The last two are not judgements — they are there so
    that the result is the same whichever filing is read first, and whichever
    of two entries a merge keeps (findings items 238 and 399). `app.best_name`
    applies it."""
    return (name_grounds(basis), len(name or ""), name or "")


def lacks_accents(name: str | None, others) -> bool:
    """Whether one of the other names is this very one with its accents: "Soren
    Example" beside "Søren Example", "Mueller" beside "Müller". Whoever typed them
    knew more; the letters without them can be made of the others, never the
    other way round (findings item 446). A long dash or a wide letter is a way
    to type and no accent."""
    def accents(n: str) -> int:
        return sum(c.isalpha() and not c.isascii() for c in unicodedata.normalize("NFKC", n))
    name = name or ""
    return any(accents(o) > accents(name) and fold(name) in (fold(o), write_out(o)) for o in others if o)


def _norm_place(place: str | None) -> str:
    return "".join(_WORD.findall(fold(place)))


def _first_token(name: str | None) -> str:
    m = _WORD.findall(fold(name))
    return m[0] if m else ""


def _surname_key(last_name: str | None, full_name: str | None) -> str:
    """Normalised surname — the final token of the parsed last_name if present,
    else the final (honorific-stripped) token of the full name.

    The FINAL token, not the whole field: `parse_full_name` splits on the first
    space, so every middle name lands in last_name — "Eric E. Schmidt" parses to
    ("Eric", "E. Schmidt") and keying on "eschmidt" put him in a different bucket
    from "Eric Schmidt", which is why the two never met. Being slightly lossy
    here (a Dutch "Van Der Berg" keys as "berg") only widens the candidate
    bucket; the pair still needs a shared company and a compatible given name,
    and only ever reaches `medium` — review, not an automatic merge.
    """
    source = last_name if (last_name and last_name.strip()) else full_name
    toks = [t for t in _WORD.findall(fold(source)) if t not in _HONORIFICS]
    return toks[-1] if toks else ""


def _first_compatible(a: str | None, b: str | None) -> bool:
    """
    True if two given names plausibly denote the same person — an exact match, a
    known nickname/legal-name pair (Bob↔Robert), a prefix (Dave↔David), or a
    shared two-letter stem (Larry↔Laurence). Intentionally lenient: it only ever
    fires as a *review* suggestion alongside a shared company and surname.
    """
    a, b = _first_token(a), _first_token(b)
    if not a or not b:
        return False
    if a == b:
        return True
    if same_given_name(a, b):                            # Bob ↔ Robert (cross-initial)
        return True
    if a.startswith(b) or b.startswith(a):               # Dave ↔ David, Ed ↔ Edward
        return True
    if len(a) >= 2 and a[:2] == b[:2]:                   # Larry ↔ Laurence, Steve ↔ Stephen
        return True
    return False


def _unmarked_key(name: str | None) -> tuple:
    """`_name_key` without a generational mark: father and son read alike."""
    return tuple(t for t in _name_key(name) if t not in _GENERATION_WORDS)


#: a generational mark is not a surname — "Thomas S Murphy Jr" is a Murphy,
#: "John Smith Jnr" a Smith (item 147). "Junior" / "Senior" stay out: both are
#: surnames of their own.
_GENERATION_WORDS = {"jr", "jnr", "sr", "snr", "ii", "iii", "iv"}


def _birth_parts(value: str | None) -> tuple:
    """A birth date as the parts its source states: Companies House gives a
    month (`1957-08`), Wikidata a day, or a year written `1957-00-00`."""
    parts = (value or "")[:10].split("-")
    while parts and parts[-1] in ("", "00"):
        parts.pop()
    return tuple(parts)


def births_compare(a: str | None, b: str | None) -> str | None:
    """`same`, `different`, or None when the two say too little to tell.

    Compared at the precision both state (findings item 122): the register's
    `1957-08` and Wikidata's `1957-08-11` are one birth date — read as two, they
    kept Masayoshi Son apart as "likely distinct". A year alone that agrees
    settles nothing (one name in forty shares it), so it is neither."""
    pa, pb = _birth_parts(a), _birth_parts(b)
    n = min(len(pa), len(pb))
    if not n:
        return None
    if pa[:n] != pb[:n]:
        return "different"
    return "same" if n >= 2 else None


def birth_clusters(members: list) -> list[list]:
    """The members whose birth dates say they are one person, as lists of two or
    more. A member without a date is in none (item 122: it merged along with
    two others who shared one), and neither is a set the dates contradict
    inside — a month between two different days of it."""
    dated = [m for m in members if _birth_parts(m.get("birth_date"))]
    parent = list(range(len(dated)))

    def find(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i
    for i, j in combinations(range(len(dated)), 2):
        if births_compare(dated[i]["birth_date"], dated[j]["birth_date"]) == "same":
            parent[find(i)] = find(j)
    sets: dict[int, list] = defaultdict(list)
    for i, m in enumerate(dated):
        sets[find(i)].append(m)
    return [ms for ms in sets.values() if len(ms) >= 2 and not any(
        births_compare(x["birth_date"], y["birth_date"]) == "different" for x, y in combinations(ms, 2))]


def _name_months(members: list) -> int:
    """How many different birth months (year and month) the bearers of one
    name state — at least that many people carry it. The measure of how common
    a name is, taken on the graph itself (findings item 124): two different
    people of a name that spans m months share one of the register's ~605
    effective birth months with probability m(m−1)/2/605 — 0.5 % at three,
    1.7 % at five, and "David Smith" spans 331."""
    return len({parts[:2] for m in members if len(parts := _birth_parts(m.get("birth_date"))) >= 2})
