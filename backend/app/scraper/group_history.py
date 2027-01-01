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

One kind of statement is written whole, as a scrape writes one: the newest word
of a family's OTHER schedule, about another class of shares, which no scrape
takes (`_passed_over`, findings item 358).

On dev (2026-12-23): 198 companies with 285 groups, 860 statements in three
minutes; 160 groups have an older one, 34 a former member.
"""
import logging
import re

from app.database import db
from app.scraper import table_pass
from app.scraper import group_members, sec_13dg, sec_13dg_xml, sec_client, sec_writer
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
    statement they carry —, share_class — the title on its cover —, entry — that
    statement as a row of the 13D/G feed —, statements — every one known to be
    theirs (`sec_writer.GroupStatement`), so far their own}."""
    groups: dict[str, dict] = {}
    with db.get_session() as session:
        rows = sorted(session.run(
            """MATCH (g:VotingGroup)-[r:OWNS]->(e:Entity {id: $id})
               RETURN g.id AS id, g.member_keys AS roster, g.continued_days AS chain, g.amendment_no AS number,
                      r.source_date AS day, r.source_url AS url, r.share_class AS share_class, r.filing_type AS form""",
            id=owned_id), key=lambda r: str(r.get("day") or ""))
    for r in rows:                                    # a group with an ended holding beside the open one: the newer
        day = str(r.get("day") or "")[:10]
        entry = {"index_url": r.get("url"), "form_type": f"SCHEDULE {r.get('form') or '13D/A'}", "file_date": day,
                 "accession": (_ACCESSION.findall(r.get("url") or "") or [None])[0]}
        own = sec_writer.GroupStatement(day, list(r.get("roster") or []), r.get("chain") or [], r.get("number"))
        groups[r["id"]] = {"id": r["id"], "day": day, "share_class": r.get("share_class"), "entry": entry, "statements": [own]}
    return list(groups.values())


def _rosters(group: dict) -> list[list[str]]:
    return [s.roster for s in group["statements"]]


def _with_the_new(groups: list[dict], owned_id: str) -> list[dict]:
    """The groups as the graph has them now, with the statements this pass has learnt."""
    known = {g["id"]: g["statements"] for g in groups}
    now = _groups_over(owned_id)
    for g in now:
        g["statements"] += known.get(g["id"], [])
    return now


