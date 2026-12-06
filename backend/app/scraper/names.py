"""Name-matching helpers shared by the proxy-statement writer.

Pure functions: generate reversed-name / nickname / article-and-punctuation
variants used to match EDGAR and proxy names against DB node names.
"""
import re as _re


# The one table of short given names and the formal names they stand for, used
# by every place that compares people's first names: the proxy writer's name
# variants, the seat and table-row matcher (`sec_roster.match_owner`) and the
# duplicate-person scan (`routers/persons`). There were two, and they drifted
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
