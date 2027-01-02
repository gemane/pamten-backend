"""Snapshot of the dev database for the before/after comparison of a rebuild.
Usage: snapshot.py <out.json>   (read-only)

`take(q, cy)` builds the snapshot from a SQL and a Cypher runner, so a test can
hand it fakes; `main()` runs it against the dev database, and keeps every record
beside it (`records.py`)."""
import collections
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # the kit folder's own modules
import calls_by_step  # noqa: E402
import contradictions  # noqa: E402
import records  # noqa: E402

BACKEND = "/home/administrator/github/pamten-backend/backend"


def take(q, cy) -> dict:
    snap = {}
    types = [t["name"] for t in q("SELECT name, type FROM schema:types")]
    snap["counts"] = {}
    for t in sorted(types):
        try: snap["counts"][t] = q(f"SELECT count(*) AS n FROM {t}")[0]["n"]
        except Exception as e: snap["counts"][t] = str(e)[:60]
    def by(sql, *keys):
        return {"|".join(str(r.get(k)) for k in keys): r["n"] for r in q(sql)}
    snap["owns_by_source"] = by("SELECT source_id AS s, count(*) AS n FROM OWNS GROUP BY source_id", "s")
    snap["owns_active"] = q("SELECT count(*) AS n FROM OWNS WHERE until IS NULL")[0]["n"]
    snap["owns_by_filing"] = by("SELECT filing_type AS f, count(*) AS n FROM OWNS GROUP BY filing_type", "f")
    snap["owns_until_reason"] = by("SELECT until_reason AS r, count(*) AS n FROM OWNS GROUP BY until_reason", "r")
    snap["owns_read_from"] = by("SELECT read_from AS r, count(*) AS n FROM OWNS GROUP BY read_from", "r")
    # … and what a language model found in an ownership table (`second_reader`): the holdings, and the claims,
    # which alone say it of the votes of a holder with a 13D/G of its own; and the seats whose end one read in
    # an 8-K (`departure_reader`)
    snap["read_by_model"] = {what: q(f"SELECT count(*) AS n FROM {what} WHERE read_by_model IS NOT NULL")[0]["n"] for what in ("OWNS", "Claim")}
    snap["read_by_model"]["seats ended"] = q("SELECT count(*) AS n FROM Claim WHERE until_read_by_model IS NOT NULL")[0]["n"]
    snap["owns_shortcut"] = by("SELECT shortcut AS r, count(*) AS n FROM OWNS GROUP BY shortcut", "r")
    snap["owns_stale"] = by("SELECT stale AS r, count(*) AS n FROM OWNS GROUP BY stale", "r")
    # holdings stored as a share of the whole company (findings item 176), those that are "at least" that, for a
    # class nobody says anything of, and those whose holder's own list says what it has of it (item 474), or another
    # 13D/G of its own (item 375)
    snap["owns_company_share"] = {what: q(f"SELECT count(*) AS n FROM OWNS WHERE {where}")[0]["n"] for what, where in (
        ("set", "company_percent IS NOT NULL"), ("at least", "company_partial = true"), ("other class", "other_classes IS NOT NULL"),
        ("other class by a second 13D/G", "other_classes LIKE '%\"form\"%'"))}
    # the holdings given an estimate across a share merger — a holder of both companies (findings item 309)
    snap["merger_estimates"] = sorted(
        [r.get("holder"), r.get("issuer"), r.get("now"), r.get("estimate"), r.get("target"), r.get("target_pct"), r.get("day")]
        for r in cy("MATCH (h)-[m:OWNS]->(e:Entity) WHERE m.merger_percent IS NOT NULL "
                    "RETURN coalesce(h.name, h.full_name) AS holder, e.name AS issuer, m.stake_percent AS now, "
                    "m.merger_percent AS estimate, m.merger_target_name AS target, m.merger_target_percent AS target_pct, "
                    "m.merger_day AS day"))
    # the deals a company reported as completed where its share total rose by a tenth (findings item 257)
    snap["sec_deals"] = sorted([r.get("name"), d] for r in q("SELECT name, sec_deals FROM Entity WHERE sec_deals IS NOT NULL")
                               for d in r.get("sec_deals") or [])
    # holdings whose percentage is of another security than the company's shares (findings item 239)
    snap["owns_security_kind"] = by("SELECT security_kind AS r, count(*) AS n FROM OWNS GROUP BY security_kind", "r")
    # holdings whose percent the statement gives as a ceiling, "Less than 5 %" (findings item 291)
    snap["owns_upper_bound"] = {"set": q("SELECT count(*) AS n FROM OWNS WHERE stake_is_upper_bound = true")[0]["n"]}
    # holdings whose statement has run out and whose holder's own quarterly list names them (`own_lists`): all of
    # them, those with a figure of the list, and those of a list known to leave some of the shares out. And those
    # whose statement is in force, which a list of a later day gives its figure (findings item 493)
    snap["owns_own_list"] = {what: q(f"SELECT count(*) AS n FROM OWNS WHERE {where}")[0]["n"] for what, where in (
        ("named", "own_list_why IS NOT NULL"), ("with a figure", "own_list_why IS NOT NULL AND own_list_shares IS NOT NULL"),
        ("at least", "own_list_partial = true"), ("beside one in force", "own_list_day IS NOT NULL AND own_list_why IS NULL"))}
    # holdings in force whose count may hold shares still to be issued (findings item 252): all of them, and those
    # where the statement itself or the holder's own list says how many are issued
    snap["owns_counts_unissued"] = {what: q(f"SELECT count(*) AS n FROM OWNS WHERE until IS NULL AND counts_unissued = true{also}")[0]["n"]
                                    for what, also in (("set", ""), ("issued by the statement", " AND held_shares IS NOT NULL AND held_day IS NULL"),
                                                       ("issued by a list", " AND held_day IS NOT NULL"))}
    # holdings whose count and percent cannot both be true, by the issuer's own count (findings item 289)
    snap["owns_count_contradicts"] = {"set": q("SELECT count(*) AS n FROM OWNS WHERE count_contradicts_percent = true")[0]["n"]}
    snap["role_by_source"] = by("SELECT source_id AS s, count(*) AS n FROM HAS_ROLE GROUP BY source_id", "s")
    snap["role_until_reason"] = by("SELECT until_reason AS r, count(*) AS n FROM HAS_ROLE GROUP BY until_reason", "r")
    snap["claims_by_source_kind"] = by("SELECT source_id AS s, kind AS k, count(*) AS n FROM Claim GROUP BY source_id, kind", "s", "k")
    snap["claims_owns_by_filing"] = by("SELECT filing_type AS f, count(*) AS n FROM Claim WHERE kind = 'owns' GROUP BY filing_type", "f")
    snap["entity_by_source"] = by("SELECT source_id AS s, count(*) AS n FROM Entity GROUP BY source_id", "s")
    snap["entity_by_type"] = by("SELECT type AS s, count(*) AS n FROM Entity GROUP BY type", "s")
    snap["person_by_source"] = by("SELECT source_id AS s, count(*) AS n FROM Person GROUP BY source_id", "s")
    snap["entity_with"] = {k: q(f"SELECT count(*) AS n FROM Entity WHERE {k} IS NOT NULL")[0]["n"] for k in (
        "lei_id", "sec_cik", "wikidata_id", "companies_house_id", "register_id", "country", "countries",
        "hq_country", "hq_city", "hq_lat", "reg_lat", "dissolved_on", "nace_code", "incorporated_on",
        "founded", "created_at", "logo_url")}
    snap["person_with"] = {k: q(f"SELECT count(*) AS n FROM Person WHERE {k} IS NOT NULL")[0]["n"] for k in (
        "wikidata_id", "sec_cik", "nationalities", "image_url", "death_date", "created_at")}
    snap["ids_by_prefix"] = {}
    for label in ("Entity", "Person"):
        c = {}
        for r in q(f"SELECT id FROM {label}"):
            i = r["id"]; p = i.split(":")[0] + ":" if ":" in i else ("uuid" if len(i) == 36 and i.count("-") == 4 else "other")
            c[p] = c.get(p, 0) + 1
        snap["ids_by_prefix"][label] = c
    snap["uuid_with_hard_id"] = {label: q(f"SELECT count(*) AS n FROM {label} WHERE id NOT LIKE '%:%' AND (wikidata_id IS NOT NULL OR sec_cik IS NOT NULL{' OR lei_id IS NOT NULL' if label == 'Entity' else ''})")[0]["n"] for label in ("Entity", "Person")}
    snap["dissolved_open_edges"] = cy("MATCH (e:Entity)-[r]-() WHERE e.dissolved_on IS NOT NULL AND r.until IS NULL AND (type(r) = 'OWNS' OR type(r) = 'HAS_ROLE') RETURN e.name AS name, count(r) AS n")
    snap["sec_entities"] = sorted(r["name"] for r in q("SELECT name FROM Entity WHERE sec_cik IS NOT NULL"))
    snap["wikidata_entities"] = sorted(r["name"] for r in q("SELECT name FROM Entity WHERE wikidata_id IS NOT NULL"))
    snap["lei_and_cik"] = sorted(f"{r['name']} {r['id']}" for r in q("SELECT name, id FROM Entity WHERE lei_id IS NOT NULL AND sec_cik IS NOT NULL"))
    snap["unilever"] = q("SELECT id, name, country, countries, lei_id, sec_cik FROM Entity WHERE name_normalized LIKE '%unilever%'")
    snap["runs_by_source"] = by("SELECT source AS s, count(*) AS n FROM ScrapeRun GROUP BY source", "s")
    snap["runs"] = q("SELECT source, target, status, started_at, total, reason FROM ScrapeRun ORDER BY started_at")
    # calls to each outside source and the bucket since the database was created,
    # i.e. this rebuild's from step 1 on ({source: {kind: n}}, app/source_calls.py)
    calls: dict = {}
    for r in q("SELECT source, kind, sum(count) AS n FROM SourceCall GROUP BY source, kind"):
        calls.setdefault(r["source"], {})[r["kind"]] = int(r.get("n") or 0)
    snap["source_calls"] = dict(sorted(calls.items()))
    # … and what was asked of a source ({source: {request type: n}}, every kind
    # together; findings item 135: EDGAR's calls were one number per rebuild)
    types: dict = {}
    for r in q("SELECT source, what, sum(count) AS n FROM SourceCall GROUP BY source, what"):
        if r.get("what"):
            types.setdefault(r["source"], {})[r["what"]] = int(r.get("n") or 0)
    snap["source_call_types"] = dict(sorted(types.items()))
    # Per-node ids and names (2026-10-28): a count drop (Person −33) could not be
    # traced to WHO went missing; with these the diff names them.
    snap["entities"] = sorted(([r["id"], r.get("name"), r.get("source_id"), r.get("sec_cik"), r.get("lei_id"), r.get("wikidata_id")]
                               for r in q("SELECT id, name, source_id, sec_cik, lei_id, wikidata_id FROM Entity")), key=lambda x: x[0])
    snap["persons"] = sorted(([r["id"], r.get("full_name"), r.get("source_id"), r.get("sec_cik"), r.get("wikidata_id")]
                              for r in q("SELECT id, full_name, source_id, sec_cik, wikidata_id FROM Person")), key=lambda x: x[0])
    # Who was joined with whom, and why (findings item 359): the merge log goes with
    # the database at the next rebuild, so a verify could count the merges and name
    # none — while the rewrite of how persons are joined (item 276) was to be checked
    # by exactly that. [kind, kept name, folded name, reason, the filing that proves
    # it, both ids as they were then]; a merge undone by hand is no merge.
    snap["merges"] = sorted(([r.get("kind") or "person", r.get("keep_name"), r.get("dup_name"), r.get("reason"),
                              r.get("evidence_url"), r.get("keep_id"), r.get("dup_id")] for r in q(
        "SELECT kind, keep_name, dup_name, reason, evidence_url, keep_id, dup_id FROM MergeLog WHERE undone_at IS NULL")),
        key=lambda x: [str(v) for v in x])
    # Every OWNS edge (2026-10-29b): the GLEIF +102 of the last rebuild could only
    # be reconstructed, not diffed edge by edge. Cypher, since SQL in.id/out.id read 0 rows.
    # With its filing type (findings item 51): a 13F holder that comes and goes is the
    # relevance sample's boundary moving, which the diff can only tell from a lost
    # edge when it sees what wrote the edge. Older snapshots carry four fields.
    snap["owns_edges"] = sorted(([r["a"], r["b"], r.get("s"), r.get("u"), r.get("f")] for r in cy(
        "MATCH (a)-[r:OWNS]->(b) RETURN a.id AS a, b.id AS b, r.source_id AS s, r.until AS u, r.filing_type AS f")),
        key=lambda x: [str(v) for v in x])
    # The 13D filing groups (findings item 56): a VotingGroup owns the bloc's
    # OWNS edge under a uuid minted anew by every rebuild, and it is neither an
    # Entity nor a Person, so the diff had no name for it — 37 edges "gone" and
    # 37 "new" at every verify. Its identity is the issuer plus the roster (the
    # writer matches groups by roster overlap; one issuer can carry several
    # blocs — 24 distinct name keys for 37 groups on dev), so the members go in.
    # The roster is the memberships in force: a party a newer statement no
    # longer names keeps its line, ended (`until`, findings item 339), and goes
    # into a fifth field, [name, until] — older snapshots carry four.
    lines = collections.defaultdict(list)
    parties = collections.defaultdict(set)
    for r in cy("MATCH (m)-[r:MEMBER_OF]->(g:VotingGroup) "
                "RETURN g.id AS id, m.id AS node, coalesce(m.name, m.full_name) AS member, r.until AS until"):
        lines[r["id"]].append((r.get("member"), r.get("until")))
        if not r.get("until"):
            parties[r["id"]].add(r.get("node"))
    snap["voting_groups"] = sorted(([r["id"], r.get("name"), r.get("nn"),
                                     sorted(m for m, u in lines[r["id"]] if m and not u),
                                     sorted([m, str(u)[:10]] for m, u in lines[r["id"]] if m and u)]
                                    for r in cy("MATCH (g:VotingGroup) "
                                                "RETURN g.id AS id, g.name AS name, g.name_normalized AS nn")),
                                   key=lambda x: x[0])
    # Every StakeHistory row (findings item 202): the 12-03 verify had only the
    # count (222 -> 207) and could not say whose rows went. [holder, issuer,
    # as_of, percent, previous percent, filing type, recalculated], ids as the
    # edges carry them. The last says a 13D/G stake re-divided by a newer total
    # of the class (findings item 213) — a number the holder did not file.
    snap["stake_history"] = sorted(([r["from_id"], r["to_id"], str(r.get("as_of") or "")[:10], r.get("stake_percent"),
                                     r.get("previous_percent"), r.get("filing_type"), bool(r.get("restated"))] for r in q(
        "SELECT from_id, to_id, as_of, stake_percent, previous_percent, filing_type, restated FROM StakeHistory")),
        key=lambda x: [str(v) for v in x])
    # Every SUCCEEDED_BY edge (findings item 89): the 11-08b verify had only the
    # count (43 of an expected 86) and had to read dev for the list.
    snap["succeeded_by"] = sorted(([r["a"], r["b"], r.get("s")] for r in cy(
        "MATCH (a)-[r:SUCCEEDED_BY]->(b) RETURN a.id AS a, b.id AS b, r.source_id AS s")),
        key=lambda x: [str(v) for v in x])
    # The two whole-graph checks (findings item 97): companies whose disclosed
    # stakes add up over 100 % and ownership cycles. Neither was looked at
    # after a rebuild; a one-off check on 2026-11-10 found 6 and 3 (items
    # 93/94/98–101). Both read the live, drawn edges the panel reads.
    live = cy("MATCH (a)-[o:OWNS]->(b) WHERE o.until IS NULL AND COALESCE(o.shortcut, false) <> true "
              "RETURN a.id AS a, b.id AS b, coalesce(a.name, a.full_name) AS an, b.name AS bn, "
              "o.stake_percent AS p, o.share_class AS c, o.filing_type AS f, o.stale AS st, "
              "o.direct_or_indirect AS d, o.source_id AS s, o.ownership_type AS ot, o.voting_power_pct AS v, "
              # the holding as a share of the whole company, where the issuer has several classes (item 176)
              "o.company_percent AS cp, "
              # an estimate across a share merger: what the ownership reading shows and adds (item 309)
              "o.merger_percent AS mp, "
              # the issued shares among a 13D/G's count: what the sum takes (item 253, option B)
              "o.held_shares AS hs, o.held_percent AS hp, o.shares AS sh, "
              # … and what the holder has of the other classes by its own list (item 474) or a second statement (item 375)
              "o.other_classes AS oc, "
              # the figure of the holder's own list, in the place of a report too old for today or only older than it
              "o.own_list_shares AS ols, o.own_list_percent AS olp, o.own_list_why AS olw, "
              # a percentage of a fund series, a preferred issue or a note series: in no sum (item 239)
              "o.security_kind AS sk, "
              # a percent stated as a ceiling, "Less than 5 %": in no sum (item 291)
              "o.stake_is_upper_bound AS ub, "
              # a count its own percent contradicts: in no sum (item 289)
              "o.count_contradicts_percent AS ccp, "
              # a holder the issuer's table counts in another's row (the footnote reader)
              "o.counted_in AS ci, o.counted_in_extent AS cx, o.counted_in_basis AS cb, "
              # what a filing group reports of its class, who its parties are, and whether the
              # company has several classes, or its own table says that a percentage of one is
              # no share of the votes (items 378, 398 and 489)
              "o.bloc_percent AS bp, labels(a)[0] AS al, a.sec_cik AS ac, a.member_keys AS mk, "
              "b.share_classes AS sc, b.votes_by_class AS vc, "
              # the group's count, its statement and its kind: a joint filing is one line (item 394)
              "o.voting_shares AS vs, o.source_url AS su, a.kind AS kd")
    snap["over_100"] = over_100(live, parties=parties)
    # … and in the reading of the votes, which nobody looked at: Bio-Rad's 115 %, TKO's 133 %
    # and Symbotic's 126 % were found by hand (findings item 378)
    snap["over_100_votes"] = over_100(live, "voting", parties)
    # the holders an issuer's table counts in another's row: [owner, issuer, the other
    # owner, extent, basis] — set by the table pass from the footnote answers in the bucket
    snap["counted_in"] = sorted([r["a"], r["b"], r["ci"], r.get("cx"), r.get("cb")] for r in live if r.get("ci"))
    snap["cycles"] = cycles(live)
    snap["users"] = [r["email"] for r in q("SELECT email FROM User")]
    snap["timings"] = timings()
    # the calls each step made to the outside sources ([[step, source[/type], n]],
    # `calls_by_step.py`, findings item 135); [] for a snapshot taken by hand
    snap["calls_by_step"] = calls_by_step.read(os.path.join(os.path.dirname(os.path.abspath(__file__)), "calls.tsv"))
    return snap


