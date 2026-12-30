"""Diff two rebuild snapshots for `/finding verify`.
Usage: diff_snapshots.py <previous after.json> <new after.json>

Counts per key, hard-id nodes gone and new, uuid nodes by (name, source), and
every OWNS edge by a stable key — uuid ids change with every rebuild, so an
edge is named by its ends' hard ids or, failing one, their names.

A 13F edge whose filer node exists only on the side the edge exists on is the
relevance sample's boundary moving (findings item 51: Dixon Financial, rank
100 of the 100 non-known filers the 13F run reads, present on 11-02 and gone
on 11-03 with its node), not a lost holder; it is reported apart, as expected
churn. A 13F edge from a filer the graph knows on both sides is a finding
(item 40 lost 46 of them). Snapshots written before findings item 51 carry no
filing type on their edges, and every edge of theirs is judged as a finding."""
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # the kit folder's own modules
import compare_records  # noqa: E402
import contradictions  # noqa: E402
import records  # noqa: E402

OWNS_FIELDS = ("owner", "owned", "source", "until", "filing_type")


def load(path: str) -> dict:
    return json.load(open(path))


def _is_uuid(i: str) -> bool:
    return ":" not in i


def group_key(row: list) -> str:
    """A VotingGroup's stable key: its name key (which carries the issuer) and
    its members, sorted — the roster is the group's identity, and one issuer can
    carry several blocs (findings item 56). The members' names are folded to
    one casing: a filer's name is written by whichever filing reaches it first
    ("NEA 18 Venture Growth Equity, L.P." by a group's member list, "Nea 18 …"
    by its own 13G), and that alone made Celcuity's group read as gone and new
    (findings item 182)."""
    return f"{row[2]} [{', '.join(sorted(m.casefold() for m in row[3]))}]"


def former_members(snap: dict) -> set:
    """(group's name key, party, day it ended) for every membership a newer
    statement of the group ended (findings item 339). The key is the issuer's
    alone, not the roster's: the roster is what changed. A snapshot from
    before the item lists none."""
    return {(r[2], m.casefold(), until) for r in snap.get("voting_groups", []) if len(r) > 4 for m, until in r[4]}


def twice_as_company_and_person(snap: dict) -> dict:
    """The ids an Entity AND a Person carry (findings item 341), with both
    names. Claims and by-id reads go by the id alone, so the two share
    whatever is written for either — and no other section shows it: each list
    is keyed by the id and looks right on its own."""
    people = {r[0]: r[1] for r in snap["persons"]}
    return {r[0]: (r[1], people[r[0]]) for r in snap["entities"] if r[0] in people}


def names(snap: dict) -> dict:
    """node id → the key an edge end is named by: a hard id as it is, a uuid by
    its name, a VotingGroup (a uuid re-minted by every rebuild) by its issuer
    and roster. A snapshot from before item 56 lists no groups, and their
    edges keep the raw uuid as before."""
    m = {r[0]: (r[0] if not _is_uuid(r[0]) else r[1]) for r in snap["entities"] + snap["persons"]}
    m.update({r[0]: group_key(r) for r in snap.get("voting_groups", [])})
    return m


def edge(row: list) -> dict:
    """One owns_edges row, four fields (before item 51) or five, as a dict."""
    return dict(zip(OWNS_FIELDS, [*row, *([None] * (len(OWNS_FIELDS) - len(row)))]))


def edge_keys(snap: dict) -> collections.Counter:
    m = names(snap)
    return collections.Counter(
        (m.get(e["owner"], e["owner"]), m.get(e["owned"], e["owned"]), e["source"], e["until"] is None, e["filing_type"])
        for e in map(edge, snap["owns_edges"]))


def is_13f(filing_type) -> bool:
    return bool(filing_type) and str(filing_type).upper().startswith("13F")


