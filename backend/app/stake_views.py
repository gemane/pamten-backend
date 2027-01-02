"""
The two readings of a holding — what the holder OWNS of the company and what
it controls of the VOTE — for the "Ownership / Voting power" switch (findings
item 176).

An edge states several numbers and none of them is "the" stake everywhere:

* `stake_percent` is what the source filed. For a 13D/G that is a percentage
  of ONE share class, a founder's "81.2 % of Class A assuming my own
  conversion" beside a fund's "15.0 % of Class A";
* `company_percent` is the holder's shares over every ordinary share of the
  company (`app/scraper/company_share.py`), where the issuer has several
  classes and the count can be trusted;
* `voting_power_pct` is the share of the vote — the issuer's ownership table
  states it (`table_pass.write_table_voting_power`), a register states it (UK
  PSC's voting-rights band);
* `bloc_percent` is what a 13D filing group's statement reports, and every
  party's repeats: a percentage of ONE share class. On the group's own holding
  it is what its parties hold together, as a single holder's `stake_percent`
  is what that one holds, less the shares of others they only vote
  (`stake_figures.owned_together`; findings item 394: until then the ownership
  reading had no number there, though at Eve it is Embraer's 71.9 %). On a party's
  holding it says nothing of what the party owns. With one class of shares
  it is the group's share of the votes too; with several it is not — TPG's
  founders report 54 % of the Class A stock and cast 93.7 % of the votes
  (findings item 378; until then it stood in `voting_power_pct`, and Bio-Rad's
  97.2 % of Class B beside 10.5 % of Class A made 115 % of the votes).

* `merger_percent` is an ESTIMATE of what a holder of both companies of a
  share merger holds of the merged one, where its statement is from before
  the closing (`app/scraper/merger_share.py`, findings item 309): the
  recalculated percentage plus its part of the shares issued for the target.

* `own_list_shares` and `own_list_percent` are what the holder has by its own
  quarterly list, over every share of the company, where that is a later word
  than its statement (`app/scraper/own_lists.py`): the last thing it said.
  `own_list_why` is set where the statement speaks for today no more. Else it is
  in force, and what the list does not say, the votes of a company with several
  classes, stands as it was stated (findings item 493).

`views(rel, multi_class)` gives one percentage per reading, with what it
stands on and the ownership type that percentage makes:

    ownership  the holder's own list, else company_percent,      basis listed | company |
               else the merger estimate, else the filed                merger | filed
               percentage (a filing group's: the bloc's,
               as far as it is its parties')
    voting     the stated voting power; for an issuer with ONE   basis stated | bloc |
               class a filing group's percentage of it, else           ownership
               the ownership percentage (one share, one vote,
               and the only one of a holder's own list, which is
               later than the votes stated beside its statement: with
               several classes these stand while the statement does);
               for an issuer with several classes
               (`is_multi_class`), or a percentage of another
               security (`security_kind`: a preferred, one
               fund, a debt), and nothing stated: no number —
               the votes per share of each class are not read,
               and nothing is estimated

Where the ownership reading is left with the filed percentage at an issuer
with several classes, it says which class that is of (`"of_class": {"name"}`,
`_of_class`): Brandes' 24.3 % is of Grifols' Class B, and nobody can say of
what part of the company (findings item 330).

A statement is about one class. Where the holder's own quarterly list names
shares of another one, the reading says what it has of each (`"classes"`: the
statement's class first, `_classes`; findings item 474), and the share of the company
is of both: Capital World has 13.0 % of Zillow's Class A and 7.2 % of its Class C,
together 8.1 % of the company. Where nobody says how much of the other class a holder
has, or its list is known to carry only a part of what it reports, the reading is
`"partial"`: at least that.

`summaries(owners, …)` adds up each reading with the rules the filed sum has
always had (`ownership_summary._ownership_summary`: stale holdings, an owner
looked through, shares counted in another's row, no free float beside an
unknown), and says when a reading has no total:

* ownership, an issuer with one class: every percentage is of that class,
  whatever the filings call it. "COM", "Common" and "REIT" beside "Common
  Stock" read as several securities, and 92 of 567 companies with one class
  and several holders had no total (findings item 489);
* ownership, an issuer with several classes: holders with a company-wide
  share add up; one that has only its filed class percentage is another
  denominator, and with one such holder among them there is no total
  (`multi_class`, as the filed sum says it). Nor is there one where every
  holder's percentage is of the same class (`one_class`): what Brandes' 24.3 %
  leaves is the rest of Grifols' Class B, not of the company;
* voting: a holder without a number makes the rest partial (`unknown_owners`).
  A bloc's figure on the holding of a party whose group is not listed is shown,
  never added: nobody says how much of it is its own.

What a filing group reports is its parties' together, so either reading adds it
once (`_count_blocs_once`): a party listed with a holding of its own is counted
in the group's, with a company one of the parties controls, and so is a second
group with the same shares — the Bio-Rad family files one statement per class,
Endeavor and Silver Lake one each for the same block of TKO.

A 13D/G's percentage is "beneficial ownership": it counts the shares the
holder may still receive — warrants, options, convertible notes — in the count
and in the total, each holder for itself (Rule 13d-3(d)(1)). Shown for the
holder it is what was filed; added up over a company's holders it counts
shares nobody holds, and Wolfspeed's holders made 108 %. Where a checked
reading of the statement tells the two apart (`held_shares`, `held_percent`,
findings item 253), the ownership reading carries them beside the filed
figure (`"held": {"pct", "shares"}`) and the SUM takes the held shares:
Renesas is shown with its filed 39.9 % and added with 31.5 %. Where the
statement does not say it, the holder's own quarterly list may (`"held"` then has
its `"day"` and `"url"`; findings item 252). The summary says how many holders it
counted so (`held_owners`), and of how many nobody knows how much of their figure
is issued (`unissued_owners`). The voting reading does
the same where that figure is what it shows as the votes (basis "ownership", and
"bloc" on a filing group's line): a share nobody has issued casts none (findings
items 398 and 491).

Across a share merger the recalculated percentage of a holder of both
companies is too low — it received shares for its target shares — and the
back-test put the estimate nearer the holder's next statement than either
filed number (median 1.03 points against 1.96). So the ownership reading
shows and adds the estimate, marked `"basis": "merger"`, with what it stands
on beside it (`"merger": {"recalculated", "target_pct", "target_name", "day",
"source_url"}`); the summary says how many holders it counted so
(`merger_owners`). `stake_percent` stays the recalculated number. Where the
estimate is shown as the votes too, it says so there as well.

On a past date (`stake_as_of`, time travel) the edge's filed percentage is the
one that source stated that day, and `company_percent` — today's count over
today's shares — says nothing about it: the ownership reading is the filed one.
The holder's own list counts from its day on (`on_day`).
"""
from __future__ import annotations