def timings(path: str | None = None) -> list:
    """[[step, seconds], …] from the kit folder's timings.tsv — rebuild.sh's steps
    and the replay's phases (each run-all phase also per source); [] when there
    is none (a `before.json` taken by hand)."""
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "timings.tsv")
    try:
        lines = open(path).read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        label, _, secs = line.rpartition("\t")
        if label and secs.strip().isdigit():
            out.append([label, int(secs)])
    return out


def over_100(rows: list, view: str = "ownership", parties: dict | None = None) -> list:
    """[issuer id, name, disclosed %, [[owner id, name, %, filing type, stale]…]]
    for every company the panel flags `exceeds_100`: the app's own summary over
    the owners the profile lists — self-loops dropped, one row per owner (its
    highest stake). Pins and suppressions are not applied (a manual layer).

    As the panel's OWNERSHIP reading adds them up (`app.stake_views`, findings
    item 176): a holding with a share of the whole company counts with that,
    not with its filed percentage of one class — until 2026-12-03 the filed
    ones were added, and four companies stood here for that alone.
    ``view`` "voting": as its VOTING POWER reading does (findings item 378).
    ``parties``: the node ids of each filing group's members (item 399), who
    are counted in their group in both (item 394)."""
    from app import stake_views
    from app.ownership_summary import _looked_through, _ownership_summary, one_line_per_report
    from app.stake_views import controls
    parties = parties or {}
    by: dict = {}
    controlled: dict = {}            # controlled id → its controllers (findings item 102)
    for r in rows:
        if r["a"] == r["b"]:
            continue
        cur = by.setdefault(r["b"], {}).get(r["a"])
        if cur is None or (r.get("p") or -1) > (cur.get("p") or -1):
            by[r["b"]][r["a"]] = r
        if controls({"source_id": r.get("s"), "filing_type": r.get("f"), "ownership_type": r.get("ot"),
                     "stake_percent": r.get("p"), "voting_power_pct": r.get("v"), "bloc_percent": r.get("bp"),
                     "own_list_shares": r.get("ols"), "own_list_percent": r.get("olp"), "own_list_why": r.get("olw")}):
            controlled.setdefault(r["b"], set()).add(r["a"])
    out = []
    for issuer, owners in by.items():
        rel = [{"row": o,
                "owner": {"id": o["a"], "name": o.get("an"), "sec_cik": o.get("ac"), "member_keys": o.get("mk"),
                          "type": "voting_group" if o.get("al") == "VotingGroup" else None, "kind": o.get("kd")},
                "relationship": {"stake_percent": o.get("p"), "share_class": o.get("c"),
                                 "voting_power_pct": o.get("v"), "bloc_percent": o.get("bp"),
                                 # an indirect holding beside a direct owner (item 101) and
                                 # an owner controlling another owner (item 102) are not added
                                 "direct_or_indirect": o.get("d"), "filing_type": o.get("f"),
                                 # … and one the issuer's table counts in another owner's row
                                 "counted_in": o.get("ci"), "counted_in_extent": o.get("cx"),
                                 # a stale holding is listed, not added (item 171)
                                 "stale": o.get("st"), "company_percent": o.get("cp"),
                                 "merger_percent": o.get("mp"),
                                 "held_shares": o.get("hs"), "held_percent": o.get("hp"), "shares": o.get("sh"),
                                 "other_classes": o.get("oc"),
                                 "own_list_shares": o.get("ols"), "own_list_percent": o.get("olp"), "own_list_why": o.get("olw"),
                                 "voting_shares": o.get("vs"), "source_url": o.get("su"),
                                 "security_kind": o.get("sk"), "stake_is_upper_bound": o.get("ub"),
                                 "count_contradicts_percent": o.get("ccp")}}
               for o in owners.values()]
        one = next(iter(owners.values()))
        classes = {"share_classes": one.get("sc"), "votes_by_class": one.get("vc")}
        multi_class, counted = stake_views.classes_of(classes, [r["relationship"] for r in rel])
        for r in rel:
            stake_views.attach(r["relationship"], multi_class, counted, group=stake_views.is_group(r))
        holders = set(owners).union(*(parties.get(g, ()) for g in stake_views.filing_groups(rel)))
        among = {k: v & holders for k, v in controlled.items() if k in owners}
        rel = stake_views.as_read(one_line_per_report(rel), view, multi_class, parties, among, counted)
        listed = [{**r["row"], "p": r["relationship"]["stake_percent"],        # … and what is said of that figure
                   "ub": r["relationship"].get("stake_is_upper_bound"), "ccp": r["relationship"].get("count_contradicts_percent")}
                  for r in rel]
        summary = _ownership_summary(rel, among)
        if summary.get("exceeds_100"):
            # as the summary does: the stale holdings out first, the rules over what stands
            standing = [i for i, o in enumerate(listed)
                        if not o.get("sk") and not o.get("ub") and not o.get("ccp")
                        and not (o.get("st") and isinstance(o.get("p"), (int, float)))]
            through = _looked_through([rel[i] for i in standing], among)
            added = [listed[i] for k, i in enumerate(standing) if k not in through]
            rows_ = sorted(([o["a"], o.get("an"), o["p"], o.get("f"), bool(o.get("st"))]
                            for o in added if isinstance(o.get("p"), (int, float))),
                           key=lambda x: (-x[2], x[0]))
            name = next(iter(owners.values())).get("bn")
            out.append([issuer, name, round(sum(x[2] for x in rows_), 2), rows_])
    return sorted(out, key=lambda x: x[0])