def classify(prev: dict, new: dict) -> dict:
    """{'gone', 'new', 'churn_gone', 'churn_new'}: edge key → count. The churn
    lists hold the 13F edges whose filer node exists only where the edge does."""
    kp, kn = edge_keys(prev), edge_keys(new)
    owners_p = set(names(prev).values()) | set(names(prev))
    owners_n = set(names(new).values()) | set(names(new))
    out = {"gone": collections.Counter(), "new": collections.Counter(),
           "churn_gone": collections.Counter(), "churn_new": collections.Counter()}
    for k, n in (kp - kn).items():
        side = "churn_gone" if is_13f(k[4]) and k[0] not in owners_n else "gone"
        out[side][k] += n
    for k, n in (kn - kp).items():
        side = "churn_new" if is_13f(k[4]) and k[0] not in owners_p else "new"
        out[side][k] += n
    return out


def _print_counts(P: dict, N: dict) -> None:
    for k in {**P, **N}:                # a count only the newer kit takes is shown from its first rebuild on
        a, b = P.get(k), N.get(k)
        some = b if a is None else a
        if isinstance(some, int) or (isinstance(some, dict) and all(isinstance(v, (int, dict)) for v in some.values())):
            if a != b:
                if isinstance(some, dict):
                    keys = sorted({**(a or {}), **(b or {})}, key=str)
                    d = {x: ((a or {}).get(x), (b or {}).get(x)) for x in keys if (a or {}).get(x) != (b or {}).get(x)}
                    print(f"{k}: {d}")
                else:
                    print(f"{k}: {a} -> {b}")


def _print_nodes(P: dict, N: dict) -> None:
    for kind in ("entities", "persons"):
        a = {r[0]: r for r in P[kind]}; b = {r[0]: r for r in N[kind]}
        print(f"\n== {kind}: {len(a)} -> {len(b)}")
        for i in sorted(set(a) - set(b)):
            if not _is_uuid(i): print("  -", a[i])
        for i in sorted(set(b) - set(a)):
            if not _is_uuid(i): print("  +", b[i])
        ua = collections.Counter((r[1], r[2]) for r in P[kind] if _is_uuid(r[0]))
        ub = collections.Counter((r[1], r[2]) for r in N[kind] if _is_uuid(r[0]))
        print(f"  uuid by (name, source): only before {sum((ua - ub).values())}, only now {sum((ub - ua).values())}")
        for k2, n in sorted((ua - ub).items(), key=str): print("  u-", k2, n)
        for k2, n in sorted((ub - ua).items(), key=str): print("  u+", k2, n)
        for x, y in sorted((a[i], b[i]) for i in set(a) & set(b) if a[i][3:] != b[i][3:]):
            print("  ~", x, "->", y[3:])
    ta, tb = twice_as_company_and_person(P), twice_as_company_and_person(N)
    print(f"\n== one id on a company and a person (findings item 341): {len(ta)} -> {len(tb)}")
    for i, (company, person) in sorted(tb.items()):
        print("  !", i, f"company {company!r}, person {person!r}", "" if i in ta else "(new)")
    # groups by issuer + roster: a roster that changed shows as one gone, one new
    ga = collections.Counter(group_key(r) for r in P.get("voting_groups", []))
    gb = collections.Counter(group_key(r) for r in N.get("voting_groups", []))
    print(f"\n== voting groups: {sum(ga.values())} -> {sum(gb.values())}")
    for k, n in sorted((ga - gb).items()): print("  -", k, n)
    for k, n in sorted((gb - ga).items()): print("  +", k, n)
    fa, fb = former_members(P), former_members(N)
    print(f"== former members of a group (findings item 339): {len(fa)} -> {len(fb)}")
    for k in sorted(fa - fb): print("  -", k)
    for k in sorted(fb - fa): print("  +", k)


def _fold(name) -> str:
    return " ".join(str(name or "").split()).casefold()


def merges(snap: dict) -> dict:
    """(kind, the two names in one casing) → (the names, [(reason, link) of each
    of their merges]) — findings item 359. By the names, and in no order: which
    entry is kept hangs on the order of writing, a uuid is minted anew by every
    rebuild, and the kept id is the one the survivor had before it took a better
    one (89 of the 121 persons joined in rebuild 12-23)."""
    out: dict = {}
    for kind, kept, folded, reason, url, *_ids in snap.get("merges") or []:
        pair = sorted((str(kept), str(folded)), key=lambda n: (_fold(n), n))
        out.setdefault((kind, *map(_fold, pair)), (pair, []))[1].append((reason or "-", url))
    return out