from app import other_classes
from app.claims import filing_family
from app.scraper.edge_schema import OWN_LIST
from app.scraper.mapper import derive_ownership_type
from app.share_class import classes_named, in_short, names_a_certificate, of_another_class
from app.stake_figures import owned_together

OWNERSHIP, VOTING = "ownership", "voting"
VIEWS = (OWNERSHIP, VOTING)

#: The denominators the two readings are percentages of — titles for the
#: summary's class buckets, never shown as a security's name.
WHOLE_COMPANY = "the whole company"
ALL_VOTES = "all votes"
AS_FILED = "as filed"
#: … and what a percentage of the whole company stands on
_OF_THE_COMPANY = ("listed", "company")


#: The statements that give a percentage of the class they are about: a 13D/G,
#: and a row of the issuer's own ownership table. A 13F's is of all classes
#: together, and what a Form 4's count is divided by depends on its title.
_OF_ITS_CLASS = ("13dg", "def14a")


def _num(v) -> float | None:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _type_for(rel: dict, pct: float | None) -> str | None:
    """The ownership type a reading's percentage makes: the edge's own where
    the percentage is the filed one, the thresholds' (`derive_ownership_type`)
    where it is another number, and the edge's own again where the reading
    has no number — nothing new is known then."""
    if pct is None or pct == _num(rel.get("stake_percent")):
        return rel.get("ownership_type")
    return derive_ownership_type(pct)


