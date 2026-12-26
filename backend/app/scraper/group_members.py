"""The parties of a joint 13D/G as keys: the roster a `VotingGroup` node keeps (`member_keys`), and when two of
them are one party. The writer, the group's history and the panel's sums compare rosters by these.
"""
import unicodedata

from app.scraper.mapper import normalize_entity_name


def _member_key(name: str, cik: str | None) -> str:
    """Both identifiers for one party, encoded "cik|name".

    EDGAR gives a CIK only to members that are registrants — of AB InBev's nine
    reporting persons exactly one is — and pre-2024 filings carry names alone.
    Keeping both, and matching on either, is what lets a member that has a CIK in
    a post-2024 XML filing still match itself in an older SGML amendment.

    Encoded as a string rather than kept as a dict because the roster is stored
    on the node, and ArcadeDB rejects a property whose list contains maps
    ("InvalidPropertyType - Property values can not contain map values"). A list
    of scalars is fine — `interest_types` on PSC edges is the precedent.
    """
    from app.scraper.sec_client import _cik_int
    # Fold diacritics before normalising. EDGAR writes these names in ASCII —
    # "Eugenie Patri Sebastien S.A.", "BRC S.a R.L." — while every other source
    # accents them, and `normalize_entity_name` preserves accents, so the same
    # party would otherwise key two different ways ('brc rl' vs 'brc sà rl').
    # Folded here rather than in the shared normaliser: that one drives entity
    # dedup graph-wide and changing it is a separate decision.
    folded = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    norm = normalize_entity_name(folded) or folded.strip().lower()
    return f"{_cik_int(cik).zfill(10) if cik else ''}|{norm}"


def _split_member_key(key: str) -> tuple:
    cik, _, norm = (key or "").partition("|")
    return (cik or None), norm


def _same_member(a: str, b: str) -> bool:
    """One party seen twice. Either identifier suffices, because which one a
    filing carries depends on the era it was filed in."""
    a_cik, a_name = _split_member_key(a)
    b_cik, b_name = _split_member_key(b)
    if a_cik and b_cik:
        return a_cik == b_cik
    return bool(a_name) and a_name == b_name