def entries_per_name(snap: dict) -> dict:
    """A person's name in one casing → [the name, how many entries bear it]."""
    out: dict = {}
    for r in snap["persons"]:
        out.setdefault(_fold(r[1]), [r[1], 0])[1] += 1
    return out


def _print_merges(P: dict, N: dict) -> None:
    """Who was joined with whom, previous against new, each with its reason; then
    the persons' names another number of entries bears than before: 1 -> 2 is
    somebody who fell apart (or a namesake who came), 2 -> 1 somebody joined.
    Against a snapshot from before the list the merges are only counted."""
    if "merges" not in N:
        return
    had, a, b = "merges" in P, merges(P), merges(N)
    kinds = sorted({"person", *(k[0] for k in [*a, *b])}, reverse=True)          # persons before entities
    total = lambda m, kind: sum(len(rows) for k, (_names, rows) in m.items() if k[0] == kind)     # noqa: E731
    print("\n== merges: " + ", ".join(f"{kind} {total(a, kind) if had else '-'} -> {total(b, kind)}" for kind in kinds)
          + ("" if had else " (no list in the previous snapshot, before item 359)"))
    why = lambda rows: "; ".join(sorted({r + (f" — {url}" if url else "") for r, url in rows}))   # noqa: E731
    order = lambda k: (kinds.index(k[0]), k)                                                      # noqa: E731
    for sign, one, other in (("-", a, b), ("+", b, a)) if had else ():
        for k in sorted(one, key=order):
            pair, rows = one[k]
            n = len(rows) - len(other[k][1] if k in other else ())
            if n > 0:
                print(f"  {sign} {k[0]}: {' + '.join(pair)}{f' ({n} times)' if n > 1 else ''} | {why(rows)}")
    for k in sorted(set(a) & set(b), key=order):
        if {r for r, _url in a[k][1]} != {r for r, _url in b[k][1]}:
            print(f"  ~ {k[0]}: {' + '.join(b[k][0])} | {why(a[k][1])} -> {why(b[k][1])}")
    was, now = entries_per_name(P), entries_per_name(N)
    borne = lambda m, k: m[k][1] if k in m else 0                                                 # noqa: E731
    moved = sorted(k for k in {*was, *now} if borne(was, k) != borne(now, k) and max(borne(was, k), borne(now, k)) > 1)
    print(f"== persons' names another number of entries bears: {len(moved)}")
    for k in moved:
        print(f"  ! {(now.get(k) or was[k])[0]}: {borne(was, k)} -> {borne(now, k)}")


def _print_edges(P: dict, N: dict) -> None:
    c = classify(P, N)
    m = names(N)
    print(f"\n== OWNS edges: gone {sum(c['gone'].values())}, new {sum(c['new'].values())}; "
          f"13F sample churn (expected): gone {sum(c['churn_gone'].values())}, new {sum(c['churn_new'].values())}")
    for k, n in sorted(c["gone"].items(), key=str): print("  -", k, n)
    for k, n in sorted(c["new"].items(), key=str): print("  +", k, n)
    by_owned = collections.Counter(m.get(k[1], k[1]) for k in c["new"].elements())
    print("  new by owned:", by_owned.most_common(30))
    by_owner = collections.Counter(m.get(k[0], k[0]) for k in c["new"].elements())
    print("  new by owner:", by_owner.most_common(15))
    churn_by_issuer = collections.Counter()
    for k, n in c["churn_gone"].items(): churn_by_issuer[(m.get(k[1], k[1]), "gone")] += n
    for k, n in c["churn_new"].items(): churn_by_issuer[(m.get(k[1], k[1]), "new")] += n
    print("  13F sample churn by issuer:", sorted(churn_by_issuer.items(), key=str))
    for line in partial_13f(N):
        print(line)


def partial_13f(snap: dict) -> list[str]:
    """A "!" line per issuer whose LAST 13F run lost searches of EDGAR's index or
    filings (findings items 331, 362): its holders that went with their filer nodes are then
    the network, not the relevance sample moving — on 2026-12-22 Berkshire's 88
    stood under "sample churn (expected)"."""
    last: dict[str, dict] = {}
    for r in snap.get("runs") or []:
        if r.get("source") == "sec-13f":
            last[r.get("target")] = r           # the runs are in starting order
    return [f"  ! the 13F run for {target} is partial — searches or filings lost to the network: "
            "its churn is not the sample's and its holders do not compare"
            for target, r in sorted(last.items(), key=str) if r.get("status") == "partial"]