def as_stated(rel: dict, group: bool = False) -> tuple[float | None, str | None]:
    """(percentage of its class, ownership type) a holding gives its holder by the
    statement it stands on. ``group``: the holder is a 13D filing group, and the
    bloc's figure its own as far as the shares are (`owned_together`)."""
    pct = _num(owned_together(rel)[1] if group else rel.get("stake_percent"))
    return pct, _type_for(rel, pct)


def views(rel: dict, multi_class: bool, counted: bool = False, group: bool = False) -> dict:
    """{"ownership": {"pct", "basis", "type"}, "voting": {…}} for one holding.
    ``multi_class``: is a percentage of one class of the ISSUER no share of its
    votes? ``counted``: does its own cover count several classes? (`classes_of`)
    ``group``: is the holder a 13D filing group? (`as_stated`)"""
    filed, _ = as_stated(rel, group)
    listed = _listed(rel)
    company = None if rel.get("stake_as_of") or listed else _num(rel.get("company_percent"))
    merger = None if rel.get("stake_as_of") or listed or company is not None or filed is None else _num(rel.get("merger_percent"))
    own = (_num(rel.get("own_list_percent")) if listed else company if company is not None
           else merger if merger is not None else filed)
    own_basis = ("listed" if listed else "company" if company is not None else "merger" if merger is not None
                 else "filed" if filed is not None else None)
    # one share, one vote: of the company's only class, and of no other security —
    # 100 % of Franklin BSP Realty's Series H preferred stood as 100 % of its votes
    one_vote_each = not multi_class and not rel.get("security_kind")
    # a list is the later word on the shares, and so on the votes where each has one
    older = listed and (one_vote_each or rel.get("own_list_why"))
    stated, bloc = (None if older else _num(rel.get(f)) for f in ("voting_power_pct", "bloc_percent"))
    if stated is not None:
        vote, vote_basis = stated, "stated"
    elif bloc is not None and one_vote_each:
        vote, vote_basis = bloc, "bloc"
    elif (own is not None or listed) and one_vote_each:
        vote, vote_basis = own, "ownership"
    else:
        vote, vote_basis = None, None
    beside: dict = {}                         # what the ownership percentage counts or stands on
    held = None if listed else _held(rel)     # a list has no shares still to be issued
    if held is not None and own is not None:
        beside["held"] = held
    if rel.get({"listed": "own_list_partial", "company": "company_partial"}.get(own_basis, "")):
        beside["partial"] = True
    if merger is not None:
        # what the estimate stands on, for the row that shows it
        beside["merger"] = {"recalculated": filed, "target_pct": _num(rel.get("merger_target_percent")),
                            "target_name": rel.get("merger_target_name"), "day": rel.get("merger_day"),
                            "source_url": rel.get("merger_source_url")}
    of_class = _of_class(rel, counted) if own_basis == "filed" and multi_class else {}
    classes = {} if listed else _classes(rel, filed)
    # a group's votes are the figure of its shares, and the unissued among those cast none
    beside_votes = beside if vote_basis == "ownership" else {"held": held} if group and held is not None and vote_basis == "bloc" else {}
    return {OWNERSHIP: {"pct": own, "basis": own_basis, "type": _type_for(rel, own), **beside, **of_class, **classes},
            VOTING: {"pct": vote, "basis": vote_basis, "type": _type_for(rel, vote), **beside_votes}}


def _classes(rel: dict, filed: float | None) -> dict:
    """{"classes": [{"name", "pct", "shares"}, …]} — the class the statement is
    about, and behind it what the holder has of the company's others by its own
    list, or by another statement of its own, which has a "form": with the "day" and
    "url" of either, and "counted" where the first count has those shares too
    (`app.other_classes`). {} where it has none, and on a past date."""
    said = None if rel.get("stake_as_of") else rel.get(other_classes.PROP)
    others = [r for r in other_classes.told(said) if r["shares"]]
    if not others:
        return {}
    return {"classes": [
        {"name": in_short(other_classes.own_class(said) or rel.get("share_class")), "pct": filed, "shares": _num(rel.get("shares"))},
        *({"name": in_short(r["class"]), "pct": r.get("percent"), "shares": r["shares"], "day": r.get("day"),
           "url": r.get("url"), **{k: r[k] for k in ("form", "counted") if r.get(k)}} for r in others)]}


