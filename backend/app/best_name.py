"""The name a person of the SEC's filings stands under: the best grounded of all
the filings give.

Asked by the filings' writer when a person is met again (`scraper.graph_writer`)
and by the merge of two entries (`person_merge`); below both, because the writer
starts the duplicate check, which merges. Which of two names is the better one is
`person_names.name_order`."""
import logging

from app import former_names as former
from app.person_names import name_grounds, name_order
from app.scraper.mapper import parse_full_name
from app.scraper.sources import KNOWN_SOURCES
from app.searchable import searchable

log = logging.getLogger(__name__)


def keep_best_name(session, person_id: str, name: str | None, basis: str | None, newest: bool = False) -> None:
    """A person met again under another name keeps the better-grounded of the
    two (findings item 238); the other becomes an alias.

    The name was the first filing's, for good: Rachel de Oliveira Maia signs
    her own Form 3 at Petrobras and an attorney signs the one at Vale, Vale is
    scraped first, and she stood as "Maia Rachel de Oliveira" — EDGAR's record
    turned on the guess that a surname is one word — with the form she spelt
    her name on read a minute later and ignored. Of 167 persons with several
    forms 9 got two names from them.

    Only the SEC's own persons: one with a Wikidata item shows the item's
    label (item 279), another register's person the register's name. Only
    where the caller holds the person by a hard id or by this very name — a
    two-word name met in the other order is left as it is.

    ``newest``: this name is a 13D group's newest word for its party, and of two
    equally grounded the newest stands — as it does when the group's statements
    are read newest first, in a rebuild (item 349). Not over the same letters:
    "JOHN FICHTHORN" and "Peter A Feld" are no news of anybody's name."""
    name = (name or "").strip()
    rec = session.run("MATCH (p:Person {id: $id}) RETURN p.full_name AS name, p.name_basis AS basis, "
                      "p.aliases AS aliases, p.wikidata_id AS qid, p.source_id AS source",
                      id=person_id).single()
    if not rec or not name or rec.get("qid") or rec.get("source") != KNOWN_SOURCES["sec_edgar"]["id"]:
        return
    stored, stored_basis = rec.get("name") or "", rec.get("basis")
    best, best_basis = max((stored, stored_basis), (name, basis), key=lambda nb: name_order(*nb))
    if newest and name_grounds(basis) == name_grounds(stored_basis) and not former.same_name(name, stored):
        best, best_basis = name, basis
    if (best, best_basis) == (stored, stored_basis) and name == stored:
        return
    # the other spelling stays findable, whichever of the two it is
    aliases = list(rec.get("aliases") or [])
    for other in (stored, name):
        if other and other != best and other not in aliases:
            aliases.append(other)
    aliases = [a for a in aliases if a != best]
    first_name, last_name = parse_full_name(best)
    session.run("MATCH (p:Person {id: $id}) SET p.full_name = $full, p.first_name = $first, p.last_name = $last, "
                "p.name_basis = $basis, p.aliases = $aliases, p.search_text = $search_text",
                id=person_id, full=best, first=first_name, last=last_name, basis=best_basis,
                aliases=aliases, search_text=searchable(best, *aliases))
    if best != stored:
        log.info("Person %s: %r is now %r (%s; findings item 238)", person_id, stored, best, best_basis)