def _group_of(statement: dict, groups: list[dict]) -> dict | None:
    """Whose older statement it is, or None — of no group here (most of these
    are of one that has left the company since), or no older one.

    The two proofs a scrape goes by (`sec_writer._group_of_roster`): the rosters
    match, and the schedule is no other one (`sec_writer.are_two_schedules`), or a
    statement of the group is a later one of the same schedule by
    what it says of it (`sec_writer.is_continued_by`). Each is asked of every statement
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
    mine = _told(statement)
    day, roster = mine.day, mine.roster
    found = []
    for g in groups:
        if not day or day >= g["day"] or of_another_class(statement.get("share_class"), g["share_class"]):
            continue
        shared = [sec_writer._roster_overlap(roster, r) for r in _rosters(g)]
        by_roster = [n for n, s in zip(shared, g["statements"])
                     if sec_writer._rosters_match(roster, s.roster) and not sec_writer.are_two_schedules(mine, s)]
        if by_roster:
            found.append((1, max(by_roster), g["day"], g))
        elif any(sec_writer.is_continued_by(mine, s) for s in g["statements"]):
            found.append((0, max(shared), g["day"], g))
    return max(found, key=lambda f: f[:3])[3] if found else None


def _same_family(statement: dict, rosters: list[list[str]]) -> bool:
    """Whether the statement is by the parties of one of ``rosters``, or by its
    filer, who stands first: a scrape goes by the filer, and one family's two
    schedules may share nobody else."""
    roster = _roster(statement)
    return any(sec_writer._rosters_match(roster, r) or (r and group_members._same_member(roster[0], r[0])) for r in rosters)


def _not_taken_yet(statement: dict, groups: list[dict]) -> bool:
    """A statement NEWER than every one its parties have here, about whichever
    class: no scrape has read it yet, and the next one takes it, as its filer's
    newest."""
    days = [g["day"] for g in groups if _same_family(statement, _rosters(g))]
    return bool(days) and statement["file_date"] > max(days)


def _passed_over(statement: dict, groups: list[dict], read: list[dict]) -> bool:
    """The newest word of its schedule, and no scrape takes it: a scrape reads
    each filer's newest statement, and the same parties have filed one since, or
    the same day, about another class (findings item 358). Bio-Rad's family files one schedule
    for Class A and one for Class B; the scrape read Class A's of December 2026,
    and Class B's of October 2025, 97.2 % of the votes of that class, was nowhere.

    A schedule beside the other one, not the other one under an earlier title:
    where a merger or a conversion gave the shares another letter, no statement
    about the new class is as old as those about the old. So one has to be, among
    the groups here or those ``read``, unless the graph has the group already."""
    day, title = statement["file_date"], statement.get("share_class")
    family = [g for g in groups if _same_family(statement, _rosters(g))]
    others = [g for g in family if of_another_class(title, g["share_class"])]
    own = [g for g in family if g not in others]
    if any(g["day"] >= day for g in own) or not any(g["day"] >= day for g in others):
        return False
    return bool(own) or any(g["day"] <= day for g in others) or any(
        s["file_date"] <= day and of_another_class(title, s.get("share_class")) and _same_family(statement, [_roster(s)])
        for s in read)


def _its_schedule(statement: dict, groups: list[dict], read: list[dict]) -> list[dict]:
    """The rows of the 13D/G feed that are this statement's schedule from its day back, newest first."""
    title, rows = statement.get("share_class"), {}
    for s in read:
        if s["file_date"] <= statement["file_date"] and not of_another_class(title, s.get("share_class")) \
                and _same_family(statement, [_roster(s)]):
            rows[s["entry"]["accession"]] = s["entry"]
    for g in groups:
        if g["entry"]["accession"] and not of_another_class(title, g["share_class"]) and _same_family(statement, _rosters(g)):
            rows[g["entry"]["accession"]] = g["entry"]
    return sorted(rows.values(), key=_newest, reverse=True)


def _newest(row: dict) -> tuple[str, str]:
    """The order statements are taken in: by the day, and on one day as EDGAR numbered them."""
    return row["file_date"], (row.get("entry") or row).get("accession") or ""


def _roster(statement: dict) -> list[str]:
    return [group_members._member_key(statement["investor_name"], statement.get("investor_cik")),
            *(group_members._member_key(m["name"], m.get("cik")) for m in statement["group_members"])]


def _told(statement: dict) -> sec_writer.GroupStatement:
    """A statement read, as the writer tells which schedule it is of."""
    return sec_writer.GroupStatement(statement["file_date"], _roster(statement), statement.get("continues") or [],
                                     statement.get("amendment_no"))


