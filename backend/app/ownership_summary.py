"""How the holders of a company add up.

`app.stake_views` gives each holding its two readings, what it owns and what it
votes; here they are summed. Several rows can state the same shares: an owner
seen through another owner, a holder counted in another's row, a filing group
beside its parties, one class inside the whole. Each is counted once, and where
the numbers have no common base there is no total."""
import re
from collections.abc import Iterable

from app import stake_views, voting_groups
from app.accession import accession_of
from app.db.anchors import edges_sql, label_or_entity
from app.db.arcadedb import run_sql
from app.db.edge_filters import _active_clause, _as_of_params, ended, not_ended
from app.share_class import same_security_words, without_par_value
from app.stake_figures import owned_together
from app.stake_views import CONTROL_FIELDS, controls


_FREE_FLOAT_MIN = 0.5    # don't surface a residual smaller than this (rounding noise)
_OVER_100_TOL   = 0.5    # tolerance before flagging disclosed ownership > 100%

#: Words in a class title that describe rather than identify the security.
#: "Common Stock" and "Common Stock, $0.01 par value per share" are one class;
#: "Series A Shares" and "CPOs" are two.
_CLASS_NOISE = re.compile(
    r"(,?\s*(without|with)\s+(a\s+)?(nominal|par)\s+value[^,;]*)"
    r"|(,?\s*((us)?\$|usd|eur)?\s*[\d.]+\s*(par\s+value|per\s+share)[^,;]*)"
    r"|(,?\s*par\s+value[^,;]*)",
    re.IGNORECASE,
)


def _class_key(title: str | None) -> str | None:
    """A class title reduced to its identity, or None when unstated.

    Two filings describing the same security rarely spell it identically —
    "Common Stock" against "Common Stock, par value $0.0001 per share" — so the
    descriptive tail is dropped before comparing. What survives still separates
    genuinely different instruments, which is the point: Grupo Televisa's
    "Series A Shares; Series B Shares; Dividend Preferred Shares" and
    "Certificados de Participacion Ordinarios (CPOs) and Global D Shares" are
    not the same denominator, and adding percentages of both gave the company
    115.9% of itself.
    """
    if not title or not title.strip():
        return None
    key = title.lower()
    key = re.sub(r"\([^)]*\)", " ", key)            # parenthetical glosses: ("A Shares")
    key = re.sub(r",\s*(which|each)\b.*$", "", key)  # trailing prose
    # The par value: this function's own patterns, which cut a tail up to the
    # next comma, then the 13D/G reader's for what they leave (findings item
    # 326) — "no" of "Common Stock, no par value" and "nominal value 25p per
    # share" of a British title stood as a second security of the list, at 22
    # companies on dev with one class in two sums.
    key = re.sub(r"\b(?:without|no)\s+(?:par|nominal)\s+value\b", " ", key)
    key = without_par_value(_CLASS_NOISE.sub("", key))

    def words(text):
        return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())
    # The words for the shares themselves are read as the recalculation reads
    # them (`share_class.same_security_words`): "Common Shares" and "Ordinary
    # Shares" are "Common Stock", "Class A Stock" is "Class A Common Stock".
    # Kept apart, one class's holders stood in two sums at 131 companies on
    # dev, and 44 with one class showed no total at all, as if their
    # percentages had different denominators.
    whole = same_security_words(words(key))
    if _ONE_LETTERED_CLASS.fullmatch(whole):
        return whole                                 # "Common Stock, Class B": one class, not a list of two
    # A title is often a LIST of securities, and two filers list the same ones
    # in different order with different separators. Compare the set of parts,
    # not the sentence: "Series A Shares; Series B Shares" and "Series A Shares
    # ("A Shares"), Series B Shares ("B Shares")" name one denominator.
    parts = re.split(r"[;,]|\band\b", key)
    cleaned = sorted({same_security_words(words(p)) for p in parts} - {""})
    return " | ".join(cleaned) or None