def _of_class(rel: dict, counted: bool) -> dict:
    """{"of_class": {"name"}} — the class a filed percentage is of, as the
    statement's title names it: "Class B", "Series A". The name None says "one
    of them": a title "Common Stock" at Sunrise, whose cover counts two
    classes. That only of a holding in force, for today's cover tells nothing
    of the classes there were at an old statement, and only where the cover
    does count several: Restaurant Brands' table knows a second class, one
    share with votes, and a holder's "Common Shares" are the company.

    {} where nobody can say: no title at all (Crown Reserve's table gives its
    sponsor's 18.7 % under "% Total", of both classes); one that names two
    classes, or a certificate on shares of several (Fintech's 9.7 % of
    Televisa's CPOs is 9.7 % of all its shares); another kind of statement
    (`_OF_ITS_CLASS`); another security (`security_kind`), which the page has
    a word for already."""
    title = rel.get("share_class")
    if not rel.get("stake_as_of"):            # the holder's own list may tell it by the security's number
        title = other_classes.own_class(rel.get(other_classes.PROP)) or title
    if (not title or rel.get("security_kind") or names_a_certificate(title)
            or filing_family(rel.get("filing_type")) not in _OF_ITS_CLASS):
        return {}
    named = classes_named(title)
    if len(named) == 1:
        return {"of_class": {"name": named[0]}}
    in_force = not (rel.get("stale") or rel.get("until") or rel.get("stake_as_of"))
    return {"of_class": {"name": None}} if counted and in_force and not named else {}


def on_day(rel: dict, day: str | None) -> dict:
    """A relationship as it stood on ``day`` (None: today), in place: what the
    holder's own list says counts from the list's day on."""
    if day and str(rel.get("own_list_day") or "")[:10] > day:
        rel.update(dict.fromkeys(OWN_LIST))
    return rel


def _listed(rel: dict) -> bool:
    """Does the holder's own quarterly list give the figure? Where the statement
    is as new as the list it stands with its own, and the list states no count
    (`edge_schema.OWN_LIST`)."""
    return _num(rel.get("own_list_shares")) is not None


def as_listed(owner: dict) -> dict:
    """An owner with the figure of its own quarterly list in the place of the one
    it reported, where there is one, for a sum: a figure, whatever the report had
    said of its own ("Less than 5 %", a count against its percent). 0 for a part
    too small for a percentage: it is known, and next to nothing."""
    rel = owner["relationship"]
    return owner if not _listed(rel) else {**owner, "relationship": {
        **rel, "stake_percent": _num(rel.get("own_list_percent")) or 0.0, "stake_is_upper_bound": None,
        "count_contradicts_percent": None}}


def _held(rel: dict) -> dict | None:
    """The issued shares among a holding's count, as the edge states them:
    {"pct", "shares"}, with the "day" and the "url" of the holder's own list
    where that says it — None where nobody has split the count, and on
    a past date (they are today's knowledge of today's statement). A part too
    small for a percent has "pct" None and its shares."""
    shares = _num(rel.get("held_shares"))
    if shares is None or rel.get("stake_as_of"):
        return None
    by_list = {"day": rel["held_day"], "url": rel.get("held_url")} if rel.get("held_day") else {}
    return {"pct": _num(rel.get("held_percent")), "shares": shares, **by_list}


def _may_count_unissued(rel: dict, v: dict) -> bool:
    """Whether a reading's figure for a holding in force may hold shares still to be
    issued, and nobody says how many: a sum of over 100 % can come from there."""
    return bool(rel.get("counts_unissued") and not rel.get("stale") and not _listed(rel)
                and v["basis"] not in (None, "stated") and not v.get("held"))


