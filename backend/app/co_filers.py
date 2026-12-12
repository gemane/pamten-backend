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
  only where the count differs from the filer of record's — a chain that
  repeats one figure (First Trust) says it once, on the holding.

One text and not a list of maps: an edge is recreated by every merge from
bound parameters (`edge_schema`), and a string is the one shape proven there.
The API hands the panel the decoded list (`attach`).
"""
from __future__ import annotations

import json
import re

PROP = "co_filers"


def row(name: str, type_code: str | None, aggregate: int | None, percent: float | None,
        own_aggregate: int | None) -> dict:
    """One co-filer as the edge keeps it — its figures only where its count is
    not the filer of record's."""
    out: dict = {"name": name}
    # one spelling for the codes a cover writes "IN, HC", "PN; HC", "IN/HC", "IA BK"
    codes = ", ".join(re.findall(r"[A-Z]{2}", type_code or ""))
    if codes:
        out["type"] = codes
    if aggregate is not None and aggregate != own_aggregate:
        out["shares"] = aggregate
        if percent is not None:
            out["percent"] = percent
    return out


def encode(rows: list[dict] | None) -> str | None:
    """The edge's value; None for a statement filed alone."""
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":")) if rows else None


def decode(value) -> list[dict]:
    """The co-filers of an edge's value — empty for none, and for a value that
    is not what `encode` writes (never a reason to fail a profile)."""
    if not isinstance(value, str) or not value:
        return []
    try:
        rows = json.loads(value)
    except ValueError:
        return []
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("name"), str) and r["name"]]


def attach(rel: dict) -> dict:
    """Put the decoded list on a relationship, in place: `co_filers` is a list
    for the client, and absent where the holding has none."""
    rows = decode(rel.get(PROP))
    if rows:
        rel[PROP] = rows
    else:
        rel.pop(PROP, None)
    return rel