def _voting_groups_of(session, node_id: str, shown, label: str, as_of: str | None = None) -> list[dict]:
    """The filing groups a node is a party to.

    Needed on every profile, not just an entity's: a bloc's members are as often
    people as companies — AB InBev's includes Lemann, Sicupira and Telles — and
    without this their pages could not show the agreement they vote in.

    `label` is the profile's own kind (Entity or Person). The anchor MUST carry
    it: unlabelled, `MATCH (m {id})` scans every vertex — >400 s on the full
    import, and every company profile answered 500 at the timeout because of
    this one query (see app/db/anchors.py).

    The memberships in force (findings item 339): a party a newer statement no
    longer names has left its group, and on ``as_of`` the groups it was a party
    to then are listed (`_active_clause`). ``shown``: what a moderator hid
    (`suppressions.Guard`).
    """
    out = []
    for g in session.run(
            f"""MATCH (m:{label_or_entity(label)} {{id: $id}})-[r:MEMBER_OF]->(g:VotingGroup)
               WHERE {_active_clause("r", as_of)}
               RETURN g""", **_as_of_params(node_id, as_of)):
        node = dict(g["g"])
        if not shown.node(node.get("id")):
            out.append({"group": node, "holds": _group_holdings(session, node["id"], shown)})
    return out


#: What a party's line in its group says of the membership (findings item 339)
_MEMBERSHIP_FIELDS = ("since", "since_basis", "until", "source_date")


def _group_parties(session, group_id: str, hidden: set, as_of: str | None) -> tuple[list[dict], list[dict]]:
    """(members, former members) of a filing group, each `{party, kind,
    membership}` — the parties in force today or on ``as_of``
    (`_active_clause`), by name, and those whose membership had ended by then,
    the last to leave first (findings item 339). A party that joined after
    ``as_of`` is in neither: it was not yet one.

    Two reads, the first with the edges' own as-of rule: what is not in force
    and has ended by the date is former; a group has a few dozen parties."""
    def rows(where: str) -> list[dict]:
        out = []
        for m in session.run(
                f"""MATCH (g:VotingGroup {{id: $id}})<-[r:MEMBER_OF]-(m)
                    WHERE {where}
                    RETURN m, labels(m)[0] AS label, r""", **_as_of_params(group_id, as_of)):
            node, line = dict(m["m"]), dict(m["r"])
            if node.get("id") not in hidden:
                out.append({"party": node, "kind": m["label"].lower(),
                            "membership": {f: line.get(f) for f in _MEMBERSHIP_FIELDS}})
        return out

    members = rows(_active_clause("r", as_of))
    former = rows("r.until IS NOT NULL AND r.until <= $as_of" if as_of else ended("r"))

    def name(x):
        return x["party"].get("name") or x["party"].get("full_name") or ""

    members.sort(key=name)
    former.sort(key=name)
    former.sort(key=lambda x: str(x["membership"]["until"]), reverse=True)
    return members, former


def parties_of(session, group_ids: list[str], as_of: str | None = None) -> dict[str, set[str]]:
    """{group id: the node ids of its parties}, those in force today or on
    ``as_of``: whom a reading counts in their group and not beside it
    (`stake_views._count_blocs_once`)."""
    return {gid: {r.get("id") for r in session.run(
        f"""MATCH (g:VotingGroup {{id: $id}})<-[r:MEMBER_OF]-(m)
            WHERE {_active_clause("r", as_of)}
            RETURN m.id AS id""", **_as_of_params(gid, as_of))} for gid in group_ids}


def with_rosters(owners: list[dict]) -> list[dict]:
    """The owners as the readings count them: each filing group with the
    parties on its cover (`member_keys`), which the group's node as it is shown
    does not carry."""
    rosters = voting_groups.rosters(stake_views.filing_groups(owners))
    return [{**o, "owner": {**o["owner"], "member_keys": rosters[o["owner"]["id"]]}}
            if o["owner"].get("id") in rosters else o for o in owners]


def one_line_per_report(owners: list[dict]) -> list[dict]:
    """The owners of a company with every joint 13D once (findings item 394):
    without the line a party has of its own from the very statement its group's
    line cites. Who files is written by its own scrape as a holder, by the
    company's as a party, and DaVita listed Berkshire's 45 % twice, the second
    time as "Joint filing · Berkshire Hathaway Inc. and 8 affiliates". The holder's
    own page keeps its line.

    Both stay where the parties are holders each for itself who agreed on their
    votes (`VOTING_PACT`: BRC beside AB InBev's nine), and where the group's line
    has no figure: on a day before its newest statement (`figure_on`)."""
    joint = {accession_of(o["relationship"].get("source_url")) for o in owners
             if stake_views.is_group(o) and o["owner"].get("kind") == voting_groups.JOINT_FILING
             and owned_together(o["relationship"])[1] is not None} - {None}
    return [o for o in owners if stake_views.is_group(o) or accession_of(o["relationship"].get("source_url")) not in joint]