def cycles(rows: list) -> list:
    """Every ownership cycle as its sorted member ids: the strongly connected
    components of more than one node, and each self-loop on its own. Tarjan,
    iterative (the live graph is ~12k edges; recursion would hit the limit)."""
    succ: dict = {}
    loops = set()
    for r in rows:
        if r["a"] == r["b"]:
            loops.add(r["a"])
        succ.setdefault(r["a"], set()).add(r["b"])
        succ.setdefault(r["b"], set())
    index, low, on, stack, comps, n = {}, {}, set(), [], [], 0
    for root in sorted(succ):
        if root in index:
            continue
        work = [(root, iter(sorted(succ[root])))]
        index[root] = low[root] = n; n += 1; stack.append(root); on.add(root)
        while work:
            v, it = work[-1]
            w = next(it, None)
            if w is not None:
                if w not in index:
                    index[w] = low[w] = n; n += 1; stack.append(w); on.add(w)
                    work.append((w, iter(sorted(succ[w]))))
                elif w in on:
                    low[v] = min(low[v], index[w])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    x = stack.pop(); on.discard(x); comp.append(x)
                    if x == v:
                        break
                if len(comp) > 1:
                    comps.append(sorted(comp))
    comps += [[x] for x in loops]
    return sorted(comps)


def main() -> None:
    out = sys.argv[1]
    os.chdir(BACKEND); sys.path.insert(0, ".")
    from dotenv import load_dotenv; load_dotenv(".env")
    from app.db.arcadedb import run_sql as q, run_query as cy
    snap = take(q, cy)
    json.dump(snap, open(out, "w"), indent=1, default=str)
    print("snapshot:", out, "| entities", snap["counts"].get("Entity"), "| persons", snap["counts"].get("Person"),
          "| OWNS", snap["counts"].get("OWNS"), "| claims", snap["counts"].get("Claim"), "| runs", len(snap["runs"]))
    # step 8 prints the checks in full: each one is a finding or a known case
    for title, field in (("over 100 %", "over_100"), ("over 100 % of the votes", "over_100_votes")):
        print(f"{title}: {len(snap[field])}")
        for issuer, name, total, owners in snap[field]:
            print(f"  {total:7.2f}  {name}  {issuer}")
            for oid, oname, pct, ft, stale in owners[:6]:
                print(f"           {pct:8.3f} {ft or '-':<6} {'stale' if stale else '':<5} {oname} ({oid})")
    print(f"ownership cycles: {len(snap['cycles'])}")
    names = {e[0]: e[1] for e in snap["entities"]}
    for comp in snap["cycles"]:
        print("  " + (" <-> ".join(f"{names.get(i, '?')} ({i})" for i in comp) if len(comp) > 1
                      else f"self-loop {names.get(comp[0], '?')} ({comp[0]})"))
    everything, day = records.read(q), datetime.date.today().isoformat()
    records.save(records.folder(out), everything, day)
    found = contradictions.find(everything, day)
    print(f"records that contradict each other: {sum(map(len, found.values()))} "
          f"among {sum(map(len, everything.values()))}")
    for rule, cases in found.items():
        print(f"  {len(cases):4d}  {rule}, e.g. {' | '.join(filter(None, cases[0]))}")


if __name__ == "__main__":
    main()
