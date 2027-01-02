"""Name-matching helpers shared by the proxy-statement writer.

Pure functions: generate reversed-name / nickname / article-and-punctuation
variants used to match EDGAR and proxy names against DB node names, and the
union of two alias lists every writer stores a node's names with.
"""
import re as _re


# The one table of short given names and the formal names they stand for, used
# by every place that compares people's first names: the proxy writer's name
# variants, the seat and table-row matcher (`sec_roster.match_owner`) and the
# duplicate-person scan (`person_dedup`). There were two, and they drifted
# (findings item 224): the scan knew 51 short names, the scrapers 30, so a proxy's
# "Greg Abel" met no owner "ABEL GREGORY E" while the scan paired the two — and
# they disagreed on "Steve" and "Ted". A short name can stand for several formal
# ones ("Steve" is Stephen or Steven, "Pat" Patricia or Patrick): each is listed,
# and the callers that must name ONE person (`match_owner`) keep their own
# exactly-one rule. Add a name here, never in a table of your own.
NICKNAMES: dict[str, tuple[str, ...]] = {
    "al":      ("albert",),
    "alex":    ("alexander", "alexandra"),
    "andy":    ("andrew",),
    "ben":     ("benjamin",),
    "beth":    ("elizabeth",),
    "betty":   ("elizabeth",),
    "bill":    ("william",),
    "billy":   ("william",),
    "bob":     ("robert",),
    "bobby":   ("robert",),
    "charlie": ("charles",),
    "chris":   ("christopher", "christine", "christina"),
    "chuck":   ("charles",),
    "dan":     ("daniel",),
    "danny":   ("daniel",),
    "dave":    ("david",),
    "dick":    ("richard",),
    "don":     ("donald",),
    "ed":      ("edward",),
    "eddie":   ("edward",),
    "fred":    ("frederick",),
    "gene":    ("eugene",),
    "greg":    ("gregory",),
    "hank":    ("henry",),
    "jack":    ("john",),
    "jeff":    ("jeffrey",),
    "jen":     ("jennifer",),
    "jim":     ("james",),
    "jimmy":   ("james",),
    "joe":     ("joseph",),
    "joey":    ("joseph",),
    "johnny":  ("john",),
    "kate":    ("katherine",),
    "katie":   ("katherine",),
    "ken":     ("kenneth",),
    "larry":   ("lawrence",),
    "liz":     ("elizabeth",),
    "matt":    ("matthew",),
    "meg":     ("margaret",),
    "mickey":  ("michael",),
    "mike":    ("michael",),
    "nick":    ("nicholas",),
    "pat":     ("patricia", "patrick"),
    "peggy":   ("margaret",),
    "rich":    ("richard",),
    "rick":    ("richard",),
    "rob":     ("robert",),
    "ron":     ("ronald",),
    "sam":     ("samuel", "samantha"),
    "steve":   ("stephen", "steven"),
    "sue":     ("susan",),
    "ted":     ("theodore", "edward"),
    "tim":     ("timothy",),
    "tom":     ("thomas",),
    "tommy":   ("thomas",),
    "tony":    ("anthony",),
    "will":    ("william",),
}


_MC = _re.compile(r"\bMc([a-z])(?=[a-z]{2})")


def restore_mc(cased: str) -> str:
    """The capital a "Mc" surname lost when a name written wholly in capitals
    was brought to ordinary casing: "Mckenna" → "McKenna", "Mccarthy" →
    "McCarthy" (findings item 222). For such a name only — one a source
    writes in ordinary casing is the source's spelling and is not touched.

    Every source that writes names properly does so: all 20 "Mc" surnames in
    EDGAR's mixed-case records sampled, the 3 on Wikidata, the 3 SEC persons a
    signature spelt — none writes "Mcx". "Mac" is left alone: "Mackenzie",
    "Machado", "Maciel" are the rule there (13 of dev's 14), "MacGregor" the
    exception, and capitals do not say which."""
    return _MC.sub(lambda m: "Mc" + m.group(1).upper(), cased)


def formal_names(given: str) -> tuple[str, ...]:
    """The formal names a short given name stands for ("steve" → stephen,
    steven), none for a name that is no nickname. Lower case in and out."""
    return NICKNAMES.get((given or "").lower(), ())


def same_given_name(a: str, b: str) -> bool:
    """Whether two given names are one name: the same word, a short name and
    one of its formal names ("Greg" ~ "Gregory"), or two short names of one
    formal name ("Bob" ~ "Rob"). Two formal names never are — "Stephen" is not
    "Steven", though "Steve" is either."""
    a, b = (a or "").lower(), (b or "").lower()
    if not a or not b:
        return False
    return bool({a, *formal_names(a)} & {b, *formal_names(b)})


def _name_words(name: str) -> list[str]:
    """Strip punctuation and split into words."""
    return name.replace(".", "").replace(",", "").strip().split()