def _group_holdings(session, group_id: str, shown) -> list[dict]:
    """What a filing group holds — the company its bloc controls, with the
    edge and the edge's two readings, so the member's page says "votes" only
    of votes (findings item 378). Returned
    with every group a member's profile lists, so the graph can draw the line
    from the group on to the company: Berkshire → its 13D group → DaVita read
    as a dead end until 2026-10-26, the group's edge known only to the group's
    own profile.
    Current edges only, proven shortcuts excepted, as the sections are."""
    out = []
    for rec in session.run(
            f"""MATCH (g:VotingGroup {{id: $id}})-[r:OWNS]->(t:Entity)
               WHERE {not_ended("r")} AND COALESCE(r.shortcut, false) <> true
               RETURN t, r""", id=group_id):
        held = dict(rec["t"])
        if not shown.edge("owns", group_id, held.get("id")):
            rel = dict(rec["r"])
            out.append({"entity": held, "relationship": stake_views.attach(rel, *stake_views.classes_of(held, [rel]), group=True)})
    return out


def _controls_among(ids: list[str], parties: Iterable[str] = ()) -> dict[str, set[str]]:
    """Among the given owners of one company: controlled id → the ids of those
    that control it (`controls`, open edges only). ``parties``: those of the
    filing groups among the owners, who control a company for their group.

    Read from the holdings IN each of them, which are few: an owner may be a
    company, a person or a voting group, and asked for as "any node with one of
    these ids" it took a walk over the whole graph on every company page with
    two owners (findings item 413)."""
    ids = [i for i in dict.fromkeys(ids) if i]
    holders = list(dict.fromkeys([*ids, *(p for p in parties if p)]))
    if not ids or len(holders) < 2:
        return {}
    out: dict[str, set[str]] = {}
    for rec in run_sql(
            f"SELECT @out.id AS a, @in.id AS b, {', '.join(CONTROL_FIELDS)} FROM {edges_sql('OWNS', 'in', where='id IN :ids')} "
            f"WHERE @out.id IN :holders AND {not_ended()} AND (shortcut IS NULL OR shortcut <> true)",
            {"ids": ids, "holders": holders}):
        if rec["a"] and rec["b"] and rec["a"] != rec["b"] and controls(rec):
            out.setdefault(rec["b"], set()).add(rec["a"])
    return out


#: Statements of BENEFICIAL ownership: a 13D or 13G counts the shares of every
#: company the filer controls (Rule 13d-3), so beside the controlled company's
#: own stake it counts those shares again. A subsidiary list or GLEIF's record
#: states a direct holding: Chubb INA International Holdings' 99.998 % of Chubb
#: Insurance Hong Kong and its own subsidiary's 0.002 % are two parts of 100 %.
_BENEFICIAL_FILINGS = frozenset({"13D", "13D/A", "13G", "13G/A"})


def _looked_through(owners: list[dict], controlled: dict[str, set[str]] | None = None) -> set[int]:
    """Which owners hold the company THROUGH another of its owners, so their
    stated percentage is not added (positions in ``owners``):

    - an `indirect` holding beside an owner of the company's own shares with
      a stated stake (findings item 101: Heineken's 100 % of Distribuidora La
      Florida beside 3-101-949828 S.A.'s direct 100 %);
    - an owner whose stake is a statement of beneficial ownership (a 13D or
      13G, `_BENEFICIAL_FILINGS`) and that CONTROLS another owner with a
      stated stake (``controlled``, `_controls_among`; findings item 102):
      BRC's 13D/A on AmBev, 71.9 %, counts the shares AB InBev holds
      (61.73 %), and BRC controls AB InBev by its bloc — 133.6 % summed.
      Two owners controlling each other look through neither.
    - an owner whose shares the issuer's own ownership table counts in
      ANOTHER owner's row (`counted_in`, wholly — `COUNTED_WHOLLY`; the
      table's footnotes as a language model read them, checked against the
      filing: `proxy_footnotes`), beside that owner with a stated stake of the
      same security that is not smaller: Warner Music's Class B read
      99.8 % (Len Blavatnik) + 99.3 % + 33.3 % (two companies he controls).
      A stake larger than the one it is said to be part of contradicts the
      mark and is added. Of owners counted in each other in a ring, the
      largest stays."""
    def stated(o):
        return isinstance(o["relationship"].get("stake_percent"), (int, float))

    def oid(o):
        return (o.get("owner") or {}).get("id")
    direct = any(stated(o) and o["relationship"].get("direct_or_indirect") != "indirect" for o in owners)
    held = {oid(o) for o in owners if stated(o) and oid(o)}
    out: set[int] = set()
    for i, o in enumerate(owners):
        if not stated(o):
            continue
        if direct and o["relationship"].get("direct_or_indirect") == "indirect":
            out.add(i)
            continue
        mine = oid(o)
        if o["relationship"].get("filing_type") not in _BENEFICIAL_FILINGS:
            continue
        if mine and controlled and any(mine in controlled.get(x, ()) and x not in controlled.get(mine, ())
                                       for x in held if x != mine):
            out.add(i)
    return out | _counted_in_another(owners)