def _print_succession(P: dict, N: dict) -> None:
    """SUCCEEDED_BY edges gone and new, by (predecessor, successor) with their
    names (findings item 89). A snapshot from before the list prints a note:
    its count alone cannot say which links moved."""
    if "succeeded_by" not in P or "succeeded_by" not in N:
        print("\n== succession: no edge list in one snapshot (before item 89) — counts only")
        return
    a = collections.Counter((r[0], r[1]) for r in P["succeeded_by"])
    b = collections.Counter((r[0], r[1]) for r in N["succeeded_by"])
    # by name, not by `names()`: a succession end is a hard id, which that helper keeps as it is
    m = {r[0]: r[1] for r in N["entities"]}; mp = {r[0]: r[1] for r in P["entities"]}
    print(f"\n== succession (SUCCEEDED_BY): {sum(a.values())} -> {sum(b.values())}; gone {sum((a - b).values())}, new {sum((b - a).values())}")
    for k, n in sorted((a - b).items(), key=str):
        print("  -", k, f"({mp.get(k[0], '?')} -> {mp.get(k[1], '?')})", n)
    for k, n in sorted((b - a).items(), key=str):
        print("  +", k, f"({m.get(k[0], '?')} -> {m.get(k[1], '?')})", n)
    loops = [k for k in b if k[0] == k[1]]
    if loops:
        print("  self-loops (a merge folded both ends, item 88):", loops)


def _print_source_calls(P: dict, N: dict) -> None:
    """Calls per source and kind, previous vs new — not a finding by itself (a
    warm or cold bucket moves it), but a source asked far more often than last
    time is worth a look."""
    a, b = P.get("source_calls") or {}, N.get("source_calls") or {}
    if not a and not b:
        return
    print("\nsource calls (previous -> new):")
    for src in sorted(set(a) | set(b)):
        kinds = sorted(set(a.get(src, {})) | set(b.get(src, {})))
        print(f"  {src:22} " + ", ".join(
            f"{k} {a.get(src, {}).get(k, '-')} -> {b.get(src, {}).get(k, '-')}" for k in kinds))
    # what was asked (the request type, findings item 135), the most asked first
    ta, tb = P.get("source_call_types") or {}, N.get("source_call_types") or {}
    for src in sorted(set(ta) | set(tb)):
        print(f"  {src} by request type:")
        whats = set(ta.get(src, {})) | set(tb.get(src, {}))
        for w in sorted(whats, key=lambda w: (-tb.get(src, {}).get(w, 0), w)):
            print(f"    {w:22} {ta.get(src, {}).get(w, '-')} -> {tb.get(src, {}).get(w, '-')}")