def _person_name_variants(name: str) -> list[str]:
    """
    Generate name candidates to match SEC reversed-name format and nicknames.

    SEC filings store names as "Last First [Mid]" (no periods).
    Proxy statements use "First [Mid.] Last".

    Examples:
      "Sergey Brin"       → [..., "Brin Sergey"]
      "Warren E. Buffett" → [..., "Buffett Warren E", "Buffett Warren"]
      "Larry Page"        → [..., "Page Larry", "Lawrence Page", "Page Lawrence"]
    """
    variants: list[str] = [name]
    clean = name.replace(".", "").replace(",", "").strip()
    words = clean.split()

    if len(words) == 2:
        variants.append(f"{words[1]} {words[0]}")
    elif len(words) == 3:
        variants.append(f"{words[2]} {words[0]} {words[1]}")
        variants.append(f"{words[2]} {words[0]}")
        variants.append(f"{words[0]} {words[2]}")

    if clean != name:
        variants.append(clean)

    # Nickname expansion on the first word — every formal name it stands for
    for formal in formal_names(words[0]) if words else ():
        exp_words = [formal.capitalize()] + words[1:]
        variants.append(" ".join(exp_words))
        if len(exp_words) == 2:
            variants.append(f"{exp_words[1]} {exp_words[0]}")
        elif len(exp_words) == 3:
            variants.append(f"{exp_words[2]} {exp_words[0]} {exp_words[1]}")
            variants.append(f"{exp_words[2]} {exp_words[0]}")

    return list(dict.fromkeys(variants))


def _entity_name_variants(name: str) -> list[str]:
    """
    Generate entity name candidates that differ only in articles/punctuation.

    Handles cases like:
      "The Vanguard Group, Inc." → also tries "Vanguard Group, Inc.", "Vanguard Group Inc"
      "BlackRock, Inc."          → also tries "BlackRock Inc", "Blackrock Inc."
    """
    variants: list[str] = [name]
    # Strip leading "The "
    no_the = _re.sub(r"^the\s+", "", name.strip(), flags=_re.IGNORECASE)
    if no_the != name:
        variants.append(no_the)
    # Strip commas and periods
    for base in [name, no_the]:
        no_punct = base.replace(",", "").replace(".", "")
        variants.append(no_punct)
    return list(dict.fromkeys(variants))


# ── What a cover page writes around a name (findings item 354) ───────────────

#: the document's own shorthand for a party: 'Roelof Botha ("RB")', 'Sofinnova
#: Venture Partners X, L.P. ("SVP X")'. Not '(the "Telmex Trust")', which is how
#: a trust with a number for a name is called at all. (A subsidiary list drops
#: that one too: `sec_ex21._DEFINED_TERM`.)
_SHORTHAND = _re.compile(r"\s*\(\s*(?:[“\"][^”\"]{1,90}[”\"]|[‘'][^’']{1,90}[’'])\s*\)")
_FORMER = r"(?:formerly(?:,|\s+(?:known\s+as|named))?|f/?k/?a)"
_FORMERLY = _re.compile(rf",?\s+{_FORMER}\s+(?P<other>\S.*)$", _re.I)
#: the same in brackets: "FIG Blue LLC (f/k/a FIG Corp.)" (findings item 382). A bracket inside
#: is the former name's own, and a text cover's last one is cut: "(f/k/a Investor (Guernsey) Limited"
_FORMERLY_NOTE = _re.compile(rf"\s*\(\s*{_FORMER}\s+(?P<other>(?:[^()]|\([^()]*\))+)\)?", _re.I)
#: the party's tax number: "Pfizer Inc. (IRS Identification No.: 13-5315170)"
#: (findings item 380). Known by its shape, as the text covers' reader does
#: (`sec_13dg_text._COVER_NAME_END`)
_TAX_NUMBER = _re.compile(r"\s*\([^()]*\b\d{2}-\d{7}\b[^()]*\)")


def without_shorthand(name: str | None) -> tuple[str, str | None]:
    """A party's name as a cover page types it → (the name, the one it had
    before when the page says it): 'Control Empresarial de Capitales S.A. de
    C.V, formerly known as Inversora Carso, S.A. de C.V. ("Control
    Empresarial")' is one of each and a shorthand. Its tax number goes too."""
    plain = _TAX_NUMBER.sub("", _SHORTHAND.sub("", name or "")).strip(" ,;")
    m = _FORMERLY_NOTE.search(plain) or _FORMERLY.search(plain)
    if m and (left := (plain[:m.start()] + plain[m.end():]).strip(" ,;")):
        return left, m.group("other").strip(' ,;"“”')
    return plain or (name or "").strip(), None


#: two words have to be left: "Dr. Healy" keeps the title, it is all there is.
#: "Sir" stays, a style borne with the name (Sir Richard Branson)
_CIVIL_TITLE = _re.compile(r"^(?:(?:mr|mrs|ms|miss|dr|prof|professor)\b\.?\s+)+(?=\S+\s+\S)", _re.I)
#: only behind a comma: "Jack Ma" is a name, "Noubar B. Afeyan, Ph.D" has a degree
_DEGREE = _re.compile(
    r"(?:\s*,\s*(?:ph\.?\s?d|m\.?\s?d|j\.?\s?d|d\.?\s?phil|m\.?\s?b\.?\s?a|cfa|cpa|esq|esquire)\b\.?)+\s*$", _re.I)