#: The extents of a `counted_in` mark a sum may act on (proxy_footnotes.WHOLLY).
COUNTED_WHOLLY = ("full", "same_block")
#: How far a stake may exceed the one it is counted in and still be part of it:
#: the two rows can come from statements of different days.
_COUNTED_IN_TOL = 1.0


def _counted_in_another(owners: list[dict]) -> set[int]:
    """The positions of the owners whose stake is counted in another listed
    owner's (`_looked_through`, third rule)."""
    return set(_counted_inside(owners))


#: A whole title that names one lettered class and nothing else.
_ONE_LETTERED_CLASS = re.compile(r"class ([a-z]|\d+) stock")


def _counted_inside(owners: list[dict]) -> dict[int, int]:
    """position → the position of the owner whose stake counts it, for the
    owners a sum leaves out on a `counted_in` mark. The summary names them
    (`counted_in`), so a reader sees WHICH holder is not added and in whose
    stake it is — the list shows every holder with its own percent, and a
    total lower than their sum explained nothing. An owner nobody gives a
    percent for is among them too: what it has is in the other's."""
    def pct(i):
        return owners[i]["relationship"].get("stake_percent")
    at = {(o.get("owner") or {}).get("id"): i for i, o in enumerate(owners)
          if isinstance(o["relationship"].get("stake_percent"), (int, float)) and (o.get("owner") or {}).get("id")}
    inside: dict[int, int] = {}
    for i, o in enumerate(owners):
        rel = o["relationship"]
        j = at.get(rel.get("counted_in"))
        if (j is None or rel.get("counted_in_extent") not in COUNTED_WHOLLY
                or isinstance(pct(i), (int, float))
                and (_class_key(rel.get("share_class")) != _class_key(owners[j]["relationship"].get("share_class"))
                     or pct(i) > pct(j) + _COUNTED_IN_TOL)):
            continue
        inside[i] = j
    out: dict[int, int] = {}
    for i in inside:
        ring, j = [i], inside[i]
        while j in inside and j not in ring:
            ring.append(j)
            j = inside[j]
        if j == i and i == max(ring, key=lambda k: (pct(k), -k)):
            continue                      # a ring (or a mark on itself): its largest member stays
        out[i] = inside[i]
    return out


def _stale_stake(owner: dict) -> bool:
    """A stated stake no source confirms any more (`stale`, edge_schema.STALE_REASONS)."""
    rel = owner["relationship"]
    return bool(rel.get("stale")) and isinstance(rel.get("stake_percent"), (int, float))