def _print_checks(P: dict, N: dict) -> None:
    """The two whole-graph checks (findings item 97), previous against new: the
    companies over 100 % and the ownership cycles, keyed as edge ends are (a
    hard id as it is, a uuid by its name — Chubb Seguros Chile is a uuid, re-
    minted by every rebuild). Every new one is a finding or a known case the
    verify names; one gone is a fix to confirm."""
    if "over_100" not in N:
        return
    had = "over_100" in P
    mp, mn = names(P) if had else {}, names(N)
    for field, title, since in (("over_100", "over 100 %", "97"), ("over_100_votes", "over 100 % of the votes", "378")):
        if field not in N:
            continue
        a = {mp.get(r[0], r[0]): r for r in P.get(field) or []}
        b = {mn.get(r[0], r[0]): r for r in N[field]}
        print(f"\n== {title}: {len(a) if field in P else '-'} -> {len(b)}; "
              f"gone {len(set(a) - set(b))}, new {len(set(b) - set(a))}"
              + ("" if field in P else f" (no check in the previous snapshot, before item {since})"))
        for k in sorted(set(a) - set(b), key=str):
            print(f"  - {a[k][2]:7.2f}  {a[k][1]}" + ("" if k == a[k][1] else f"  {k}"))
        for k in sorted(set(b) - set(a), key=str):
            print(f"  + {b[k][2]:7.2f}  {b[k][1]}" + ("" if k == b[k][1] else f"  {k}"))
        for k in sorted(set(a) & set(b), key=str):
            if a[k][2] != b[k][2]:
                print(f"  ~ {a[k][2]:7.2f} -> {b[k][2]:7.2f}  {b[k][1]}  {k}")
    if "counted_in" in N:
        # the holders an issuer's table counts in another's row (the footnote reader):
        # they come from the answers stored in the bucket, so a rebuild should repeat them
        key = lambda m, r: (*(str(m.get(i, i)) for i in r[:3]), r[3], r[4])     # noqa: E731
        ia, ib = {key(mp, r) for r in P.get("counted_in") or []}, {key(mn, r) for r in N["counted_in"]}
        print(f"\n== counted in another holder's row: {len(ia) if 'counted_in' in P else '-'} -> {len(ib)}; "
              f"gone {len(ia - ib)}, new {len(ib - ia)}")
        for sign, rows in (("-", ia - ib), ("+", ib - ia)):
            for owner, issuer, other, extent, basis in sorted(rows, key=str):
                print(f"  {sign} {owner} in {other} at {issuer} ({extent}, {basis})")
    if "sec_deals" in N:
        # what a company reported as completed between its holders' statements and a share total a
        # quarter above them (mark-share-deals, findings item 257): EDGAR's index, so it repeats
        da, db = {tuple(r) for r in P.get("sec_deals") or []}, {tuple(r) for r in N["sec_deals"]}
        print(f"\n== reported deals beside a risen share total: {len(da) if 'sec_deals' in P else '-'} -> {len(db)}; "
              f"gone {len(da - db)}, new {len(db - da)}")
        for sign, rows in (("-", da - db), ("+", db - da)):
            for name, deal in sorted(rows, key=str):
                print(f"  {sign} {name}: {deal}")
    if "merger_estimates" in N:
        # a holder of both companies of a share merger, shown with an estimate until it files again
        # (mark-merger-estimates, findings item 309): gone when the holder's next statement arrives
        ea, eb = {tuple(r) for r in P.get("merger_estimates") or []}, {tuple(r) for r in N["merger_estimates"]}
        print(f"\n== estimates across a share merger: {len(ea) if 'merger_estimates' in P else '-'} -> {len(eb)}; "
              f"gone {len(ea - eb)}, new {len(eb - ea)}")
        for sign, rows in (("-", ea - eb), ("+", eb - ea)):
            for holder, issuer, now, estimate, target, target_pct, day in sorted(rows, key=str):
                print(f"  {sign} {holder} → {issuer}: {now} % recalculated, about {estimate} % with {target_pct} % of {target} ({day})")
    ca = {tuple(sorted(str(mp.get(i, i)) for i in c)) for c in P.get("cycles") or []}
    cb = {tuple(sorted(str(mn.get(i, i)) for i in c)) for c in N.get("cycles") or []}
    print(f"\n== ownership cycles: {len(ca) if had else '-'} -> {len(cb)}; gone {len(ca - cb)}, new {len(cb - ca)}")
    label = {r[0]: r[1] for snap in (P, N) for r in snap.get("entities", []) + snap.get("persons", [])}
    say = lambda k: f"{label[k]} ({k})" if k in label else k      # a hard id with its name; a uuid key is the name
    for sign, cs in (("-", ca - cb), ("+", cb - ca)):
        for c in sorted(cs):
            print(f"  {sign} " + (" <-> ".join(map(say, c)) if len(c) > 1 else f"self-loop {say(c[0])}"))


def _records(path: str) -> tuple[dict, str] | None:
    """The records beside a snapshot and their day; None where there are none (before 2026-12-28)."""
    folder = records.folder(path)
    return records.load(folder) if os.path.isdir(folder) else None