def _held_for_sum(rel: dict, v: dict) -> float | None:
    """What a holding with known held shares adds to a reading's sum: the
    held shares over the class, or — where the reading is the share of the
    whole company, those of its other classes with them (`_classes`) — over the
    company's issued shares, without this holder's
    others, which the reading's denominator counts
    (`company_share._not_issued_yet`). 0 for a part too small for a percent: it
    is known, and next to nothing."""
    held = v.get("held")           # only beside a percentage (`views`)
    if not held:
        return None
    if v["basis"] == "company":
        count = _num(rel.get("shares"))
        if not count:
            return None
        beside = sum(c["shares"] for c in v.get("classes", ())[1:] if not c.get("counted"))
        part = v["pct"] * (held["shares"] + beside) / (count + beside)      # of the issued shares and its own others
        return round(part / (1 - (v["pct"] - part) / 100), 4)
    return held["pct"] or 0.0


def is_multi_class(entity: dict | None, relationships: list[dict] = ()) -> bool:
    """Is a percentage of one class of this issuer NOT a share of its votes?
    The node says so: its cover states several classes (`share_classes`, the
    finishing step `company_share.mark_all`), or its own ownership table names
    holders of two or gives votes that are not the percentages
    (`votes_by_class`, `table_pass`; findings item 398). A holding with a
    company-wide share says it too, for a node the step has not marked."""
    return classes_of(entity, relationships)[0]


def classes_of(entity: dict | None, relationships: list[dict] = ()) -> tuple[bool, bool]:
    """What `views` has to know of the issuer: (`is_multi_class`, does its own
    cover count several classes?)."""
    node = entity or {}
    counted = ((_num(node.get("share_classes")) or 0) >= 2
               or any(_num(r.get("company_percent")) is not None for r in relationships))
    return counted or bool(node.get("votes_by_class")), counted


def attach(rel: dict, multi_class: bool, counted: bool = False, group: bool = False) -> dict:
    """Put the two readings on a relationship, in place (`views`). What the edge
    keeps of the company's other classes, one JSON text, they say in full."""
    rel["views"] = views(rel, multi_class, counted, group)
    rel.pop(other_classes.PROP, None)
    return rel


def _read(owner: dict, multi_class: bool) -> dict:
    """An owner's two readings: those on its relationship, else worked out."""
    rel = owner["relationship"]
    return rel.get("views") or views(rel, multi_class, group=is_group(owner))


def _for_sum(owner: dict, view: str, multi_class: bool, counted: bool, mixed: bool, lettered: set[str]) -> dict:
    """One owner as the filed summary reads an owner, with the reading's
    percentage as its stake and the reading's denominator as its class.
    ``lettered``: the titles of the owners whose statements stand that name a
    class by its letter."""
    v = _read(owner, multi_class)[view]
    rel = as_listed(owner)["relationship"]
    pct, title = v["pct"], rel.get("share_class")
    held = _held_for_sum(rel, v)
    if held is not None:
        pct = held                        # shares still to be issued are in nobody's total
    elif pct is None and _listed(rel) and v["basis"]:
        pct = 0.0                         # … and a part too small for a percentage is no unknown (`as_listed`)
    if view == OWNERSHIP:
        if v["basis"] in _OF_THE_COMPANY:
            title = WHOLE_COMPANY
        elif multi_class and (counted or classes_named(title)):
            if mixed and pct is not None:
                # a filed class percentage beside company-wide shares: another
                # denominator, named or not
                title = title or AS_FILED
        elif not any(of_another_class(title, t) for t in lettered):
            # one class of shares, so this is a share of the company too. Two
            # letters among the titles are a class nobody has counted yet. (And
            # where the company's table alone knows of a second: Restaurant
            # Brands' one share with votes, beside the "Common Shares" it counts.)
            title = WHOLE_COMPANY
    else:
        title = ALL_VOTES if pct is not None else title
    return {**owner, "relationship": {**rel, "stake_percent": pct, "share_class": title,
                                      "of_class": "of_class" in v}}