def _ownership_summary(owners: list[dict], controlled: dict[str, set[str]] | None = None) -> dict:
    """Derive a free-float / data-quality summary from an entity's owners.

    `free_float_pct` = 100 − Σ(disclosed stakes), i.e. the widely-held remainder
    (Streubesitz) — but only when EVERY owner has a known stake (an owner with an
    unknown % means we can't tell what's left) and the disclosed total is under
    100%. `exceeds_100` flags aggregation conflicts (overlapping sources/dates)
    rather than silently capping — the company's total, or, when it has several
    securities and so no total, any one security's (`exceeds_pct`,
    `exceeds_class`; findings item 110). Percentages, not sourced — computed on read.

    An `indirect` holding (GLEIF's "ultimate parent", an exhibit's "indirectly
    owned") is held THROUGH somebody else's shares. Beside an owner of the
    company's own shares with a stated stake it is those shares again, so its
    percentage is not added: Heineken N.V.'s 100 % of Distribuidora La Florida
    beside 3-101-949828 S.A.'s direct 100 % made 200 % (findings item 101).
    The owner is still listed, and the remainder is then nobody's to call free
    float — the group may hold it through another company. Where no direct
    owner states a stake, the indirect one is the best figure there is and
    counts (Occidental Chemical: OxyChem's parent unstated, Occidental 100 %).
    An owner that controls another stated owner is looked through the same
    way (``controlled``, findings item 102, `_looked_through`).
    Edges proven redundant (`shortcut`) never reach this list.

    A STALE holding with a stated stake is not added either (findings item
    171; the user, 2026-11-29): `stale` says no source confirms it any more —
    a last 13D/G older than the form's restatement window, a 13F that no
    longer lists the position, a final report at 5 % or less — not that it
    was sold, and not that it still stands. Its percent is the last one
    stated, of a day long past: Dick's Sporting Goods added Wells Fargo's
    4.87 % of 2013 and seven more to 89.4 % of current statements and read
    114.4 %; Wolfspeed 98.0 % read 106.5 %. The owner stays listed, dimmed
    (`stale_owners` counts them, `stale_pct` is what they last stated). The
    FREE FLOAT is the other way round — what is left after every holder we
    know of, confirmed or not: the stale ones may still be there, so it is
    computed over all of them, as before (a lapsed LEI record's 95.7 %
    parent does not turn into 100 % free float). A stale owner looks nobody
    through and is not what another is counted in: the rules above run over
    the holdings that stand.
    """
    # A percentage of another security — one fund of an umbrella trust, a
    # preferred issue, a note series (`security_kind`, findings item 239) — is
    # no share of the company: such a holder is listed with what it holds and
    # is in no figure here, the free float included. Wells Fargo's 76.84 % of
    # Nuveen Municipal High Income's preferred shares says nothing about who
    # owns the fund.
    other = sum(1 for o in owners if o["relationship"].get("security_kind"))
    owners = [o for o in owners if not o["relationship"].get("security_kind")]
    # A statement whose count and percent cannot both be true
    # (`count_contradicts_percent`, findings item 289) states no figure to
    # build on: 'Link Co' filed 1 share of Kraft Heinz as 10 %. The holder is
    # listed with what it filed and a hint, and is in no figure here either —
    # not in the free float, which a slip of the pen does not shrink.
    contradicted = sum(1 for o in owners if o["relationship"].get("count_contradicts_percent"))
    owners = [o for o in owners if not o["relationship"].get("count_contradicts_percent")]
    stale = [o["relationship"]["stake_percent"] for o in owners if _stale_stake(o)]
    # A stake stated as a ceiling — "Less than 5 %" (`stake_is_upper_bound`,
    # findings item 291) — is no figure to add: the holder is listed with its
    # "< 5 %" and is in no sum. Like a stale holder it may still be there, so
    # the free float is computed over it too, at its ceiling.
    bound = [o for o in owners if _upper_bound_stake(o) and not _stale_stake(o)]
    if not stale and not bound:
        return {**_sum_owners(owners, controlled), "stale_owners": 0, "stale_pct": 0.0,
                "other_security_owners": other, "upper_bound_owners": 0,
                "contradicted_owners": contradicted}
    standing = _sum_owners([o for o in owners if not _stale_stake(o) and not _upper_bound_stake(o)], controlled)
    return {**standing, "free_float_pct": _sum_owners(owners, controlled)["free_float_pct"],
            "stale_owners": len(stale), "stale_pct": round(sum(stale), 4),
            "other_security_owners": other, "upper_bound_owners": len(bound),
            "contradicted_owners": contradicted}


def _upper_bound_stake(owner: dict) -> bool:
    """A holding whose percent the statement gives as a ceiling (item 291)."""
    rel = owner["relationship"]
    return bool(rel.get("stake_is_upper_bound")) and isinstance(rel.get("stake_percent"), (int, float))


def _summary_with_views(owners: list[dict], controlled: dict[str, set[str]] | None, multi_class: bool,
                        parties: dict[str, set[str]] | None = None, counted: bool = True) -> dict:
    """The filed summary, and under `views` the same summary of each reading
    the switch offers — ownership and voting power (`app.stake_views`). The
    top level stays what the filings add up to, a holder's own list among them:
    every client before the switch reads it, and the readings say where they differ. ``parties``: who
    is in each filing group among the owners (`parties_of`); ``counted``: does
    the issuer's own cover count several classes (`stake_views.classes_of`)?
    The readings add up the lines the page lists (`one_line_per_report`)."""
    return {**_ownership_summary([stake_views.as_listed(o) for o in owners], controlled),
            "views": stake_views.summaries(one_line_per_report(owners), controlled, multi_class, _ownership_summary, parties, counted)}