def _print_contradictions(P: tuple | None, N: tuple | None) -> None:
    """The records that contradict each other, previous against new: each rule with its number, and
    by name only the cases that came and went. What a case says in full may change (a newer
    statement with the same fault) without its being another one."""
    if N is None:
        return
    was, now = contradictions.find(*P) if P else None, contradictions.find(*N)
    a, b = (collections.Counter((rule, who) for rule, cases in (found or {}).items() for who, _ in cases)
            for found in (was, now))
    gone, new = a - b, b - a
    print(f"\n== records that contradict each other: {sum(a.values()) if was is not None else '-'} -> {sum(b.values())}; "
          f"gone {sum(gone.values())}, new {sum(new.values())}"
          + ("" if was is not None else " (no records beside the previous snapshot)"))
    what = {(rule, who): w for found in (was, now) for rule, cases in (found or {}).items() for who, w in cases}
    for rule in sorted({r for r, _ in (*a, *b)}):
        m, n = (len((found or {}).get(rule, [])) for found in (was, now))
        print(f"  {m:4d} -> {n:4d}  {rule}")
        for sign, cases in (("-", gone), ("+", new)):
            for case in sorted(c for c in cases.elements() if c[0] == rule):
                print(f"      {sign} {' | '.join(filter(None, (case[1], what[case])))}")


def _print_changes(P: tuple | None, N: tuple | None, path: str) -> None:
    """Every record against the last rebuild's, field by field (findings item 393): a line for each
    type, and each difference in one line of the file at `path`."""
    if not (P and N):
        return
    found = compare_records.compare(P, N)
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(line + "\n" for line in compare_records.lines(found, P, N))
    print(f"\n== every record, field by field: {len(found)} differ; each in one line of {path}")
    for line in compare_records.summary(found, P, N):
        print(f"  {line}")


def _print_timings(P: dict, N: dict) -> None:
    """Each step's minutes beside the last rebuild's (the user, 2026-11-11): the
    import (GLEIF, UK PSC), the replay's phases and, in its run-all phases, each
    source; a step one of the two did not time shows '-'."""
    a, b = dict(map(tuple, P.get("timings") or [])), dict(map(tuple, N.get("timings") or []))
    if not (a or b):
        return
    print("\n== timings (min, previous -> new):")
    for label in list(dict.fromkeys([*b, *a])):
        old, new = a.get(label), b.get(label)
        fmt = lambda v: "-" if v is None else f"{v / 60:.1f}"  # noqa: E731
        change = "" if old is None or new is None else f"  ({(new - old) / 60:+.1f})"
        print(f"  {label:<62} {fmt(old):>6} -> {fmt(new):>6}{change}")


def _print_calls_by_step(P: dict, N: dict) -> None:
    """Each step's calls to the outside sources beside the last rebuild's
    (findings item 135): per step and source, and under EDGAR what was asked
    most. The bucket is left out; a step one of the two did not record shows '-'."""
    def table(snap):
        out: dict = {}
        for step, key, n in snap.get("calls_by_step") or []:
            if not key.startswith("bucket:"):
                out.setdefault(step, {})[key] = out.get(step, {}).get(key, 0) + n
        return out
    a, b = table(P), table(N)
    if not (a or b):
        return
    total = lambda step, src: sum(n for k, n in step.items() if k.split("/")[0] == src)  # noqa: E731
    print("\n== calls by step (previous -> new):")
    for label in list(dict.fromkeys([*b, *a])):
        old, new = a.get(label), b.get(label)
        for src in sorted({k.split("/")[0] for step in (old or {}, new or {}) for k in step}):
            fmt = lambda step: "-" if step is None else str(total(step, src))  # noqa: E731
            print(f"  {label:<50} {src:<16} {fmt(old):>6} -> {fmt(new):>6}")
            types = sorted({k for step in (old or {}, new or {}) for k in step if k.startswith(src + "/")},
                           key=lambda k: (-(new or {}).get(k, 0), k))
            for k in types[:3]:
                print(f"      {k.split('/', 1)[1]:<60} {(old or {}).get(k, '-'):>6} -> {(new or {}).get(k, '-'):>6}")