def _count_blocs_once(owners: list[dict], parties: dict[str, set[str]], controlled: dict[str, set[str]],
                      view: str) -> None:
    """Leave what every filing group holds once in a reading's sum (``owners``:
    `_for_sum`'s copies, changed in place). A party of a listed group, and a
    group whose shares another listed group has, get the mark the sum obeys
    (`counted_in`, `ownership_summary._counted_inside` — which still adds a
    holder whose figure is larger than the one it is part of). A party's line
    without a figure is no unknown then, and hides no part of the company: the
    group's line speaks for it.

    Two groups have the same shares when their figure or their count is the same
    and they share a party — the Bio-Rad family's two statements, one per class —
    or when it is one block by arithmetic: Endeavor's group and Silver Lake's
    both vote 63.9 % of TKO, and twice that is more than there is.

    A 13D counts what the companies its parties control hold, so such a company,
    listed itself, is in the group's figure as a party is (``controlled``: each
    owner's controllers, parties among them; `ownership_summary._controls_among`).

    A bloc's figure on a party's own holding, its group not listed, leaves the
    voting sum: nobody says how much of it is the party's.

    A party is known by its node (``parties``: the members of each group), and
    by the number or the name on the group's cover (`member_keys`) where it
    stands twice in the graph. By the cover alone two parties of the Slim
    family were added beside their group, named "Domit Patrick Slim" by EDGAR's
    record: 106.4 % of América Móvil's votes (findings item 399)."""
    from app.scraper.group_members import _member_key, _same_member

    def pct(o):
        return _num(o["relationship"].get("stake_percent"))

    def title(o):
        return o["relationship"].get("share_class")

    def inside(o, group, extent):
        o["relationship"].update(counted_in=group["owner"].get("id"), counted_in_extent=extent)
        if not group["relationship"].get("stale") and not of_another_class(title(o), title(group)):
            # "COM" in a manager's list, "Common Stock" on the group's cover: its shares are the group's.
            # (A dimmed group's line is in no total, and the party's own stands there by itself.)
            o["relationship"]["share_class"] = title(group)

    def nodes(group):
        return parties.get(group["owner"].get("id")) or set()

    def share_a_party(a, b):
        return bool(nodes(a) & nodes(b)) or any(
            _same_member(x, y) for x in a["owner"].get("member_keys") or [] for y in b["owner"].get("member_keys") or [])

    def one_block(a, b):
        count = _num(a["relationship"].get("voting_shares"))
        return ((pct(a) == pct(b) or (count is not None and count == _num(b["relationship"].get("voting_shares"))))
                and (pct(a) + pct(b) > 100 or share_a_party(a, b)))

    # the statements that stand today first: a dimmed group's line is in no total
    groups = sorted((o for o in owners if is_group(o) and pct(o) is not None),
                    key=lambda o: (bool(o["relationship"].get("stale")), -pct(o)))
    for i, g in enumerate(groups):
        same = next((h for h in groups[:i] if one_block(g, h)), None)
        if same is not None:
            inside(g, same, "same_block")
            g["relationship"]["stake_percent"] = pct(same)     # one count: it is by another day's total that the two differ
    for o in owners:
        if is_group(o):
            continue
        who, rel = o.get("owner") or {}, o["relationship"]
        me = _member_key(who.get("name") or who.get("full_name") or "", who.get("sec_cik")) if groups else ""
        group = next((g for g in groups if who.get("id") in nodes(g)
                      or nodes(g) & controlled.get(who.get("id"), set())
                      or any(_same_member(me, k) for k in g["owner"].get("member_keys") or [])), None)
        if group is not None:
            inside(o, group, "full")
        elif view == VOTING and _num(rel.get("voting_power_pct")) is None and _num(rel.get("bloc_percent")) is not None:
            rel["stake_percent"] = None


def is_group(owner: dict) -> bool:
    """A 13D filing group's own node (`VotingGroup`, served with `type`
    "voting_group")."""
    return (owner.get("owner") or {}).get("type") == "voting_group"


def filing_groups(owners: list[dict]) -> list[str]:
    """The ids of the 13D filing groups among the owners: whose parties the readings ask for."""
    return [o["owner"]["id"] for o in owners if is_group(o)]