def _sum_owners(owners: list[dict], controlled: dict[str, set[str]] | None = None) -> dict:
    """`_ownership_summary` over the owners given, whatever their `stale` mark."""
    through, inside = _looked_through(owners, controlled), _counted_inside(owners)
    # who is counted wholly in another's line holds nothing beside it
    looked_through = sum(i not in inside for i in through)

    def oid(i):
        return (owners[i].get("owner") or {}).get("id")
    counted_in = sorted(({"owner": oid(i), "in": oid(j)} for i, j in inside.items()),
                        key=lambda c: (c["in"], c["owner"]))
    owners = [o for i, o in enumerate(owners) if i not in through]
    known = [o["relationship"].get("stake_percent") for o in owners
             if isinstance(o["relationship"].get("stake_percent"), (int, float))]
    unknown_owners = sum(
        1 for o in owners
        if not isinstance(o["relationship"].get("stake_percent"), (int, float))
    )

    # Group the stakes by the security they are percentages OF. A percentage is
    # only addable to another when both share a denominator, and a company with
    # several share classes has several denominators.
    by_class: dict = {}
    for o in owners:
        rel = o["relationship"]
        pct = rel.get("stake_percent")
        if not isinstance(pct, (int, float)):
            continue
        key = _class_key(rel.get("share_class"))
        bucket = by_class.setdefault(key, {"title": rel.get("share_class"),
                                           "disclosed_pct": 0.0, "owners": 0})
        bucket["disclosed_pct"] += pct
        bucket["owners"] += 1
    for b in by_class.values():
        b["disclosed_pct"] = round(b["disclosed_pct"], 4)

    # Filings that name their class and disagree about it. Unnamed ones (every
    # pre-2024 filing) can't contradict anybody, so they don't trigger this.
    named = {k for k in by_class if k is not None}
    multi_class = len(named) > 1

    # One class alone, and the company has others (`of_class`, set by the
    # ownership reading): 24.3 % of Grifols' Class B leaves 75.7 % of that
    # class, and read as "free float 75.7 %" (findings item 330).
    one_class = not multi_class and any(o["relationship"].get("of_class") for o in owners)

    disclosed = round(sum(known), 4) if known else None
    if multi_class or one_class:
        # No single number is true here: the parts are measured against
        # different wholes. Saying nothing beats saying 115.9%.
        disclosed = None
    exceeds = disclosed is not None and disclosed > 100.0 + _OVER_100_TOL
    exceeds_pct, exceeds_class = (disclosed, None) if exceeds else (None, None)
    if not exceeds:
        # One security's stakes over 100 % are a conflict whether or not the
        # company has other securities: with several, there is no total, and
        # the check never looked at the parts — Symbotic's Class A summed
        # 133 % over 14 owners on dev and was not flagged (findings item 110).
        over = max((b for b in by_class.values() if b["disclosed_pct"] > 100.0 + _OVER_100_TOL),
                   key=lambda b: b["disclosed_pct"], default=None)
        if over is not None:
            exceeds, exceeds_pct, exceeds_class = True, over["disclosed_pct"], over["title"]
    free_float = None
    if disclosed is not None and unknown_owners == 0 and not looked_through and not exceeds:
        residual = round(100.0 - disclosed, 4)
        if residual >= _FREE_FLOAT_MIN:
            free_float = residual
    return {
        "disclosed_pct": disclosed,
        "free_float_pct": free_float,
        "unknown_owners": unknown_owners,
        "exceeds_100": exceeds,
        # the sum that passed 100 %, and the security it is of (None for the
        # company's total) — the warning's figure when there is no total
        "exceeds_pct": exceeds_pct,
        "exceeds_class": exceeds_class,
        "multi_class": multi_class,
        "one_class": one_class,
        # The owners left out of the sums on a `counted_in` mark, each with the
        # owner whose stake counts its shares — so the panel can say it on
        # the row. Ids, not positions: the list is cut and sorted on the way.
        "counted_in": counted_in,
        # Per-security totals, largest first; the unnamed bucket last.
        "by_class": sorted(
            ({"share_class": b["title"], **{k: v for k, v in b.items() if k != "title"}}
             for b in by_class.values()),
            key=lambda b: (b["share_class"] is None, -b["disclosed_pct"]),
        ),
    }
