"""The parties a 13D group had: its older statements, read for who files them
(findings item 339, option B1, the user's choice of 2026-12-23).

A scrape reads each filer's newest statement, so a group stood with the parties
it has now and, at most, those of the one older statement a scrape met. Oasis
Management's 13D/A of 2026-12-22 on Vail Resorts names two parties; the four
people it had filed with since September — M. Ashton Hudson, Robert Chapek,
Bryce Roberts, Picabo Street — had left without a line. This reads every
Schedule 13D on a company with a group that EDGAR has as fields, since December
2024, and writes the parties of each as members of its day, which ends and
begins their lines (`sec_writer._settle_group_membership`, option A). Nothing
else of an older statement is written: no holding, no name, no roster.

Not read: the text statements before December 2024 (option B2, not built). A
third of a sample gave their parties, the names spelled differently from one to
the next.

On dev (2026-12-23): 198 companies with 285 groups, 860 statements in three
minutes; 160 groups have an older one, 34 a former member.
"""
import logging
import re

from app.database import db
from app.scraper import sec_13dg, sec_13dg_xml, sec_client, sec_writer
from app.share_class import of_another_class

log = logging.getLogger(__name__)

#: the day before EDGAR's first structured Schedule 13Ds
STRUCTURED_SINCE = "2024-12-01"

_ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")


def has_groups(owned_id: str) -> bool:
    """Whether a 13D group holds the company — asked before anything is requested."""
    return bool(_groups_over(owned_id))


def _groups_over(owned_id: str) -> list[dict]:
    """The 13D groups that hold ``owned_id``: {id, day — the filing day of the
    statement they carry —, share_class — the title on its cover —, accession,
    rosters — the parties of every statement known to be theirs, so far their
    own —, chain — the filing days their statements say they continue}."""
    groups: dict[str, dict] = {}
    with db.get_session() as session:
        rows = sorted(session.run(
            """MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity {id: $id})
               RETURN g.id AS id, g.member_keys AS roster, g.continued_days AS chain,
                      r.source_date AS day, r.source_url AS url, r.share_class AS share_class""", id=owned_id), key=lambda r: str(r.get("day") or ""))
    for r in rows:                                    # a group with an ended holding beside the open one: the newer
        groups[r["id"]] = {"id": r["id"], "day": str(r.get("day") or "")[:10], "share_class": r.get("share_class"),
                           "accession": (_ACCESSION.findall(r.get("url") or "") or [None])[0],
                           "rosters": [list(r.get("roster") or [])], "chain": set(r.get("chain") or [])}
    return list(groups.values())


def _group_of(statement: dict, groups: list[dict]) -> dict | None:
    """Whose older statement it is, or None — of no group here (most of these
    are of one that has left the company since), or no older one.

    The two proofs a scrape goes by (`sec_writer._group_of_roster`): the rosters
    match, or a later statement of the group names this one's filing day among
    those it continues and they share a party. Each is asked of every statement
    known to be the group's, not of its newest alone, which is why the statements
    are taken newest first: EchoStar's of May 2025 shares two parties of eight
    with the newest one and most of its own with the one after it. One shared
    party alone is no proof (item 335: at Mechel it is in two schedules).

    And neither makes a statement about another share class the group's
    (findings item 357). Bio-Rad's family files one schedule for Class A and one
    for Class B, under one number and with most of the same parties: read as an
    older statement of the Class A group, the Class B one of October 2025 had
    Blue Raven Partners and Steven D. Schwartz, parties of it alone, leave a
    group they never were in."""
    day, roster = statement["file_date"], _roster(statement)
    found = []
    for g in groups:
        if not day or day >= g["day"] or of_another_class(statement.get("share_class"), g["share_class"]):
            continue
        shared = [sec_writer._roster_overlap(roster, r) for r in g["rosters"]]
        by_roster = [n for n, r in zip(shared, g["rosters"]) if sec_writer._rosters_match(roster, r)]
        if by_roster:
            found.append((1, max(by_roster), g["day"], g))
        elif day in g["chain"] and any(shared):
            found.append((0, max(shared), g["day"], g))
    return max(found, key=lambda f: f[:3])[3] if found else None


def _not_taken_yet(statement: dict, groups: list[dict]) -> bool:
    """A statement of a group here that is NEWER than the one it carries: no
    scrape has read it as the group's word yet. Asked without the class, as a
    scrape asks it: `sec_writer._upsert_voting_group` goes by the roster."""
    roster = _roster(statement)
    return any(statement["file_date"] > g["day"] and any(sec_writer._rosters_match(roster, r) for r in g["rosters"])
               for g in groups)


