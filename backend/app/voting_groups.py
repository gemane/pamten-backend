"""What the node of a 13D filing group is called, and who files for it.

A filing group has no name of its own. Its node is called by what it is and how
many are in it, a joint filing by its filer ("Joint filing · Example Capital LP
and 7 affiliates"). `app.scraper.sec_writer` writes these texts with every
statement. A party stands in them as the filing spells it, without an id, so
whoever has to leave one out (`app.suppressions` for a hidden record,
`app.node_forget` for a deleted one) reads them back here, beside the wording.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from app.db.anchors import edges_sql
from app.mentions import Names
from app.scraper.group_members import _split_member_key
from app.scraper.mapper import normalize_entity_name

#: what a 13D filing group is (findings item 103, the user's choice of
#: 2026-11-11): a voting pact names an agreement over the votes; every other
#: joint statement is one holder with its affiliates filing together
VOTING_PACT, JOINT_FILING = "voting_pact", "joint_filing"

#: who files, where the name does not say
_SOMEBODY = "A holder"
_FILED_BY = re.compile(r"Joint filing · (?!\d+ part(?:y|ies)$)(?P<filer>.+?)(?: and (?P<others>\d+) affiliates?)?")


def name_of(size: int, kind: str = VOTING_PACT, filer: str | None = None) -> str:
    """What a filing group is called: what it is, and how many are in it — a
    joint filing by its filer ("Joint filing · Berkshire Hathaway Inc. and 7
    affiliates")."""
    if kind == JOINT_FILING and filer:
        others = size - 1
        return f"Joint filing · {filer}" + (f" and {others} affiliate{'s' if others != 1 else ''}" if others else "")
    return f"{'Joint filing' if kind == JOINT_FILING else 'Voting group'} · {size} part{'ies' if size != 1 else 'y'}"


def texts(size: int, kind: str, filer: str | None, subject: str) -> dict:
    """{name, name_normalized, description} of the group of ``size`` parties
    whose statement is about the shares of ``subject``."""
    # Named for what it is and how big, not for the company it holds: the
    # panel already shows whose shares these are, and "Voting group —
    # Anheuser-Busch InBev SA/NV" reads as though the group were a
    # subsidiary of it. Uniqueness is not needed — groups are found by their
    # roster and excluded from name-based dedup — so the count can
    # sit in the name, where it is the most useful thing to say.
    name = name_of(size, kind, filer)
    return {
        "name": name,
        # The DISPLAY name says what the thing is and how big it is, and that is
        # all a reader wants on a row; the matching key carries the subject, so
        # two nine-party groups over different companies never share one
        # (search's exact-name path reads it). Deliberately not
        # `normalize_entity_name(name)`: display and identity answer different
        # questions here.
        "name_normalized": f"voting group {normalize_entity_name(subject) or subject.lower()}",
        "description": (
            f"Parties acting together under a shareholders' or voting agreement "
            f"reported to the SEC on Schedule 13D concerning {subject.removesuffix('.')}." if kind == VOTING_PACT else
            f"{filer or _SOMEBODY} and its affiliates, reporting one holding of {subject} "
            f"together on Schedule 13D — no agreement over the votes is stated.")}


def filer_of(group: dict) -> str | None:
    """Who a joint filing is named after; None for a voting pact, and for a
    group whose name says nobody."""
    found = _FILED_BY.fullmatch(group.get("name") or "")
    return found["filer"] if found else None


def without_filer(group: dict) -> dict:
    """The name and the description of a joint filing as they read when nobody
    is to be named as its filer: "Joint filing · 8 parties"."""
    found = _FILED_BY.fullmatch(group.get("name") or "")
    if not found:
        return {}
    said = group.get("description") or ""
    return {"name": name_of(int(found["others"] or 0) + 1, JOINT_FILING),
            "description": _SOMEBODY + said.removeprefix(found["filer"]) if said.startswith(found["filer"]) else None}


def over(company_ids: Iterable[str]) -> set[str]:
    """The filing groups that report a holding of one of these companies."""
    from app.db.arcadedb import run_sql
    return {row["id"] for row in run_sql(
        f"SELECT @out.id AS id FROM {edges_sql('OWNS', 'in', where='id IN :ids')} WHERE @out.@type = 'VotingGroup'",
        {"ids": sorted(company_ids)})}


def filed_by(node_ids: Iterable[str], names: Names) -> set[str]:
    """The groups one of these records files for: a party of it, and the first
    of its roster (``names``: what the records are called)."""
    from app.db.arcadedb import run_sql
    keys: dict[str, str] = {}
    for label in ("Person", "Entity"):
        for row in run_sql(f"SELECT @in.id AS id, @in.member_keys AS roster FROM "
                           f"{edges_sql('MEMBER_OF', 'out', label, 'id IN :ids')}", {"ids": sorted(node_ids)}):
            keys[row["id"]] = (row.get("roster") or [""])[0]
    return {group for group, first in keys.items()
            for cik, name in [_split_member_key(first)] if names.party(name, cik)}


def rosters(group_ids: Iterable[str]) -> dict[str, list[str]]:
    """{group id: the parties its statement names} — each a key of
    `app.scraper.group_members`, who files first. A roster holds names the
    graph may have no record of, so no answer carries it
    (`app.database.PRIVATE_PROPERTIES`)."""
    from app.db.arcadedb import run_sql
    ids = sorted(set(group_ids))
    return {row["id"]: row.get("member_keys") or [] for row in run_sql(
        "SELECT id, member_keys FROM VotingGroup WHERE id IN :ids", {"ids": ids})} if ids else {}