def as_read(owners: list[dict], view: str, multi_class: bool, parties: dict[str, set[str]] | None = None,
            controlled: dict[str, set[str]] | None = None, counted: bool = True) -> list[dict]:
    """The owners as one reading sees them: copies whose `stake_percent` is
    the reading's percentage and whose `share_class` names its denominator —
    what the filed sum (`_ownership_summary`) and the rebuild kit's over-100
    check add up. ``parties``: the node ids of each filing group's members
    (`ownership_summary.parties_of`); ``controlled``: each owner's controllers
    (`ownership_summary._controls_among`); ``multi_class``, ``counted``: what
    `classes_of` says of the issuer."""
    mixed = (view == OWNERSHIP and multi_class
             and any(_read(o, multi_class)[OWNERSHIP]["basis"] in _OF_THE_COMPANY for o in owners))
    lettered = {r["share_class"] for r in (o["relationship"] for o in owners)
                if not r.get("stale") and not r.get("security_kind") and classes_named(r.get("share_class"))}
    read = [_for_sum(o, view, multi_class, counted, mixed, lettered) for o in owners]
    _count_blocs_once(read, parties or {}, controlled or {}, view)
    return read


def summaries(owners: list[dict], controlled: dict | None, multi_class: bool, summarise,
              parties: dict[str, set[str]] | None = None, counted: bool = True) -> dict:
    """The summary of each reading — `summarise` is the filed sum
    (`_ownership_summary`), run over the owners as that reading sees them."""
    out = {}
    for view in VIEWS:
        s = summarise(as_read(owners, view, multi_class, parties, controlled, counted), controlled)
        if s.get("exceeds_class") in (WHOLE_COMPANY, ALL_VOTES):
            s["exceeds_class"] = None     # the reading's own total, not one security's
        s.pop("by_class", None)
        read = [_read(o, multi_class)[view] for o in owners]
        # how many holders the sum counts with an estimate across a share merger (item 309)
        s["merger_owners"] = sum("merger" in v for v in read)
        # how many holders the sum counts with their held shares, not the filed percentage …
        s["held_owners"] = sum(_held_for_sum(o["relationship"], v) is not None and not o["relationship"].get("stale")
                               for o, v in zip(owners, read))
        # … and how many others may count some that are not issued yet (item 252)
        s["unissued_owners"] = sum(_may_count_unissued(o["relationship"], v) for o, v in zip(owners, read))
        # how many holders have at least what is shown (item 474)
        s["partial_owners"] = sum(bool(v.get("partial")) for v in read)
        out[view] = s
    return out


#: the edges that make one company a group's subsidiary: GLEIF's consolidation
#: parent (RR), a filer's own list of subsidiaries (Exhibit 21 / 20-F 8.1), or
#: a stated majority — never a 13F/13G/Form 4 stake
_SUBSIDIARY_FILINGS = frozenset({"RR", "EX-21", "EX-8.1"})
_CONTROL_TYPES = frozenset({"full", "majority"})

#: A holding that makes its holder the company's controller (findings item 102,
#: the user's definition of 2026-11-11): a parent/subsidiary link — a subsidiary
#: list, GLEIF's relationship record, a full or majority holding — or more than
#: 50 % of the shares or of the votes. BRC holds no stated stake in AB InBev but
#: votes in a bloc of 52.3 % (`bloc_percent`): it controls AB InBev.
CONTROL_THRESHOLD = 50.0
#: … and the fields of an edge that say so
CONTROL_FIELDS = ("source_id", "filing_type", "ownership_type", "stake_percent", "voting_power_pct", "bloc_percent",
                  "own_list_shares", "own_list_percent", "own_list_why")


def controls(edge: dict) -> bool:
    """Whether one OWNS edge (`CONTROL_FIELDS`) makes its holder the controller
    of the company held. The one definition `_controls_among` and the rebuild
    kit's over-100 % check read. A filing group's percentage of its class stands
    for its votes where nobody states them (findings item 378). Where the
    holder's own list gives the figure, the statement says nothing of today's
    shares, and one that has run out nothing of today's votes."""
    listed = _listed(edge)
    if not listed and (edge.get("source_id") == "gleif" or edge.get("filing_type") in _SUBSIDIARY_FILINGS
                       or edge.get("ownership_type") in _CONTROL_TYPES):
        return True
    votes = edge.get("voting_power_pct")
    votes = None if listed and edge.get("own_list_why") else votes if votes is not None else edge.get("bloc_percent")
    return any(isinstance(pct, (int, float)) and pct > CONTROL_THRESHOLD
               for pct in (edge.get("own_list_percent" if listed else "stake_percent"), votes))