#: what somebody holds shares as for others
_PART = (r"(?:co-?\s?)?(?:trustee|executor|executrix|administrator|administratrix|guardian|custodian|manager"
         r"|personal\s+representative)s?")
#: In what capacity a human being signs, behind their name (findings item 380):
#: "Philip A. Norcross, individually and in his capacity as Manager and Trustee",
#: "Mark Pearson, as AXA Voting Trustee", "Barbara K. Whitman, Trustee under Trust
#: Agreements dated …", "Wayne K. Goldstein (in the capacity described herein)".
#: "as" alone says so only behind a comma or a bracket, else the part has to follow it.
_CAPACITY = _re.compile(
    r"(?<=\S)(?:[\s,(]+(?:(?:not|acting)\s+)?(?:individually|solely|in\s+(?:his|her|their|the)\s+(?:\w+\s+)?capacity"
    rf"|as\s+(?:(?:an?|the|sole|successor)\s+)*{_PART})"
    rf"|\s*[,(]\s*(?:(?:acting\s+)?as|{_PART}))\b.*$", _re.I | _re.S)


#: EDGAR's records have no comma: "DOE JANE M TRUSTEE", as 26 people's end (findings
#: item 368). Two words have to be left
_TRUSTEE_AT_THE_END = _re.compile(r"(?<=\S)\s+(?:co-?\s?)?trustees?\s*$", _re.I)


def without_titles(name: str | None) -> str:
    """A human being's name without the title before it, the degrees behind
    it and the capacity they sign in: "Dr. Maha Katabi", "Athena Countouriotis,
    M.D.", "Ralph Lauren, individually and as trustee".

    For a party the filer calls an individual, and for no other: "Dagmar Dolby,
    as Trustee of the Ray Dolby 2002 Trust A dated April 19, 2002" is a trust
    that is named by its trustee, with a number of its own at EDGAR."""
    plain = _CAPACITY.sub("", (name or "").strip())
    bare = _TRUSTEE_AT_THE_END.sub("", plain)
    plain = bare if " " in bare else plain
    return _DEGREE.sub("", _CIVIL_TITLE.sub("", plain)).strip()


#: The words about its scope a proxy table puts behind a holder's name:
#: "BlackRock, Inc. and affiliates", "The Vanguard Group, Inc. and its
#: affiliates", "FMR LLC together with its subsidiaries" (findings item 203),
#: "CURO Group Holdings Corp (and its subsidiaries)", "ALPS Advisers, Inc. and
#: its advised entities", "PNC Bank, N.A. and affiliates (including shares held
#: in Barbey Family trust accounts)" and "Two Seas Capital LP, et. al." (item 387)
_AFFILIATES_TAIL = _re.compile(
    r"[,;]?\s*\(?\s*(?:and|&|together\s+with|with)\s+(?:its|their|certain\s+of\s+its|certain)?\s*"
    r"(?:affiliates?|(?:affiliated|advised)\s+(?:entities|funds|companies|persons)|subsidiaries|related\s+(?:entities|parties))"
    r"\s*\)?\s*(?:\(including\b[^()]*\)\s*)?$"
    r"|[,;]?\s+et\.?\s+al\b.*$", _re.I)


def without_affiliates(name: str | None) -> str:
    """A holder's name without the "and affiliates" tail a proxy table adds:
    the holding a 13D/G reports is the filer's with its subsidiaries already,
    so "BlackRock, Inc. and affiliates" is BlackRock, Inc.'s row — Workday's
    2026 proxy (9 % of Class A, 3 % of the votes) beside BlackRock's 13G/A."""
    return _AFFILIATES_TAIL.sub("", name or "").strip()


#: a footnote's mark: "(1)", "(2)" touching the word before it, "(i)", "†", "**", a superscript
_FOOTNOTE_MARK = _re.compile(r"[†‡§*¹²³⁴⁵⁶⁷⁸⁹⁰]+|\(\s*(?:\d+|[ivx]+)\s*\)")


def without_footnote_marks(text: str | None) -> str:
    """A name or a signature line without the marks that point to a footnote,
    wherever they stand: "Gill Andrews Pratt (1)" (findings item 416). For
    persons: a company may be called "Fund (2)"."""
    return " ".join(_FOOTNOTE_MARK.sub(" ", text or "").split()).replace(" ,", ",")


def _merge_aliases(existing: list[str] | None, new: list[str] | None,
                   current_name: str | None = None) -> list[str]:
    """Union of `existing` + `new` aliases, order-preserving, deduped
    case-insensitively, excluding the entity's current legal name."""
    out: list[str] = []
    seen: set[str] = set()
    skip = (current_name or "").strip().lower()
    for a in list(existing or []) + list(new or []):
        a = (a or "").strip()
        k = a.lower()
        if a and k != skip and k not in seen:
            seen.add(k)
            out.append(a)
    return out