def _roster(statement: dict) -> list[str]:
    return [sec_writer._member_key(statement["investor_name"], statement.get("investor_cik")),
            *(sec_writer._member_key(m["name"], m.get("cik")) for m in statement["group_members"])]


def write_group_history(owned_id: str, name: str, cik: str, source_id: str,
                        submissions: dict | None = None, anew: bool = False) -> dict:
    """Read the structured Schedule 13Ds on one company that no scrape took as
    a group's newest word, and write whom each names as members of its day.

    A company's list is read once: the day read up to stays on its node
    (`group_statements_read_until`), and the next call opens what was filed
    after it — ``anew`` reads all. A request lost to the network leaves the day
    where it was, and it never passes a statement no scrape has taken yet
    (`_not_taken_yet`): once a newer one of its filer is out, a scrape skips it,
    and only this pass can still read whom it names. Returns {"groups", "read", "written"} — the groups, the
    statements opened, those found to be an older one of a group — and "lost"."""
    from app.scraper.runner_sec import write_older_group_statement
    groups = _groups_over(owned_id)
    out = {"groups": len(groups), "read": 0, "written": 0, "lost": 0}
    if not groups:
        return out
    with db.get_session() as session:
        node = session.run("MATCH (e:Entity {id: $id}) RETURN e.group_statements_read_until AS day",
                           id=owned_id).single()
    since = STRUCTURED_SINCE if anew else str((node or {}).get("day") or STRUCTURED_SINCE)[:10]
    held = {g["accession"] for g in groups}
    with sec_client.collect_lost_requests() as lost:
        entries = [e for e in sec_writer._statements_since(cik, since, submissions)
                   if sec_writer._is_control_filing(e["form_type"]) and sec_13dg_xml._is_structured(e["form_type"])]
        opened = [e for e in entries if e["accession"] not in held]
        statements = sec_13dg.read_group_statements(name, cik, opened)
        out["read"] = len(opened)
        waiting = [s["file_date"] for s in statements if _not_taken_yet(s, groups)]
        for statement in sorted(statements, key=lambda s: s["file_date"], reverse=True):
            group = _group_of(statement, groups)
            if not group:
                continue
            write_older_group_statement(group["id"], owned_id, statement, source_id, rosters=group["rosters"])
            group["rosters"].append(_roster(statement))
            group["chain"].update(statement.get("continues") or [])
            out["written"] += 1
    out["lost"] = len(lost)
    read_until = max((d for e in entries if (d := e["file_date"]) < min(waiting, default="9999")), default=None)
    if read_until and not lost:
        with db.get_session() as session:
            session.run("MATCH (e:Entity {id: $id}) SET e.group_statements_read_until = $day",
                        id=owned_id, day=read_until)
    if out["written"]:
        log.info("SEC: %s — %d older statement(s) of its 13D groups written, of %d read", name, out["written"], out["read"])
    return out


def write_group_histories(limit: int | None = None, anew: bool = False) -> dict:
    """`write_group_history` for every company a 13D group holds — after the
    statements around the tables are written, which bring groups of their own,
    and before the dedups, which fold the parties it writes. Returns
    {companies, groups, read, written, failed, lost, lines}."""
    from app.scraper.graph_writer import _ensure_source
    from app.scraper.runner import SEC_EDGAR_CREDIBILITY, SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL
    source_id = _ensure_source(SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL, SEC_EDGAR_CREDIBILITY)
    with db.get_session() as session:
        companies = sorted({(r["id"], r["cik"], r["name"]) for r in session.run(
            """MATCH (:VotingGroup)-[:OWNS]->(e:Entity) WHERE e.sec_cik IS NOT NULL
               RETURN DISTINCT e.id AS id, e.sec_cik AS cik, e.name AS name""")})[:limit]
    out: dict = {"companies": len(companies), "groups": 0, "read": 0, "written": 0, "failed": 0, "lost": 0, "lines": []}
    with sec_client.filer_records_for_a_pass():
        for eid, cik, name in companies:
            try:
                got = write_group_history(eid, name, cik, source_id, sec_client._submissions(cik), anew=anew)
            except Exception as exc:  # noqa: BLE001 — one company's statements lost are not the run's
                out["failed"] += 1
                log.warning("SEC: the older 13D statements on %s (CIK %s) not read: %s", name, cik, exc)
                continue
            for key in ("groups", "read", "written", "lost"):
                out[key] += got[key]
            if got["written"]:
                out["lines"].append(f"{name}: {got['written']} older statement(s) of its 13D groups")
    return out
