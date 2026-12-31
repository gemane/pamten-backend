"""The co-filers of a joint Schedule 13G, kept on the holding (findings item 241).

A third of the open 13Gs are filed by several reporting persons at once — a
fund family, a parent with its subsidiaries, the person who controls them:
First Trust Portfolios with First Trust Advisors and The Charger Corporation
on Dolby, Berkshire Hathaway with Warren Buffett and nine subsidiaries and
plans on Sirius XM. They are not a group (`sec_13dg_text._co_filers_form_a_bloc`),
so the graph draws ONE holding, from the filer of record, and until 2026-12-12
the other names stood nowhere.

They are the statement's own words about that one holding, not nodes: no block
of a structured 13G carries a CIK (0 of 3,813 on dev), so a node per co-filer
would be matched by name alone, and a node per statement would split a
manager's portfolio over one group per issuer (FMR: 147). The edge carries
them as one JSON text — `[{"name", "type", "shares", "percent"}]`, in the
filing's order:

- `type`: the type code(s) the co-filer's cover states (HC, IA, "IN, HC" …),
  when it states any;
- `shares` / `percent`: the co-filer's OWN aggregate and percent of class,
  only where the count differs from the holding's — a chain that repeats one
  figure (First Trust) says it once, on the holding.

The holding states the report's figure, which need not be the filer's own line
(`sec_13d_group.line_of`, findings item 385): ICONIQ Strategic Partners III files
for 24 parties that hold 9.4 % of Procore and reports 0.7 % itself. Then the
list opens with that line, an entry without a name — `{"own": true, "shares":
1007520, "percent": 0.7}` (`own`) —, and the holding is read as "ICONIQ Strategic
Partners III and 23 others". `attach` hands it to the client apart, as `own_line`.

One text and not a list of maps: an edge is recreated by every merge from
bound parameters (`edge_schema`), and a string is the one shape proven there.
The API hands the panel the decoded list (`attach`).
"""
from __future__ import annotations

import json
import re

PROP = "co_filers"
#: the filer's own line on a relationship as the client gets it
OWN_LINE = "own_line"


def own(aggregate: int | None, percent: float | None) -> dict:
    """The filer's own line, where the holding states another party's or the
    report's total."""
    return {"own": True, **({"shares": aggregate} if aggregate is not None else {}),
            **({"percent": percent} if percent is not None else {})}


def row(name: str, type_code: str | None, aggregate: int | None, percent: float | None,
        held: int | None) -> dict:
    """One co-filer as the edge keeps it — its figures only where its count is
    not the one the holding states (``held``)."""
    out: dict = {"name": name}
    # one spelling for the codes a cover writes "IN, HC", "PN; HC", "IN/HC", "IA BK"
    codes = ", ".join(re.findall(r"[A-Z]{2}", type_code or ""))
    if codes:
        out["type"] = codes
    if aggregate is not None and aggregate != held:
        out["shares"] = aggregate
        if percent is not None:
            out["percent"] = percent
    return out


def encode(rows: list[dict] | None) -> str | None:
    """The edge's value; None for a statement filed alone."""
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":")) if rows else None


def decode(value) -> list[dict]:
    """The co-filers of an edge's value, with the filer's own line (`own`) where
    it has one — empty for none, and for a value that is not what `encode`
    writes (never a reason to fail a profile)."""
    if not isinstance(value, str) or not value:
        return []
    try:
        rows = json.loads(value)
    except ValueError:
        return []
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and (r.get("own") is True or isinstance(r.get("name"), str) and r["name"])]


def attach(rel: dict) -> dict:
    """Put the decoded list on a relationship, in place: `co_filers` is a list
    for the client, and absent where the holding has none; `own_line` the
    filer's own {"shares", "percent"}, where the holding states more."""
    rows = decode(rel.get(PROP))
    named = [r for r in rows if r.get("name")]
    if named:
        rel[PROP] = named
    else:
        rel.pop(PROP, None)
    for line in rows:
        if line.get("own"):
            rel[OWN_LINE] = {k: line[k] for k in ("shares", "percent") if k in line}
    return rel