def _print_stake_history(P: dict, N: dict) -> None:
    """The StakeHistory rows, previous against new (findings item 202), keyed as
    edge ends are — a uuid holder re-minted by the rebuild is the same holder —
    with the date and both percentages. Gone and new are listed per holding
    (holder → issuer), so a holding that left the graph with its rows reads as
    one line, not a row count.

    A recalculated row (findings item 213; the snapshot's seventh field) is
    marked "recalculated", and the holdings whose new rows are just one
    statement's two numbers — as filed, then recalculated — are counted in one
    line: every recalculated holding of 5 % has that pair, about a thousand,
    and listed they would bury the rows that are a real change."""
    if "stake_history" not in N:
        return
    had = "stake_history" in P
    mp, mn = names(P) if had else {}, names(N)
    key = lambda m, r: (str(m.get(r[0], r[0])), str(m.get(r[1], r[1])), r[2], r[3], r[4], r[5])  # noqa: E731
    # counted, not a set: two identical rows are a finding of their own (item 208 —
    # Berkshire -> Lennar's 12.3709 written twice), and a set showed 209 of 211
    a = collections.Counter(key(mp, r) for r in P.get("stake_history") or [])
    b = collections.Counter(key(mn, r) for r in N["stake_history"])
    gone, new = a - b, b - a
    # which rows are recalculated, by the same key (a snapshot before item 213 has six fields: none)
    recalc = {key(m, r) for m, snap in ((mp, P), (mn, N)) for r in snap.get("stake_history") or [] if len(r) > 6 and r[6]}
    count = lambda snap: sum(1 for r in snap.get("stake_history") or [] if len(r) > 6 and r[6])   # noqa: E731
    print(f"\n== stake history rows: {sum(a.values()) if had else '-'} -> {sum(b.values())}; "
          f"gone {sum(gone.values())}, new {sum(new.values())}"
          + ("" if had else " (no rows in the previous snapshot, before item 202)"))
    if count(P) or count(N):
        print(f"   recalculated against a newer share total: {count(P) if had else '-'} -> {count(N)}")
    label = {r[0]: r[1] for snap in (P, N) for r in snap.get("entities", []) + snap.get("persons", [])}
    say = lambda k: f"{label[k]} ({k})" if k in label else k      # noqa: E731
    for r, n in sorted((r, n) for r, n in b.items() if n > 1):
        print(f"  ! {say(r[0])} -> {say(r[1])}: the row {r[2]} {r[3]}"
              + ("" if r[4] is None else f" (was {r[4]})") + f" is there {n} times")
    for sign, rows in (("-", gone), ("+", new)):
        per: dict = {}
        for r in rows.elements():
            per.setdefault(r[:2], []).append(r[2:])
        pairs = 0
        for (owner, issuer), got in sorted(per.items()):
            got = sorted(got, key=str)
            flags = [(owner, issuer, *g) in recalc for g in got]
            if len(got) == 2 and flags == [False, True] and got[0][2] is None and got[1][2] == got[0][1]:
                pairs += 1                      # one statement: as filed, then recalculated
                continue
            days = ", ".join(f"{d} {p}" + ("" if q is None and not f else
                                            " (" + ", ".join(x for x in ("" if q is None else f"was {q}",
                                                                         "recalculated" if f else "") if x) + ")")
                             for (d, p, q, _f), f in zip(got, flags))
            print(f"  {sign} {say(owner)} -> {say(issuer)}: {len(got)} row(s) — {days}")
        if pairs:
            print(f"  {sign} {pairs} holding(s) with one statement's two numbers, as filed and recalculated (item 213) — not listed")


def main() -> None:
    P, N = load(sys.argv[1]), load(sys.argv[2])
    _print_counts({k: v for k, v in P.items() if k not in ("source_calls", "source_call_types", "calls_by_step")}, N)
    _print_source_calls(P, N)
    _print_nodes(P, N)
    for k in ("lei_and_cik", "wikidata_entities", "users"):
        a, b = set(map(str, P[k])), set(map(str, N[k]))
        print(f"\n{k}: -{sorted(a - b)} +{sorted(b - a)}")
    _print_merges(P, N)
    _print_edges(P, N)
    _print_succession(P, N)
    _print_checks(P, N)
    was, now = map(_records, sys.argv[1:3])
    _print_contradictions(was, now)
    _print_changes(was, now, os.path.splitext(sys.argv[2])[0] + "-changes.txt")
    _print_stake_history(P, N)
    _print_timings(P, N)
    _print_calls_by_step(P, N)


if __name__ == "__main__":
    main()
