"""What changed between two rebuilds, record by record and field by field (findings item 393).

The diff's other sections know a holding by its owner, its company, its source, its end and its
form. Its percentage, its day and its class were only counted: 28 holdings changed on 2026-12-25
and the diff named four. A name that changed under the same id was seen by nobody ("Domit Carlos
Slim", item 399).

`compare` pairs the records of both sides, `lines` says each difference in one line. No database is
asked. What another run of the same code writes differently is no difference: the times of the run,
the day a register was read, the random ids (each is replaced by the name of what it stands for),
the record numbers, the order of the words in a search text."""
import collections
import datetime
import json
import re

import records as kept

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_TIME_OF_THE_RUN = re.compile(r"_at$|^at$|^seconds$|^took$|^duration|^started|^finished|_checked$|^last_seen$")

#: What makes two records of a type the same one; everything else is what may have changed.
_KEYS = {
    "OWNS": ("from", "to", "source_id", "filing_type"),
    "HAS_ROLE": ("from", "to", "role", "source_id"),
    "Claim": ("from_id", "to_id", "kind", "role", "source_id", "filing_type"),
    "StakeHistory": ("from_id", "to_id", "as_of", "filing_type", "source_id", "restated"),
    "IndustryCode": ("entity_id", "scheme", "code"),
    "MergedId": ("old_id",),
    "MergeLog": ("kind", "keep_id", "dup_id"),
    "GeoCache": ("query",),
    "ScrapeRun": ("source", "target"),
    **{edge: ("from", "to") for edge in kept.EDGES if edge not in ("OWNS", "HAS_ROLE")},
}


def _names(records: dict) -> tuple[dict, dict]:
    """({record number: id}, {id: name}) of the companies, persons and groups."""
    at, name = {}, {}
    for t in kept.NODES:
        for r in records.get(t) or []:
            at[r["@rid"]] = r["id"]
            name[r["id"]] = r.get("name") or r.get("full_name") or "(no name)"
    # a group is called by the number of its parties: the company it holds tells it from the others
    groups = {r["id"] for r in records.get("VotingGroup") or []}
    for e in records.get("OWNS") or []:
        if at.get(e["@out"]) in groups:
            name[at[e["@out"]]] += f" at {name.get(at.get(e['@in']))}"
    return at, name


def _settled(records: dict, day: str) -> dict:
    """{type: [record, ...]} without what every run writes differently."""
    at, name = _names(records)
    end = datetime.date.fromisoformat(day)
    read = {day, (end - datetime.timedelta(days=1)).isoformat()}        # a rebuild runs over midnight
    out = {}
    for t, rows in records.items():
        out[t] = []
        for r in rows:
            x = {k: v for k, v in r.items() if v is not None and not k.startswith(("@", "_$$$")) and not _TIME_OF_THE_RUN.search(k)}
            if "@out" in r:
                x["from"], x["to"] = at.get(r["@out"]), at.get(r["@in"])
            if x.get("source_date") in read:
                x["source_date"] = "the day of the run"
            for d in read if x.get("lei_source") else ():
                x["lei_source"] = x["lei_source"].replace(f"@{d}", "")
            if x.get("search_text"):
                x["search_text"] = " ".join(sorted(x["search_text"].split()))
            if _UUID.search(f"{x.get('from_id')} {x.get('to_id')}"):
                x.pop("claim_key", None)                                # a hash over the random id
            text = json.dumps(x, sort_keys=True, ensure_ascii=False)
            if _UUID.search(text):
                text = _UUID.sub(lambda m: json.dumps(name.get(m[0], "a random id"), ensure_ascii=False)[1:-1], text)
            out[t].append(text)
    return out


def compare(was: tuple[dict, str], now: tuple[dict, str]) -> list:
    """[(type, key, old record or None, new record or None), ...] of the records that differ. Two are one
    changed record when the key names exactly one on each side; otherwise each stands alone."""
    old, new = _settled(*was), _settled(*now)
    out = []
    for t in sorted(set(old) | set(new)):
        a, b = collections.Counter(old.get(t, [])), collections.Counter(new.get(t, []))
        sides: dict = collections.defaultdict(lambda: ([], []))
        for i, rows in enumerate((a - b, b - a)):
            for text in rows.elements():
                r = json.loads(text)
                sides[tuple(str(r.get(k)) for k in _KEYS.get(t, ("id",)))][i].append(r)
        for key, (xs, ys) in sorted(sides.items()):
            if len(xs) == len(ys) == 1:
                out.append((t, key, xs[0], ys[0]))
            else:
                out += [(t, key, x, None) for x in xs] + [(t, key, None, y) for y in ys]
    return out


def lines(found: list, was: tuple[dict, str], now: tuple[dict, str]) -> list[str]:
    """Each difference in one line: "~" changed, with the old and the new value of each field, "-" gone, "+" new."""
    names = {**_names(was[0])[1], **_names(now[0])[1]}
    say = lambda part: f"{names[part]} ({part})" if part in names and ":" in part else part       # noqa: E731
    out = []
    for t, key, x, y in found:
        what = f"{t} {'~' if x and y else '-' if x else '+'} " + ", ".join(say(k) for k in key if k != "None")
        if x and y:
            fields = [f for f in sorted({*x, *y}) if x.get(f) != y.get(f)]
            what += ": " + "; ".join(f"{f} {x.get(f)} → {y.get(f)}" for f in fields)
        else:
            what += ": " + json.dumps(x or y, ensure_ascii=False, sort_keys=True)
        out.append(what)
    return out


def summary(found: list, was: tuple[dict, str], now: tuple[dict, str]) -> list[str]:
    """A line for every type with a difference: how many on each side, and the fields that changed most."""
    out = []
    for t in sorted({f[0] for f in found}):
        here = [f for f in found if f[0] == t]
        fields = collections.Counter(k for _, _, x, y in here if x and y for k in {*x, *y} if x.get(k) != y.get(k))
        most = sorted(fields.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
        changed = sum(1 for f in here if f[2] and f[3])
        gone, new = sum(1 for f in here if not f[3]), sum(1 for f in here if not f[2])
        out.append(f"{t:<13}{len(was[0].get(t, [])):6d} -> {len(now[0].get(t, [])):6d}  changed {changed}, gone {gone}, new {new}"
                   + (": " + ", ".join(f"{k} {n}" for k, n in most) if most else ""))
    return out