def write_group_history(owned_id: str, name: str, cik: str, source_id: str,
                        submissions: dict | None = None, anew: bool = False) -> dict:
    """Read the structured Schedule 13Ds on one company that no scrape took as
    a group's newest word, and write whom each names as members of its day.

    A company's list is read once: the day read up to stays on its node
    (`group_statements_read_until`), and the next call opens what was filed
    after it — ``anew`` reads all. A request lost to the network leaves the day
    where it was, and it never passes a statement no scrape has taken yet
    (`_not_taken_yet`): once a newer one of its filer is out, a scrape skips it,
    and only this pass can still read whom it names. A schedule no scrape reads
    at all, a family's about another class of shares, is written whole
    (`_passed_over`): its newest word as a scrape writes one, or the end of the
    holding when that word is an exit; the statements before it are its older
    ones. Returns {"groups", "read", "written"} — the groups, the statements
    opened, those found to be an older one of a group —, "schedules", those of
    another class, and "lost"."""
    from app.scraper.ownership_filings import _write_ownership_filings, write_older_group_statement
    groups = _groups_over(owned_id)
    out = {"groups": len(groups), "read": 0, "written": 0, "schedules": 0, "lost": 0}
    if not groups:
        return out
    with db.get_session() as session:
        node = session.run("MATCH (e:Entity {id: $id}) RETURN e.group_statements_read_until AS day",
                           id=owned_id).single()
    since = STRUCTURED_SINCE if anew else str((node or {}).get("day") or STRUCTURED_SINCE)[:10]
    held, exits = {g["entry"]["accession"] for g in groups}, []
    with sec_client.collect_lost_requests() as lost:
        entries = [e for e in table_pass._statements_since(cik, since, submissions)
                   if sec_writer._is_control_filing(e["form_type"]) and sec_13dg_xml._is_structured(e["form_type"])]
        opened = [e for e in entries if e["accession"] not in held]
        statements = sec_13dg.read_group_statements(name, cik, opened, exits=exits)
        out["read"] = len(opened)
        waiting = [s["file_date"] for s in statements if _not_taken_yet(s, groups)]
        read = statements + exits
        for statement in sorted(read, key=_newest, reverse=True):
            group = _group_of(statement, groups)
            exit_ = not (statement["stake_percent"] or statement["bloc_percent"] or statement.get("group_percent"))
            if group and not exit_:
                write_older_group_statement(group["id"], owned_id, statement, source_id, rosters=_rosters(group))
                group["statements"].append(_told(statement))
                out["written"] += 1
            elif not group and _passed_over(statement, groups, read):
                filings = sec_13dg.fetch_ownership_filings(name, cik, limit=1, entries=_its_schedule(statement, groups, read))
                _write_ownership_filings(owned_id, name, filings, source_id, [])
                groups = _with_the_new(groups, owned_id)
                out["schedules"] += len(filings)
    out["lost"] = len(lost)
    read_until = max((d for e in entries if (d := e["file_date"]) < min(waiting, default="9999")), default=None)
    if read_until and not lost:
        with db.get_session() as session:
            session.run("MATCH (e:Entity {id: $id}) SET e.group_statements_read_until = $day",
                        id=owned_id, day=read_until)
    if out["written"] or out["schedules"]:
        log.info("SEC: %s — %d older statement(s) of its 13D groups written, %d schedule(s) about another class, of %d read",
                 name, out["written"], out["schedules"], out["read"])
    return out


def write_group_histories(limit: int | None = None, anew: bool = False) -> dict:
    """`write_group_history` for every company a 13D group holds — after the
    statements around the tables are written, which bring groups of their own,
    and before the dedups, which fold the parties it writes. Returns
    {companies, groups, read, written, schedules, failed, lost, lines}."""
    from app.scraper.graph_writer import _ensure_source
    from app.scraper.sources import SEC_EDGAR_CREDIBILITY, SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL
    source_id = _ensure_source(SEC_EDGAR_SOURCE_NAME, SEC_EDGAR_SOURCE_URL, SEC_EDGAR_CREDIBILITY)
    with db.get_session() as session:
        companies = sorted({(r["id"], r["cik"], r["name"]) for r in session.run(
            """MATCH (:VotingGroup)-[:OWNS]->(e:Entity) WHERE e.sec_cik IS NOT NULL
               RETURN DISTINCT e.id AS id, e.sec_cik AS cik, e.name AS name""")})[:limit]
    out: dict = {"companies": len(companies), "groups": 0, "read": 0, "written": 0, "schedules": 0, "failed": 0, "lost": 0,
                 "lines": []}
    with sec_client.filer_records_for_a_pass():
        for eid, cik, name in companies:
            try:
                got = write_group_history(eid, name, cik, source_id, sec_client._submissions(cik), anew=anew)
            except Exception as exc:  # noqa: BLE001 — one company's statements lost are not the run's
                out["failed"] += 1
                log.warning("SEC: the older 13D statements on %s (CIK %s) not read: %s", name, cik, exc)
                continue
            for key in ("groups", "read", "written", "schedules", "lost"):
                out[key] += got[key]
            if got["written"]:
                out["lines"].append(f"{name}: {got['written']} older statement(s) of its 13D groups")
            if got["schedules"]:
                out["lines"].append(f"{name}: {got['schedules']} schedule(s) of a group about another share class")
    return out
