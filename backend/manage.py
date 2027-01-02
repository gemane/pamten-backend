#!/usr/bin/env python3
"""
Owlgraph management commands – run directly on the server.

Usage:
  python3 manage.py init-schema
  python3 manage.py sample-data                # invented companies for a developer's empty database
  python3 manage.py geocode [--limit N]
  python3 manage.py gleif-lei-cdf [options]   # GLEIF entities (golden copy)
  python3 manage.py gleif-rr [options]        # GLEIF relationships (golden copy)
  python3 manage.py gleif-repex [options]     # GLEIF reasons for reporting no parent
  python3 manage.py ch-psc-update [options]   # UK PSC incremental refresh (snapshot diff)
  python3 manage.py quality-report            # data quality as numbers
  python3 manage.py close-reported-by-parent  # end a subsidiary's 13D/G its parent's newer one replaces
  python3 manage.py ch-psc [options]          # Companies House PSC snapshot (UK ownership)
  python3 manage.py ch-company-data [options] # Companies House register (UK company names)
  python3 manage.py set-password EMAIL         # prompt for a new password for one account
  python3 manage.py sec-holdings CIK [--limit N] [--succeeds CIK]  # what a filer owns

Run inside a tmux session to keep running after SSH disconnect:
  tmux new -s import
  python3 manage.py gleif-lei-cdf --file /data/lei-cdf/gleif-lei2.json.zip --bulk-load
  Ctrl+B then D   (detach)
  tmux attach -t import   (reattach to check progress)
"""

import argparse
import sys

def _run_guarded_import(holder, fn, *, skip_ok=False):
    """Run an import under the cross-process DB import lock so no two imports write
    concurrently (which on top of a --bulk-load corrupts the load). If another import
    already holds the lock, the cron (skip_ok) skips cleanly; a manual run exits 1.
    A no-op when IMPORT_ORCHESTRATED is set — full-import.sh holds the lock itself."""
    from app.db.import_lock import ImportLocked, import_lock
    try:
        with import_lock(holder):
            return fn()
    except ImportLocked as exc:
        if skip_ok:
            print(f"{holder} skipped — {exc}")   # a full import (or another update) is running
            return None
        print(f"❌ {holder} refused — {exc}")
        sys.exit(1)

def cmd_gleif_succession(args):
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    from app.scraper.runner_imports import run_import_gleif_succession
    result = _run_guarded_import("gleif-succession",
        lambda: run_import_gleif_succession(local_file=args.file, limit=args.limit,
                                            only_leis=_only_ids(args),
                                            emit_leis_path=getattr(args, "emit_leis", None)))
    if result is not None:
        print(result)


def _args_gleif_succession(subparsers):
    """The arguments of `manage.py gleif-succession`."""
    # gleif-succession command
    p_succ = subparsers.add_parser('gleif-succession',
                                   help='Import GLEIF LEI-CDF succession (MERGED/DUPLICATE → SuccessorLEI) as SUCCEEDED_BY edges')
    p_succ.add_argument('--file', required=True, help='Path to a local LEI-CDF golden-copy .json/.zip')
    p_succ.add_argument('--limit', type=int, help='Max records to scan')
    p_succ.add_argument('--only-file', help='File of LEIs (one per line, # comments): only the successions touching them — the curated subset')
    p_succ.add_argument('--emit-leis', help='With --only-file: write the endpoints the subset lacked here (feed to gleif-lei-cdf --only-file to name them)')
    p_succ.set_defaults(func=cmd_gleif_succession)


def cmd_gleif_rr(args):
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    from app.scraper.runner_imports import run_import_gleif_rr
    result = _run_guarded_import("gleif-rr",
        lambda: run_import_gleif_rr(local_file=args.file, limit=args.limit,
                                    only_leis=_only_ids(args),
                                    emit_leis_path=getattr(args, "emit_leis", None)))
    if result is not None:
        print(result)


def _args_gleif_rr(subparsers):
    """The arguments of `manage.py gleif-rr`."""
    # gleif-rr command
    p_rr = subparsers.add_parser('gleif-rr',
                                 help='Import GLEIF RR-CDF direct/ultimate parents as direct/indirect OWNS edges')
    p_rr.add_argument('--file', required=True, help='Path to a local RR-CDF golden-copy .json/.zip')
    p_rr.add_argument('--limit', type=int, help='Max records to scan')
    p_rr.add_argument('--only', help='Comma-separated seed LEIs — import their whole corporate family')
    p_rr.add_argument('--only-file', help='File of seed LEIs (one per line, # comments) — their corporate family')
    p_rr.add_argument('--emit-leis', help='With --only: write the family LEIs here (feed to gleif-lei-cdf --only-file to name them)')

    p_rr.set_defaults(func=cmd_gleif_rr)


def cmd_gleif_rr_history(args):
    """GLEIF relationship history from the golden-copy archive (once, after
    the first full import): download one relationship file per month back to
    2018 → the intervals file → ended edges + lower-bound starts in the graph."""
    import os
    from datetime import date
    from app.scraper import gleif_rr_history as hist
    path = os.path.expanduser(args.intervals)
    if args.rebuild or not os.path.exists(path):
        start = hist.ARCHIVE_START
        if args.start:
            start = max(start, date.fromisoformat(f"{args.start}-01"))
        print(f"Downloading one GLEIF relationship file per month from {start:%Y-%m} "
              f"into {path} …")
        res = hist.build_history(path, start=start)
        print(f"Built {res['periods']:,} periods ({res['ended']:,} ended, {res['open']:,} open) "
              f"from {res['snapshots']} snapshots {res['first']} → {res['last']} "
              f"in {res['seconds']}s" + (f"; skipped: {', '.join(res['skipped'])}" if res['skipped'] else ""))
    else:
        header, _ = hist.read_intervals(path)
        snaps = header.get("snapshots") or []
        print(f"Using {path}: {len(snaps)} snapshots {snaps[:1]} → {snaps[-1:]}, built "
              f"{header.get('built_at', '?')[:10]} (--rebuild downloads again)")
    if args.download_only:
        return
    from app.scraper.graph_writer import _ensure_source
    from app.scraper.sources import BODS_GLEIF_CREDIBILITY, GLEIF_SOURCE_NAME, GLEIF_SOURCE_URL
    source_id = _ensure_source(GLEIF_SOURCE_NAME, GLEIF_SOURCE_URL, BODS_GLEIF_CREDIBILITY)
    result = _run_guarded_import("gleif-rr-history",
        lambda: hist.apply_history(path, source_id, BODS_GLEIF_CREDIBILITY, dry_run=args.dry_run))
    if result is not None:
        print(result)


def _args_gleif_rr_history(subparsers):
    """The arguments of `manage.py gleif-rr-history`."""
    p_rh = subparsers.add_parser('gleif-rr-history',
        help='GLEIF relationship history from the archive (once, after the first full import): '
             'ended relationships since 2018 and "at least since" starts')
    p_rh.add_argument('--intervals', default='~/data/gleif-rr-history.jsonl.gz',
                      help='The intervals file: built here if missing (or with --rebuild), '
                           'reused otherwise — so a re-apply after a rebuild downloads nothing')
    p_rh.add_argument('--rebuild', action='store_true', help='Download the archive again')
    p_rh.add_argument('--from', dest='start', metavar='YYYY-MM',
                      help='First month (default: the archive start, 2018-02)')
    p_rh.add_argument('--download-only', action='store_true', help='Build the intervals file, write nothing')
    p_rh.add_argument('--dry-run', action='store_true', help='Report what applying would write, write nothing')
    p_rh.set_defaults(func=cmd_gleif_rr_history)


def _apply_direct_db_url(args):
    """--db-url points the importer straight at ArcadeDB, bypassing a proxy that
    imposes a short read timeout (e.g. dev-db's 60s nginx). Removing that ceiling
    stops heavy flushes 504-ing and retrying — the main cause of a slow import."""
    url = getattr(args, "db_url", None)
    if url:
        from app.config import settings
        from app.db import arcadedb
        settings.ARCADEDB_URL = url
        arcadedb.close_client()   # drop the pooled client so it reconnects to url
        print(f"Using direct ArcadeDB URL: {url}")

def _only_ids(args):
    """Build the allow-list set from --only (comma list) and/or --only-file (one id per
    line, '#' comments allowed) — the curated test subset. None = import everything.
    Used to load a handful of test companies straight from the full golden-copy file."""
    ids: set[str] = set()
    inline = getattr(args, "only", None)
    if inline:
        ids.update(x.strip() for x in inline.split(",") if x.strip())
    path = getattr(args, "only_file", None)
    if path:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                tok = line.split("#", 1)[0].strip()
                if tok:
                    ids.add(tok)
    return ids or None

def cmd_ch_psc(args):
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    _apply_direct_db_url(args)
    from app.scraper.runner_imports import run_import_ch_psc
    result = _run_guarded_import("ch-psc",
        lambda: run_import_ch_psc(local_file=args.file, limit=args.limit,
                                  bulk_load=getattr(args, "bulk_load", False),
                                  batch_size=getattr(args, "batch_size", None) or 400,
                                  only_companies=_only_ids(args),
                                  digest_out=getattr(args, "digest_out", None)))
    if result is not None:
        print(result)


def _args_ch_psc(subparsers):
    """The arguments of `manage.py ch-psc`."""
    # ch-psc command (Companies House PSC snapshot — replaces UK PSC BODS)
    p_chp = subparsers.add_parser('ch-psc',
                                  help='Import a Companies House PSC snapshot (current UK beneficial ownership)')
    p_chp.add_argument('--file', required=True, help='Path to a local PSC snapshot .zip/.txt')
    p_chp.add_argument('--limit', type=int, help='Max records to scan')
    p_chp.add_argument('--bulk-load', action='store_true',
                       help='Drop secondary indexes during the load and rebuild after')
    p_chp.add_argument('--batch-size', type=int,
                       help='Records per flush (default 400). Lower it behind a short proxy timeout; raise it on a direct connection')
    p_chp.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_chp.add_argument('--only', help='Comma-separated company numbers to import (curated test subset)')
    p_chp.add_argument('--only-file', help='File of company numbers (one per line, # comments) to import')
    p_chp.add_argument('--digest-out',
                       help='Also write a digest of this snapshot here — the baseline the incremental `ch-psc-update` diffs against')
    p_chp.set_defaults(func=cmd_ch_psc)


def cmd_ch_psc_update(args):
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    _apply_direct_db_url(args)
    from app.scraper.runner_imports import run_ch_psc_update
    result = _run_guarded_import("ch-psc-update",
        lambda: run_ch_psc_update(
            local_file=args.file, digest=args.digest, limit=args.limit,
            batch_size=getattr(args, "batch_size", None) or 1000,
            only_existing=args.only_existing, max_churn_pct=args.max_churn_pct,
            force=args.force, dry_run=args.dry_run, rebuild_digest=args.rebuild_digest),
        skip_ok=True)   # driven by hand; a held lock is a skip, not a failure
    if result is not None:
        print(result)


def _args_ch_psc_update(subparsers):
    """The arguments of `manage.py ch-psc-update`."""
    # ch-psc-update command (incremental refresh by snapshot diff)
    p_pu = subparsers.add_parser('ch-psc-update',
                                 help='Refresh UK PSC incrementally by diffing today\'s snapshot against the last one applied')
    p_pu.add_argument('--file', default='/home/administrator/data/companies-house-psc/psc-snapshot.zip',
                      help='PSC snapshot .zip/.txt (default: the standard data path)')
    p_pu.add_argument('--digest', help='Baseline digest (default: psc-digest.tsv.gz beside --file)')
    p_pu.add_argument('--limit', type=int, help='Max records to scan (a spot check; never advances the checkpoint fully)')
    p_pu.add_argument('--batch-size', type=int, help='Records per probe/flush (default 1000)')
    p_pu.add_argument('--only-existing', dest='only_existing', default=None,
                      action=argparse.BooleanOptionalAction,
                      help='Refresh only companies already in this database. Defaults ON when '
                           'the PSC baseline here is a subset (refreshing it whole would drag '
                           'in the rest of the register) and OFF after a full load')
    p_pu.add_argument('--max-churn-pct', type=float, default=5.0,
                      help='Refuse if more than this %% of records moved, scaled by the gap in '
                           'days (default 5.0). A snapshot diff can rewrite the whole graph if '
                           'something upstream shifts')
    p_pu.add_argument('--force', action='store_true', help='Override the churn and staleness guards')
    p_pu.add_argument('--dry-run', action='store_true', help='Report the diff, write nothing')
    p_pu.add_argument('--rebuild-digest', action='store_true',
                      help='Rewrite the baseline digest from this snapshot and exit — FORFEITS any changes since the last applied one')
    p_pu.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_pu.set_defaults(func=cmd_ch_psc_update)


def cmd_ch_officers(args):
    """Read the serving officers of the UK companies in the graph from the
    Companies House API and write them as seats (manual; needs the API key)."""
    _apply_direct_db_url(args)
    from app.scraper.ch_officers import run_ch_officers
    only = [n for n in (args.company or "").split(",") if n.strip()] or None
    res = run_ch_officers(only=only, limit=args.limit, dry_run=args.dry_run, history=args.history)
    if res["status"] == "no_api_key":
        print("ch-officers reads the Companies House API: set COMPANIES_HOUSE_API_KEY "
              "(developer.company-information.service.gov.uk, a REST key of a live application)")
        sys.exit(1)
    if res["status"] == "disabled":
        print("The source 'Companies House officers' is switched off in the Scraper panel — nothing read")
        sys.exit(1)
    verb = "would write" if args.dry_run else "wrote"
    print(f"Companies House officers: {res['read']} of {res['companies']} companies read "
          f"({res['unknown']} unknown to the register, {res['failed']} failed); {verb} {res['written']} seats, "
          f"ended {res['ended']}; "
          + (f"{verb} {res['past']} past seats of {res['resigned']} resigned officers; left out "
             if args.history else f"left out {res['resigned']} resigned, ")
          + f"{res['corporate']} corporate, {res['secretaries']} secretaries, "
          f"{res['unreadable']} unreadable; {res['names_asked']} names with a title part asked for their split")
    if res["failed"]:
        sys.exit(1)


def _args_ch_officers(subparsers):
    """The arguments of `manage.py ch-officers`."""
    # ch-officers command (Companies House register of officers)
    p_cho = subparsers.add_parser(
        'ch-officers',
        help="Read the serving officers (directors and LLP members; no secretaries) of the UK companies "
             "in the graph from the Companies House API and write them as seats; a seat whose "
             "holder has resigned since is ended on the register's date. Manual; needs "
             "COMPANIES_HOUSE_API_KEY")
    p_cho.add_argument('--company', help='Only these company numbers (comma-separated)')
    p_cho.add_argument('--limit', type=int, help='Only the first N companies (a trial run)')
    p_cho.add_argument('--dry-run', action='store_true', help='Read and count, write nothing')
    p_cho.add_argument('--history', action='store_true',
                       help='Also write every resigned person as a closed seat (appointed on to resigned on); '
                            'off by default — the serving officers only')
    p_cho.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_cho.set_defaults(func=cmd_ch_officers)


def cmd_sec_name_list(args):
    """Download EDGAR's bulk name list and build the local index the person
    lookup reads (findings item 135) — one of the bulk downloads, so a rebuild
    or an import day starts with today's list instead of fetching it inside
    the first scrape. The lookup refreshes it by itself once it is a day old."""
    import os
    import time
    from app.config import settings
    from app.scraper import sec_names
    if not settings.SEC_NAME_LIST_DIR:
        print("sec-name-list: set SEC_NAME_LIST_DIR to the directory that keeps the index "
              "(a persistent disk; not on Render)")
        sys.exit(1)
    path = os.path.join(settings.SEC_NAME_LIST_DIR, sec_names.INDEX_FILE)
    fresh = os.path.exists(path) and time.time() - os.path.getmtime(path) < sec_names.MAX_AGE_HOURS * 3600
    if fresh and not args.force:
        print(f"EDGAR name list: {sec_names.count(path):,} names, less than a day old — kept ({path})")
        return
    before = os.stat(path).st_mtime_ns if os.path.exists(path) else None
    got = sec_names.index_path(force=True)
    if not got or os.stat(got).st_mtime_ns == before:
        print("EDGAR name list: the download failed"
              + ("; the index at hand is kept" if got else " and there is no index — the live search will be asked"))
        sys.exit(1)
    print(f"EDGAR name list: {sec_names.count(got):,} names downloaded ({got})")


def _args_sec_name_list(subparsers):
    """The arguments of `manage.py sec-name-list`."""
    # sec-name-list command (EDGAR's bulk name list → the local index)
    p_snl = subparsers.add_parser(
        'sec-name-list',
        help="Download EDGAR's bulk name list (every filer name with its CIK, ~40 MB) and build the "
             "local index a person's name search reads; needs SEC_NAME_LIST_DIR. Skips a list less "
             "than a day old")
    p_snl.add_argument('--force', action='store_true', help='Download even if the index is less than a day old')
    p_snl.set_defaults(func=cmd_sec_name_list)


def cmd_ch_company_data(args):
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    _apply_direct_db_url(args)
    from app.scraper.runner_imports import run_import_basic_company_data
    result = _run_guarded_import("ch-company-data",
        lambda: run_import_basic_company_data(local_file=args.file, limit=args.limit,
                                              bulk_load=getattr(args, "bulk_load", False),
                                              batch_size=getattr(args, "batch_size", None) or 400,
                                              only_companies=_only_ids(args)))
    if result is not None:
        print(result)


def _args_ch_company_data(subparsers):
    """The arguments of `manage.py ch-company-data`."""
    # ch-company-data command (Companies House register — names/addresses for PSC companies)
    p_chc = subparsers.add_parser('ch-company-data',
                                  help='Enrich UK companies with names/addresses from a Companies House BasicCompanyData snapshot')
    p_chc.add_argument('--file', required=True, help='Path to a local BasicCompanyData .zip')
    p_chc.add_argument('--limit', type=int, help='Max rows to scan')
    p_chc.add_argument('--bulk-load', action='store_true',
                       help='Drop secondary indexes during the load and rebuild after')
    p_chc.add_argument('--batch-size', type=int,
                       help='Rows per flush (default 400). Lower it behind a short proxy timeout; raise it on a direct connection')
    p_chc.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_chc.add_argument('--only', help='Comma-separated company numbers to import (curated test subset)')
    p_chc.add_argument('--only-file', help='File of company numbers (one per line, # comments) to import')
    p_chc.set_defaults(func=cmd_ch_company_data)


def cmd_gleif_lei_cdf(args):
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    from app.scraper.runner_imports import run_import_gleif_lei_cdf
    result = _run_guarded_import("gleif-lei-cdf",
        lambda: run_import_gleif_lei_cdf(
            local_file=args.file, limit=args.limit,
            filter_jurisdiction=args.jurisdiction, bulk_load=getattr(args, "bulk_load", False),
            only_leis=_only_ids(args)))
    if result is not None:
        print(result)


def _args_gleif_lei_cdf(subparsers):
    """The arguments of `manage.py gleif-lei-cdf`."""
    # gleif-lei-cdf command (entities from the golden copy — replaces GLEIF BODS)
    p_lei = subparsers.add_parser('gleif-lei-cdf',
                                  help='Import GLEIF entities from the LEI-CDF golden copy (name/country/address)')
    p_lei.add_argument('--file', required=True, help='Path to a local LEI-CDF golden-copy .json/.zip')
    p_lei.add_argument('--limit', type=int, help='Max records to scan')
    p_lei.add_argument('--jurisdiction', help='Country code filter, e.g. AT')
    p_lei.add_argument('--bulk-load', action='store_true',
                       help='Drop secondary indexes during the load and rebuild after (faster on the full 3.4M)')
    p_lei.add_argument('--only', help='Comma-separated LEIs to import (curated test subset)')
    p_lei.add_argument('--only-file', help='File of LEIs (one per line, # comments) to import')
    p_lei.set_defaults(func=cmd_gleif_lei_cdf)


def cmd_gleif_repex(args):
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    _apply_direct_db_url(args)
    from app.scraper.runner_imports import run_import_gleif_repex
    result = _run_guarded_import("gleif-repex",
        lambda: run_import_gleif_repex(local_file=args.file, limit=args.limit))
    if result is not None:
        print(result)


def _args_gleif_repex(subparsers):
    """The arguments of `manage.py gleif-repex`."""
    # gleif-repex command (why a company reports no parent)
    p_rx = subparsers.add_parser('gleif-repex',
                                 help='Import GLEIF reporting exceptions — the published reasons companies give for naming no parent')
    p_rx.add_argument('--file', required=True, help='Path to a local repex golden-copy .json/.zip')
    p_rx.add_argument('--limit', type=int, help='Max records to scan')
    p_rx.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_rx.set_defaults(func=cmd_gleif_repex)


def cmd_merge_entities(args):
    """Fold one entity into another by hand (maintenance.merge_entities_by_id):
    for a pair the automatic dedup cannot see — no shared hard id — that a
    human has judged to be one company. The survivor's values win, its gaps
    fill from the loser, edges and claims move, a forwarding address is left.
    Refused on a keep-separate mark. Dry run unless --apply."""
    from app.scraper.maintenance import merge_entities_by_id
    try:
        res = merge_entities_by_id(args.keep, args.dead, apply=args.apply)
    except ValueError as exc:
        print(f"refused: {exc}")
        sys.exit(1)
    verb = "merged" if args.apply else "would merge (dry run — add --apply)"
    print(f"{res['dead']['name']!r} ({res['dead']['id']}) {verb} into {res['keep']['name']!r} ({res['keep']['id']})")
    print(f"  carried onto the survivor: {', '.join(res['carried']) or 'nothing (every field already set)'}")
    print(f"  edges to move: {res['edges']}, claims to re-key: {res['claims']}")
    if args.apply:
        print(f"  moved {res['migrated']} edges; the old id forwards to the survivor")
        if res["keep"].get("now_id") not in (None, res["keep"]["id"]):
            print(f"  the survivor now carries a better hard id: {res['keep']['now_id']} (both old ids forward)")


def _args_merge_entities(subparsers):
    """The arguments of `manage.py merge-entities`."""
    # dedupe-entities command (cross-source merge by shared external id)
    p_me = subparsers.add_parser('merge-entities',
        help="Fold one entity into another by hand — a pair with no shared hard id that a human judged "
             "one company (2026-10-25). Refused on a keep-separate mark. Dry run unless --apply")
    p_me.add_argument('--keep', required=True, help='Id of the entity that survives')
    p_me.add_argument('--dead', required=True, help='Id of the entity folded into it and deleted')
    p_me.add_argument('--apply', action='store_true', help='Merge (default: show what would move)')
    p_me.set_defaults(func=cmd_merge_entities)


def cmd_dedupe_entities(args):
    """Merge entities that share a hard external id (LEI / Companies House / SEC CIK /
    Wikidata) — the cross-source merge, no name match or Wikidata hub needed. Run after
    importing overlapping sources (e.g. GLEIF + PSC for UK companies)."""
    _apply_direct_db_url(args)
    from app.scraper.maintenance import deduplicate_entities
    res = deduplicate_entities(limit=getattr(args, "limit", None))
    for b in res.get("lei_bridged") or []:
        # two bridges: an EDGAR filer by its filings, a corporate PSC by its registers' words
        if b.get("psc_id"):
            print(f"  {b['name']}: PSC node {b['psc_id']} takes LEI {b['lei_id']} ({b['evidence']})")
        else:
            print(f"  {b['name']}: CIK node {b['cik_id']} takes LEI {b['lei_id']} ({b['source_url']})")
    print(f"Merged {res['entities_merged']} entities across "
          f"{res['groups_processed']} shared-id groups; {res.get('remaining', 0)} groups remaining")


def _args_dedupe_entities(subparsers):
    """The arguments of `manage.py dedupe-entities`."""
    p_de = subparsers.add_parser('dedupe-entities',
        help='Merge entities sharing a hard external id (LEI / CH number / SEC CIK / Wikidata); '
             'first joins an LEI-only node to a CIK-only filer of its name when the filer\'s own '
             'filings state the LEI (needs SEC scraping enabled)')
    p_de.add_argument('--limit', type=int, help='Max shared-id groups to process (default: all)')
    p_de.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_de.set_defaults(func=cmd_dedupe_entities)


def _hard_id_person_ids() -> list[str]:
    """The persons a scrape wrote: those carrying a SEC CIK or a Wikidata item."""
    from app.db.arcadedb import run_sql
    return [r["id"] for r in run_sql(
        "SELECT id FROM Person WHERE sec_cik IS NOT NULL OR wikidata_id IS NOT NULL") or []]


def cmd_dedupe_persons(args):
    """Merge the persons two sources wrote as two nodes — the net under the
    post-scrape dedup. That dedup sees only the persons one scrape touched, plus
    what it can fetch for them, so a twin an earlier scrape wrote under another
    spelling can stay. The docs promised "the periodic full scan" for those and
    nothing ran one: the 2026-11-04 rebuild left Wikidata's "Lachlan Murdoch"
    beside EDGAR's "Lachlan K. Murdoch", a pair the scan rates high at once
    (findings item 55). Full scan by default — a second for 1,500 persons, but it
    loads every person, so on a graph carrying the UK PSC's millions
    `--scraped-only` seeds the scoped scan from the persons with a hard id
    instead (188 s for 1,480 on dev, the same groups). High-confidence groups
    merge; the rest are reported for review, as after a scrape."""
    _apply_direct_db_url(args)
    from app.person_dedup import ScanTooLarge, deduplicate_high_confidence
    seeds = _hard_id_person_ids() if getattr(args, "scraped_only", False) else None
    dry = getattr(args, "dry_run", False)
    try:
        res = deduplicate_high_confidence(apply=not dry, seed_ids=seeds)
    except ScanTooLarge as exc:
        print(str(exc))
        sys.exit(1)
    for g in res["merged"]:
        print(f"  {g['keep_name']} ({g['keep_id']}) takes {', '.join(g['merged'])}")
    # a merge can make the next pair mergeable, so the run repeats its scan
    # while a pass merges anything (findings item 145)
    passes = res.get("merging_passes", 1)
    print(f"{'Would merge' if dry else 'Merged'} {res['merged_count']} persons across "
          f"{len(res['merged'])} groups{f' in {passes} passes' if passes > 1 else ''}; "
          f"{res['review_count']} groups need review")


def _args_dedupe_persons(subparsers):
    """The arguments of `manage.py dedupe-persons`."""
    p_dp = subparsers.add_parser('dedupe-persons',
        help='Merge the persons two sources wrote as two nodes — same name, a shared company or '
             'birth date, high confidence only; the rest is reported for review. The net under the '
             'post-scrape dedup, which sees only what one scrape touched')
    p_dp.add_argument('--scraped-only', action='store_true',
                      help='Seed from the persons with a SEC CIK or Wikidata item instead of scanning '
                           'everyone — bounded on a graph with millions of register persons')
    p_dp.add_argument('--dry-run', action='store_true', help='Report what would merge; change nothing')
    p_dp.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_dp.set_defaults(func=cmd_dedupe_persons)


def cmd_prove_persons(args):
    """Join the persons a filing proves to be one (findings item 276): of the pairs `dedupe-persons` leaves
    to a human, those where a filing of one company gives the person a post at the other. Reads EDGAR."""
    _apply_direct_db_url(args)
    from app.config import settings
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print("prove-persons reads EDGAR: set SCRAPER_ENABLED=true and "
              "SCRAPER_SEC_EDGAR_ENABLED=true to run it")
        sys.exit(1)
    from app.person_dedup import ScanTooLarge
    from app.scraper.person_proof import join_proved_persons
    try:
        res = join_proved_persons(apply=not args.dry_run, max_pairs=args.limit,
                                  seed_ids=_hard_id_person_ids() if args.scraped_only else None)
    except ScanTooLarge as exc:
        print(str(exc))
        sys.exit(1)
    for p in res["proved"]:
        print(f"  {p['keep_name']} ({p['keep_id']}) {'would take' if args.dry_run else 'takes'} {p['name']}: "
              f"{p['form']} of {p['filed']}, {p['url']}")
        print(f"      {p['quote']}")
    print(f"{'Would join' if args.dry_run else 'Joined'} {len(res['proved'])} persons a filing names with both companies "
          f"({res['asked']} pairs asked about, {res['lost']} lost to the network, {res['left']} left for the next run)"
          + (f"; the duplicate check joined {res['followed']} more with them" if res["followed"] else ""))


def _args_prove_persons(subparsers):
    """The arguments of `manage.py prove-persons`."""
    from app.scraper.person_proof import MAX_PAIRS
    p_pp = subparsers.add_parser('prove-persons',
        help='Join two entries of one name at two companies where a filing of either company gives the '
             'person a post at the other; the merge log keeps the filing. Asks about the pairs '
             'dedupe-persons leaves to a human. Reads EDGAR: needs the scraper flags on')
    p_pp.add_argument('--limit', type=int, default=MAX_PAIRS, help=f'Pairs asked about in one run (default {MAX_PAIRS})')
    p_pp.add_argument('--scraped-only', action='store_true',
                      help='Seed from the persons with a SEC CIK or Wikidata item instead of scanning everyone')
    p_pp.add_argument('--dry-run', action='store_true', help='Ask and report; change nothing')
    p_pp.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_pp.set_defaults(func=cmd_prove_persons)


def cmd_undo_person_merge(args):
    """Split a merged person back into the two it was made of (findings item
    123), from the pictures the merge stored. Without an id: the merges that
    can be undone, newest first. What the merge moved or filled goes back; what
    was written to the merged person since stays with the kept one and is
    printed, because nothing says whose it is. The two are marked keep-separate."""
    _apply_direct_db_url(args)
    from app import merge_undo
    if not args.snapshot_id:
        rows = merge_undo.snapshots(limit=args.limit, open_only=True)
        for r in rows:
            print(f"  {r['id']}  {str(r.get('at'))[:16]}  {r.get('keep_name')} ({r.get('survivor_id')}) "
                  f"took {r.get('dup_name')} ({r.get('dup_id')}) — {r.get('reason')}")
        print(f"{len(rows)} merges can be undone")
        return
    try:
        rep = merge_undo.split(args.snapshot_id)
    except ValueError as exc:
        print(f"❌ {exc}")
        sys.exit(1)
    print(f"Two persons again: {rep['kept_id']} and {rep['restored_id']}")
    print(f"  fields restored on the kept one: {', '.join(rep['fields_restored']) or 'none'}")
    print(f"  edges: {rep['edges_moved']} moved back, {rep['edges_recreated']} drawn again, "
          f"{rep['edges_restored']} restored; claims: {rep['claims_moved']} moved back, "
          f"{rep['claims_recreated']} written again; stake rows {rep['stakes_moved']}, "
          f"references {rep['references_moved']}")
    for line in rep["not_restored"]:
        print(f"  NOT restored (the other end is gone): {line}")
    if rep["written_since"]:
        print(f"  written since the merge, left with {rep['kept_id']} — check whose they are:")
        for line in rep["written_since"]:
            print(f"    {line}")


def _args_undo_person_merge(subparsers):
    """The arguments of `manage.py undo-person-merge`."""
    p_um = subparsers.add_parser('undo-person-merge',
        help='Split a merged person back into two from the pictures the merge stored; '
             'without an id, list the merges that can be undone')
    p_um.add_argument('snapshot_id', nargs='?', help="The merge's snapshot id (see the list)")
    p_um.add_argument('--limit', type=int, default=50, help='How many merges to list')
    p_um.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_um.set_defaults(func=cmd_undo_person_merge)


def cmd_gleif_isin_bridge(args):
    """The securities bridge (findings item 71): an EDGAR issuer's CUSIP -> its US
    ISIN -> GLEIF's daily LEI-ISIN file -> the issuer's LEI. Dry run unless --apply;
    --apply takes the import lock (it merges nodes). Needs
    the GLEIF source on (its catalogue switch)."""
    _apply_direct_db_url(args)
    from app.scraper import gleif_isin

    def go():
        return gleif_isin.run(apply_writes=args.apply, path=args.file, allow_stale=args.allow_stale,
                              directory=args.dir)
    try:
        res = _run_guarded_import("gleif-isin-bridge", go) if args.apply else go()
    except PermissionError as exc:
        print(f"❌ {exc}")
        sys.exit(1)
    if res is None:
        return
    plan = res["plan"]
    for r in plan["joins"]:
        print(f"  join   {r['id']} ({r['name']}) <-> {r['lei_node']} ({r.get('lei_node_name')}) by {r['isin']}")
    for r in plan["attaches"]:
        print(f"  attach {r['id']} ({r['name']}) takes LEI {r['lei']} by {r['isin']}")
    for r in plan["umbrellas"]:
        print(f"  skip   {r['id']} ({r['name']}): its CUSIPs map to {len(r['leis'])} LEIs (an umbrella)")
    for r in plan["contradictions"]:
        print(f"  skip   {r['id']} ({r['name']}): {r['why']}")
    for r in plan["kept_apart"]:
        print(f"  skip   {r['id']} ({r['name']}): kept apart from {r['lei_node']}")
    for r in (res.get("written") or {}).get("skipped", []):
        print(f"  not written {r['id']} ({r['name']}): {r['why']}")
    verb = "Wrote" if args.apply else "Would write"
    print(f"{res['file']} ({res['day']}): {res['nodes']} nodes with a CUSIP - {res['confirmed']} confirmed, "
          f"{res['joins']} joins, {res['attaches']} attaches, {res['umbrellas']} umbrellas, "
          f"{res['contradictions']} contradictions, {res['kept_apart']} kept apart, {res['unmapped']} unmapped. "
          f"{verb} {res['joins'] + res['attaches']}.")


def _args_gleif_isin_bridge(subparsers):
    """The arguments of `manage.py gleif-isin-bridge`."""
    # gleif-isin-bridge command (the securities bridge, findings item 71)
    p_gi = subparsers.add_parser('gleif-isin-bridge',
                                 help="Join EDGAR issuers to their LEI through GLEIF's LEI-ISIN file "
                                      "(CUSIP -> US ISIN -> LEI). Dry run unless --apply")
    p_gi.add_argument('--apply', action='store_true', help='Write the joins (default: report what would be written)')
    p_gi.add_argument('--file', help="A local isin-lei-YYYYMMDDTHHMMSS.zip instead of downloading GLEIF's newest")
    p_gi.add_argument('--allow-stale', dest='allow_stale', action='store_true',
                      help='Use a file older than three days')
    p_gi.add_argument('--dir', help='Where GLEIF\'s file is kept (default ~/.cache/gleif-isin; '
                      'the production container passes /data/gleif-isin, its home is gone with the container)')
    p_gi.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_gi.set_defaults(func=cmd_gleif_isin_bridge)


def cmd_audit_registers(args):
    """Scan the LEI-CDF golden copy and write the general-register map.

    Data, not code: the map is committed so the PSC importer keys a Dutch or
    Swedish controller by the register its country's companies demonstrably
    use, without a hand rule per country. Re-run when the golden copy or the
    RA table changes; the JSON carries the audit (share, count, shapes,
    runner-up) so every entry can be re-checked."""
    from app.scraper.register_audit import audit_registers, write_audit
    res = audit_registers(args.file, min_share=args.min_share, min_records=args.min_records)
    write_audit(res, args.out)
    print(f"scanned {res['records_scanned']:,} records: {len(res['countries'])} countries mapped, "
          f"{len(res['rejected'])} rejected -> {args.out}")
    for c, e in sorted(res["countries"].items()):
        print(f"  {c}: {e['code']} {e['share']:.1%} of {e['records']:,} | shapes {e['shapes']}")
    split = {c: e for c, e in res["rejected"].items() if e["records"] >= args.min_records}
    if split:
        print("rejected (enough records, no dominant register):")
        for c, e in sorted(split.items(), key=lambda kv: -kv[1]["records"])[:15]:
            print(f"  {c}: {e['code']} {e['share']:.1%} of {e['records']:,}, {e['registers_seen']} registers")


def _args_audit_registers(subparsers):
    """The arguments of `manage.py audit-registers`."""
    # audit-registers command (the general-register map, from the LEI-CDF golden copy)
    p_ar = subparsers.add_parser('audit-registers',
        help='Measure which register each country\'s companies sit on (GLEIF LEI-CDF) '
             'and write the general-register map the PSC importer keys foreign controllers by')
    p_ar.add_argument('--file', required=True, help='LEI-CDF golden copy (.json or .zip)')
    p_ar.add_argument('--out', default='app/scraper/data/general_registers.json',
                      help='Output JSON (default: the shipped map)')
    p_ar.add_argument('--min-share', type=float, default=0.90,
                      help='Dominant register\'s minimum share of a country\'s GENERAL entities')
    p_ar.add_argument('--min-records', type=int, default=200,
                      help='Minimum GENERAL entities a country needs to be mapped')
    p_ar.set_defaults(func=cmd_audit_registers)


def cmd_audit_psc_registers(args):
    """Coverage of the register rules over a real PSC snapshot, per country,
    with the phrasings the unkeyed controllers used — the next aliases."""
    from app.scraper.register_audit import audit_psc_registers
    res = audit_psc_registers(args.file, top=args.top)
    print(f"corporate controllers {res['corporate']:,}; foreign {res['foreign']:,}; "
          f"with a number {res['with_number']:,}; keyed {res['keyed']:,} "
          f"({res['keyed'] / max(res['with_number'], 1):.1%}) by rule {res['by_rule']}")
    print(f"{'country':8} {'number':>7} {'named':>6} {'sole':>5} {'place':>6} {'format':>6} {'general':>7} {'unkeyed':>7}  unkeyed phrasings")
    for c, e in res["countries"].items():
        print(f"{c:8} {e['with_number']:>7,} {e['named']:>6,} {e['sole']:>5,} {e['place']:>6,} "
              f"{e['format']:>6,} {e['general']:>7,} {e['unkeyed']:>7,}  {e['unkeyed_phrasings'][:4]}")


def _args_audit_psc_registers(subparsers):
    """The arguments of `manage.py audit-psc-registers`."""
    p_apr = subparsers.add_parser('audit-psc-registers',
        help='Measure, on a Companies House PSC snapshot, which register rule keys each '
             'foreign corporate controller — and the phrasings the unkeyed ones used')
    p_apr.add_argument('--file', required=True, help='PSC snapshot (.zip)')
    p_apr.add_argument('--top', type=int, default=40, help='Countries to list')
    p_apr.set_defaults(func=cmd_audit_psc_registers)


def cmd_mark_shortcuts(args):
    """Flag GLEIF ultimate-parent OWNS edges that duplicate a path the graph already
    draws, so the renderer can omit them. Run after every import: a delta that retires
    a direct edge turns a redundant shortcut into the only link to a company, and only
    a re-run notices."""
    _apply_direct_db_url(args)
    from app.scraper.maintenance import mark_ownership_shortcuts
    res = mark_ownership_shortcuts(limit=getattr(args, "limit", None))
    print(f"Processed {res['parents_processed']}/{res['parents_total']} parents; "
          f"{res['marked_redundant']} marked redundant, "
          f"{res['marked_load_bearing']} load-bearing, "
          f"{res['unchanged']} unchanged; {res['remaining']} parents remaining")


def _args_mark_shortcuts(subparsers):
    """The arguments of `manage.py mark-shortcuts`."""
    # mark-shortcuts command (flag redundant ultimate-parent edges for the renderer)
    p_ms = subparsers.add_parser('mark-shortcuts',
        help='Flag GLEIF ultimate-parent OWNS edges that duplicate an existing path')
    p_ms.add_argument('--limit', type=int, help='Max parents to process (default: all)')
    p_ms.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_ms.set_defaults(func=cmd_mark_shortcuts)


def cmd_gleif_update(args):
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    _apply_direct_db_url(args)
    from app.scraper.runner_imports import run_gleif_update
    result = _run_guarded_import("gleif-update",
        lambda: run_gleif_update(interval=args.interval, lei_file=args.lei_file,
                                 rr_file=args.rr_file, limit=args.limit,
                                 only_existing=args.only_existing,
                                 repex_file=args.repex_file),
        skip_ok=True)   # the cron rides on top of full-import → skip, don't error
    if result is not None:
        print(result)


def _args_gleif_update(subparsers):
    """The arguments of `manage.py gleif-update`."""
    # gleif-update command (retirement-aware daily delta on top of the full load)
    p_gu = subparsers.add_parser('gleif-update',
                                 help='Apply a GLEIF delta update (daily refresh: new/changed entities, merges, and closed relationships)')
    p_gu.add_argument('--interval', default='auto',
                      choices=['auto', 'IntraDay', 'LastDay', 'LastWeek', 'LastMonth'],
                      help='Delta window to fetch. Default "auto" = gap-aware: pick the '
                           'smallest window covering any missed runs since the last one')
    p_gu.add_argument('--lei-file', help='Use a local LEI-CDF delta .json/.zip instead of fetching')
    p_gu.add_argument('--rr-file', help='Use a local RR-CDF delta .json/.zip instead of fetching')
    p_gu.add_argument('--repex-file', help='Use a local reporting-exceptions delta .json/.zip instead of fetching')
    p_gu.add_argument('--limit', type=int, help='Max records to scan (per file)')
    p_gu.add_argument('--only-existing', dest='only_existing', default=None,
                      action=argparse.BooleanOptionalAction,
                      help='Refresh only companies already in this database, ignoring '
                           'records for the rest of the world. Defaults to ON when the '
                           'GLEIF baseline here is a curated subset (a whole delta would '
                           'bury it rather than refresh it) and OFF after a full load')
    p_gu.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_gu.set_defaults(func=cmd_gleif_update)


def cmd_import_lock(args):
    _apply_direct_db_url(args)
    from app.db import import_lock
    if args.action == "status":
        print(import_lock.status())
    elif args.action == "release":
        import_lock.release()
        print("import lock released")
    elif args.action == "acquire":
        try:
            import_lock.acquire(args.holder or "manual")
        except import_lock.ImportLocked as exc:
            print(f"cannot acquire: {exc}")
            sys.exit(1)
        print(f"import lock acquired: {import_lock.status()}")


def _args_import_lock(subparsers):
    """The arguments of `manage.py import-lock`."""
    # import-lock command (inspect/manage the cross-process import lock)
    p_lock = subparsers.add_parser('import-lock',
                                   help='Cross-process import lock: status / acquire / release (manual recovery)')
    p_lock.add_argument('action', choices=['status', 'acquire', 'release'])
    p_lock.add_argument('--holder', help='Holder label for acquire (default: manual)')
    p_lock.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_lock.set_defaults(func=cmd_import_lock)


def cmd_flag_nominees(args):
    from app.scraper.maintenance import flag_nominee_entities
    result = flag_nominee_entities()
    print(f"Flagged {result['flagged']} nominee/custodian entities "
          f"(of {result['candidates']} name candidates)")


def _args_flag_nominees(subparsers):
    """The arguments of `manage.py flag-nominees`."""
    # flag-nominees command
    p_nom = subparsers.add_parser('flag-nominees',
                                  help='Flag nominee/custodian entities (holders of record) by name')
    p_nom.set_defaults(func=cmd_flag_nominees)


def cmd_mark_stale(args):
    """Mark community-tier OWNS edges nothing has confirmed in --days as stale."""
    _apply_direct_db_url(args)
    from app.scraper.maintenance import mark_not_restated, mark_stale_ownership
    res = mark_stale_ownership(days=args.days)
    print(f"Marked {res['marked']} stale, cleared {res['cleared']} "
          f"(of {res['community_edges']} community-tier edges; cutoff {res['cutoff'][:10]})")
    res = mark_not_restated()
    print(f"Schedule 13D/G not restated, or an ownership table outdated: marked {res['marked']}, cleared {res['cleared']} "
          f"(of {res['judged']} open holdings of either; windows {res['windows']} days from the filing date); "
          f"{res['as_filed']} state the percentage reported then, no longer one of a newer share total")


def _args_mark_stale(subparsers):
    """The arguments of `manage.py mark-stale`."""
    # mark-stale command
    p_ms = subparsers.add_parser('mark-stale',
                                 help='Mark community-tier OWNS edges unconfirmed for --days as stale (dimmed, never deleted); register-tier and register-vouched edges are exempt. Also dims a Schedule 13D/G holding whose last statement is older than its restatement window (13G filed before 2024: 15 months; 13D and a 13G filed since 2024: 5 years), and a row of an ownership table filed more than 18 months ago')
    p_ms.add_argument('--days', type=int, default=180,
                      help='Confirmation age that counts as stale (default 180)')
    p_ms.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_ms.set_defaults(func=cmd_mark_stale)


def cmd_mark_own_lists(args):
    """Ask the holders' own quarterly lists (Form 13F) about each holding by a statement, whether it speaks for
    today no more or is only older than the list: the newest count beside it, or its end; and about what a statement in
    force leaves out or counts too much (app/scraper/own_lists.py). Reads EDGAR."""
    _apply_direct_db_url(args)
    from app.config import settings
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print("The SEC EDGAR scraper is disabled (SCRAPER_ENABLED, SCRAPER_SEC_EDGAR_ENABLED): nothing read, nothing changed")
        return
    from app.scraper import own_lists
    res = own_lists.mark_all(dry_run=args.dry_run, holder=args.holder)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"Asked the quarterly lists of {res['holders']} holder(s) about {res['asked']} holding(s): "
          f"{res['set'] + res['kept']} named there ({res['kept']} as before, {res['there']} with a report as new as the list), "
          f"{res['ended']} ended, {res['cleared']} dimmed again; "
          + "".join(f"{n} {why}, " for why, n in res["left"].most_common())
          + f"{res['failed']} not read{' — dry run, nothing written' if args.dry_run else ''}")
    print(f"{res['in_force']} holding(s) by a statement in force have a list of a later day: {res['newer']} with its count "
          f"({res['newer_changed']} changed), {res['gone']} ended"
          + "".join(f"; {n} {why}" for why, n in res["stand"].most_common()))
    print(f"{res['two_classes']} companies have more than one class of shares that is traded: the lists say what {res['beside']} "
          f"holding(s) there have of the others ({res['changed']} changed)")
    print(f"{res['issued']} holding(s) whose Schedule 13D/G may count shares still to be issued have fewer on their holders' "
          f"lists ({res['issued_changed']} changed)")


def _args_mark_own_lists(subparsers):
    """The arguments of `manage.py mark-own-lists`."""
    p_ol = subparsers.add_parser(
        'mark-own-lists',
        help="Ask each holder's own quarterly list (Form 13F) about its dimmed Schedule 13D/G holdings, and about those "
             "in force that are older than the list: store the "
             "newest count and percentage beside the report (own_list_*), or end the holding by the day of the "
             "first list without it (until_reason not_in_own_list). At a company with more than one class of shares that "
             "is traded also store what the list has of those a statement in force is not about (other_classes), and "
             "where a statement may count shares still to be issued, how many the list names (held_*). Reads "
             "EDGAR: needs the scraper flags on")
    p_ol.add_argument('--dry-run', action='store_true', help='Say what would be stored and ended; write nothing')
    p_ol.add_argument('--holder', help='One holder, by its SEC number (0001364742) or its id')
    p_ol.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_ol.set_defaults(func=cmd_mark_own_lists)


def cmd_close_ended_classes(args):
    """End every 13D/G holding whose shares ceased to exist (findings item 99)."""
    _apply_direct_db_url(args)
    from app.config import settings
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print("close-ended-classes reads EDGAR: set SCRAPER_ENABLED=true and "
              "SCRAPER_SEC_EDGAR_ENABLED=true to run it")
        sys.exit(1)
    from app.scraper.sec_writer import close_ended_classes
    res = close_ended_classes(limit=args.limit)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"Closed {res['closed']} 13D/G holdings whose class ended "
          f"({res['read']} of {res['companies']} companies read, {res['failed']} failed)")


def _args_close_ended_classes(subparsers):
    """The arguments of `manage.py close-ended-classes`."""
    # close-ended-classes command (findings item 99)
    p_cec = subparsers.add_parser(
        'close-ended-classes',
        help="End every Schedule 13D/G holding whose shares ceased to exist — a merger's "
             "Form 25-NSE under Rule 12d2-2(a), a takeover's Form 15 with at most two holders "
             "of record (until_reason class_ended). Reads EDGAR: needs the scraper flags on")
    p_cec.add_argument('--limit', type=int, help='Only the first N companies (a trial run)')
    p_cec.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_cec.set_defaults(func=cmd_close_ended_classes)


def cmd_close_held_by_subsidiary(args):
    """End every 13D/G holding whose holder is the issuer's own subsidiary (findings item 99)."""
    _apply_direct_db_url(args)
    from app.scraper.sec_writer import close_held_by_subsidiary
    lines = close_held_by_subsidiary()
    for line in lines:
        print(f"  {line}")
    print(f"Closed {len(lines)} 13D/G holdings whose holder is the issuer's own subsidiary")


def _args_close_held_by_subsidiary(subparsers):
    """The arguments of `manage.py close-held-by-subsidiary`."""
    # close-held-by-subsidiary command (findings item 99 part 3)
    p_chs = subparsers.add_parser(
        'close-held-by-subsidiary',
        help="End every Schedule 13D/G holding whose holder the issuer's own subsidiary list "
             "(Exhibit 21 / 8.1) or GLEIF's record names as its subsidiary, filed before that "
             "statement (until_reason holder_is_subsidiary). Graph only, no EDGAR read")
    p_chs.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_chs.set_defaults(func=cmd_close_held_by_subsidiary)


def cmd_write_table_statements(args):
    """Read and write the 13D/G statements around every issuer's ownership table — those filed since it
    (findings item 116) and the newest older one of each holder it names (item 157); for a company
    without one those that speak for today (item 492) — before the identity steps, whose securities
    bridge links through their covers (item 249)."""
    _apply_direct_db_url(args)
    from app.config import settings
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print("write-table-statements reads EDGAR: set SCRAPER_ENABLED=true and "
              "SCRAPER_SEC_EDGAR_ENABLED=true to run it")
        sys.exit(1)
    from app.scraper.table_pass import write_table_statements
    res = write_table_statements(limit=args.limit)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"Wrote {res['statements']} holders of 13D/G statements filed since their issuer's table and "
          f"{res['older']} of statements filed before it "
          f"({res['tables']} tables of {res['read']} companies read, {res['failed']} failed); "
          "the table pass (`close-absent-from-table`) writes the tables' own rows and closes")
    print(f"  {res['in_force']} more at the {res['no_table']} companies that have no ownership table, of the statements "
          "that speak for today (findings item 492)")
    if res["nobody"]:
        print(f"  ! {len(res['nobody'])} table(s) name no holder of 5 % or more — the company has none, or the "
              f"reader does not know the table's layout (findings item 384): {', '.join(res['nobody'])}")


def _args_write_table_statements(subparsers):
    """The arguments of `manage.py write-table-statements`."""
    p_wts = subparsers.add_parser(
        'write-table-statements',
        help="Read and write the Schedule 13D/G statements around every issuer's newest ownership "
             "table: those filed since it, and the newest older one of each holder it names; for a company "
             "without a table those that speak for today. The first "
             "half of the table pass, run before the securities bridge (its second half is "
             "`close-absent-from-table`). Reads EDGAR: needs the scraper flags on")
    p_wts.add_argument('--limit', type=int, help='Only the first N companies (a trial run; leaves no record '
                                                 'for the table pass)')
    p_wts.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_wts.set_defaults(func=cmd_write_table_statements)


def cmd_write_group_history(args):
    """Read the structured Schedule 13Ds since December 2024 on every company a 13D group holds and write
    whom each older one names as members of its day — the parties a group had (findings item 339)."""
    _apply_direct_db_url(args)
    from app.config import settings
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print("write-group-history reads EDGAR: set SCRAPER_ENABLED=true and "
              "SCRAPER_SEC_EDGAR_ENABLED=true to run it")
        sys.exit(1)
    from app.scraper.group_history import write_group_histories
    res = write_group_histories(limit=args.limit, anew=args.anew)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"Wrote the parties of {res['written']} older 13D statements of {res['groups']} groups and "
          f"{res['schedules']} schedules about another share class "
          f"({res['read']} statements on {res['companies']} companies read, {res['failed']} companies failed, "
          f"{res['lost']} requests lost)")


def _args_write_group_history(subparsers):
    """The arguments of `manage.py write-group-history`."""
    p_wgh = subparsers.add_parser(
        'write-group-history',
        help="Read the Schedule 13Ds since December 2024 on every company a 13D group holds, and write the "
             "parties of the older ones as members of their day: a group shows who has left it, and since when. "
             "A company's list is read once, then only what was filed since. Reads EDGAR: needs the scraper flags on")
    p_wgh.add_argument('--limit', type=int, help='Only the first N companies (a trial run)')
    p_wgh.add_argument('--anew', action='store_true', help='Read every list from its start again')
    p_wgh.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_wgh.set_defaults(func=cmd_write_group_history)


def cmd_close_absent_from_table(args):
    """End every 13D/G holding the issuer's own ownership table no longer names (findings item 99),
    write the 13D/G statements filed since the table (item 116) and the 5 % holders the table
    names that no 13D/G covers (item 113)."""
    _apply_direct_db_url(args)
    from app.config import settings
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print("close-absent-from-table reads EDGAR: set SCRAPER_ENABLED=true and "
              "SCRAPER_SEC_EDGAR_ENABLED=true to run it")
        sys.exit(1)
    from app.scraper.table_pass import close_absent_from_tables
    res = close_absent_from_tables(limit=args.limit)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"Closed {res['closed']} 13D/G holdings their issuer's table no longer names, wrote "
          f"{res['written']} holders it names and no 13D/G covers, {res['statements']} holders of "
          f"13D/G statements filed since the tables and {res.get('older', 0)} of statements filed before "
          f"them; {res['exited']} table holders reported no position "
          f"since and were not written "
          f"({res['tables']} tables of {res['read']} companies read, {res['failed']} failed)")
    if res.get("in_force"):
        print(f"  {res['in_force']} holders written at companies that have no ownership table, of the 13D/G statements that "
              "speak for today")
    if res.get("unasked"):
        print(f"  ! {res['unasked']} companies without an ownership table: EDGAR did not answer who filed on them, and their "
              "holders' statements are not read (run the command again)")
    if res.get("counted_in"):
        print(f"  {res['counted_in']} holder(s) are counted in another holder's row by their table's footnotes "
              "(as a model read them) — their stake is left out of the company's total")
    if res.get("by_parent"):
        print(f"  {res['by_parent']} 13D/G holding(s) closed — the holder's parent reported the company in a "
              "newer statement of its own, or a newer joint report speaks for the holder")
    if res.get("taken_over"):
        print(f"  {res['taken_over']} of the holders written bear the name an older 13D/G was filed under — that filer "
              "is their subsidiary now, and its holding is closed")
    if res.get("overtaken"):
        print(f"  {res['overtaken']} of the holders written stood by a 13D/G that speaks for today no more, or is on another class")
    if res.get("voting"):
        print(f"  {res['voting']} holder(s) with a 13D/G of their own carry the voting power their issuer's table states")
    if res.get("lost"):
        print(f"  ! {res['lost']} table holder(s) not looked up — EDGAR did not answer the name search, twice; "
              "they are not written (run the command again)")


def _args_close_absent_from_table(subparsers):
    """The arguments of `manage.py close-absent-from-table`."""
    # close-absent-from-table command (findings item 99)
    p_cat = subparsers.add_parser(
        'close-absent-from-table',
        help="End every Schedule 13D/G holding of 5 %% or more that the issuer's newest ownership "
             "table (DEF 14A / DEFC14A / 10-K/A, at most 18 months old) no longer names "
             "(until_reason not_in_issuer_table), write the 13D/G statements filed since the table, "
             "and the table's 5 %% holders no 13D/G covers and that reported no exit since. "
             "Reads EDGAR: needs the scraper flags on")
    p_cat.add_argument('--limit', type=int, help='Only the first N companies (a trial run)')
    p_cat.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_cat.set_defaults(func=cmd_close_absent_from_table)


def cmd_proxy_footnotes(args):
    """Ask the footnote model about the ownership tables one class of which adds up past 100 %, or shows a
    sign of overlap under it (the same share count on two rows, one footnote naming both — findings item 174)
    (app/scraper/proxy_footnotes.py) — the only place a model is asked; answers are kept in the bucket."""
    _apply_direct_db_url(args)
    from app.config import settings
    from app.scraper import proxy_footnotes
    model = args.model or settings.FOOTNOTE_MODEL
    if not proxy_footnotes.meets_minimum(model):
        print(f"{model} is below the minimum model ({settings.FOOTNOTE_MIN_MODEL}) — its answers would not be used")
        sys.exit(1)
    if not args.dry_run and not settings.ANTHROPIC_API_KEY:
        print("proxy-footnotes asks a model: set ANTHROPIC_API_KEY (or run it with --dry-run to see what would be asked)")
        sys.exit(1)
    if args.token_limit is not None:
        settings.FOOTNOTE_TOKENS_PER_RUN = args.token_limit       # this run only
    res = proxy_footnotes.read_tables(company=args.company, limit=args.limit, dry_run=args.dry_run,
                                      model=model, again=args.again)
    for line in res["lines"]:
        print(f"  {line}")
    if args.dry_run:
        print(f"{res['over_100']} of {res['tables']} tables add up past 100 % in a class, {res['signs']} more show a sign "
              "of overlap under it (dry run: nobody was asked)")
        print(f"  {res['to_ask']} request(s) to {model} are open: at most {res['worst_case']:,} tokens "
              "(the text sent, and the longest answer allowed — a real answer is far shorter)")
    else:
        print(f"{res['over_100']} of {res['tables']} tables add up past 100 % in a class, {res['signs']} more show a sign "
              f"of overlap under it: {model} was asked "
              f"{res['asked']} time(s) ({res['kept']} answered before), {res['relations']} relation(s) stand, "
              f"{res['rejected']} dropped by the check; {res['input_tokens']:,} tokens in, {res['output_tokens']:,} out")
    _say_tokens()
    if res["asked"]:
        print("  the answers reach the graph with the next table pass: a scrape of the company, "
              "`close-absent-from-table`, or a rebuild")
    if res["stopped"]:
        print(f"  ! stopped: {res['stopped']}")
        sys.exit(1)


def _args_proxy_footnotes(subparsers):
    """The arguments of `manage.py proxy-footnotes`."""
    p_pf = subparsers.add_parser(
        'proxy-footnotes',
        help="Ask the footnote model which rows of an ownership table report the same shares — only for "
             "tables one class of which adds up past 100 %%, only where no answer is stored yet. "
             "Needs ANTHROPIC_API_KEY; spends tokens. Answers are kept in the bucket (footnotes/)")
    p_pf.add_argument('--company', help='Only the companies whose name contains this (or the node id)')
    p_pf.add_argument('--limit', type=int, help='Only the first N tables over 100 %% (a trial run)')
    p_pf.add_argument('--dry-run', action='store_true', help='List what would be asked; ask nobody')
    p_pf.add_argument('--model', help='Ask this model instead of FOOTNOTE_MODEL (it must meet FOOTNOTE_MIN_MODEL)')
    p_pf.add_argument('--token-limit', type=int,
                      help='The most tokens (in + out) this run may spend, instead of FOOTNOTE_TOKENS_PER_RUN; '
                           'the monthly limit FOOTNOTE_TOKENS_PER_MONTH holds beside it')
    p_pf.add_argument('--again', action='store_true', help='Ask even where this model has answered this prompt')
    p_pf.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_pf.set_defaults(func=cmd_proxy_footnotes)


def _run_model_reader(args, command: str, least: str, what: str, ask, then: str) -> None:
    """One of the two readers that have a model read whole filings: refuse to start where nothing would come of
    it, ask, say what the model read otherwise and what it cost. ``least``: the least capable model accepted.
    ``ask``: the reader's own run. ``then``: how the answers reach the graph."""
    from app.config import settings
    from app.scraper import model_run, proxy_footnotes
    model = args.model or least
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print(f"{command} reads EDGAR: set SCRAPER_ENABLED=true and SCRAPER_SEC_EDGAR_ENABLED=true to run it")
        sys.exit(1)
    if not proxy_footnotes.meets_minimum(model, least):
        print(f"{model} is below the minimum model ({least}) — its answers would not be used")
        sys.exit(1)
    if not args.dry_run and not settings.ANTHROPIC_API_KEY:
        print(f"{command} asks a model: set ANTHROPIC_API_KEY (or run it with --dry-run to see what would be asked)")
        sys.exit(1)
    if args.token_limit is not None:
        settings.FOOTNOTE_TOKENS_PER_RUN = args.token_limit       # this run only
    res = ask(company=args.company, limit=args.limit, dry_run=args.dry_run, model=model, again=args.again,
              wait=model_run.WAIT_MINUTES if args.wait is None else args.wait)
    for line in res["lines"]:
        print(f"  {line}")
    if args.dry_run:
        print(f"{res['to_ask']} of {res[what]} {what} {model} has not read yet: at most {res['worst_case']:,} tokens "
              f"(the {what} sent, and the longest answer allowed — a real answer is far shorter; dry run: nobody was asked)")
        if res["waiting"]:
            print(f"  {res['waiting']} batch(es) of an earlier run are on their way; the next run fetches them first")
    else:
        print(f"{res['answered']} of {res[what]} {what} read by {model}, {res['no_answer']} without a usable answer, "
              f"{res['unanswered']} not answered; {res['input_tokens']:,} tokens in, {res['output_tokens']:,} out")
    _say_tokens()
    if res["answered"]:
        print(f"  the answers reach the graph with {then}")
    if res["stopped"]:
        print(f"  ! stopped: {res['stopped']}")
        sys.exit(1)


def _model_reader_args(subparsers, command: str, func, help: str, what: str, least: str) -> None:
    """The arguments the two readers share."""
    p = subparsers.add_parser(command, help=help)
    p.add_argument('--company', help='Only the companies whose name contains this (or the node id)')
    p.add_argument('--limit', type=int, help=f'Only the first N {what} not read yet (a trial run)')
    p.add_argument('--dry-run', action='store_true', help='Count what would be asked; ask nobody')
    p.add_argument('--model', help=f'Ask this model instead of the least one accepted ({least})')
    p.add_argument('--token-limit', type=int,
                   help='The most tokens (in + out) this run may spend, instead of FOOTNOTE_TOKENS_PER_RUN; '
                        'the monthly limit FOOTNOTE_TOKENS_PER_MONTH holds beside it')
    p.add_argument('--again', action='store_true', help='Ask even where this model has answered this prompt')
    p.add_argument('--wait', type=float, help='Minutes to wait for the answers (default 90); the next run fetches what is late')
    p.add_argument('--db-url', help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p.set_defaults(func=func)


def cmd_second_reader(args):
    """Have a model read the companies' newest ownership tables beside our own reader
    (app/scraper/second_reader_ask.py) — the only place it is asked; the answers are kept in the bucket."""
    _apply_direct_db_url(args)
    from app.scraper import second_reader, second_reader_ask
    _run_model_reader(args, "second-reader", second_reader.MIN_MODEL, "tables", second_reader_ask.read_tables,
                      "the next table pass: a scrape of the company, `close-absent-from-table`, or a rebuild")


def _args_second_reader(subparsers):
    """The arguments of `manage.py second-reader`."""
    _model_reader_args(
        subparsers, 'second-reader', cmd_second_reader,
        "Have a model read every company's newest ownership table beside our own reader, where no answer is "
        "stored yet. Sent as a batch, at half the price. Needs the scraper flags and ANTHROPIC_API_KEY; "
        "spends tokens. Answers are kept in the bucket (footnotes/tables/)", 'tables', 'second_reader.MIN_MODEL')


def cmd_departure_reader(args):
    """Have a model read the 8-Ks that announce who leaves beside our own reader
    (app/scraper/departure_reader_ask.py) — the only place it is asked; the answers are kept in the bucket."""
    _apply_direct_db_url(args)
    from app.scraper import departure_reader, departure_reader_ask
    _run_model_reader(args, "departure-reader", departure_reader.MIN_MODEL, "texts", departure_reader_ask.read_departures,
                      "the next SEC scrape of the company, or a rebuild")


def _args_departure_reader(subparsers):
    """The arguments of `manage.py departure-reader`."""
    _model_reader_args(
        subparsers, 'departure-reader', cmd_departure_reader,
        "Have a model read the 8-Ks (Item 5.02) that announce which directors and officers leave beside our own "
        "reader, where one names somebody we list and no answer is stored yet. Sent as a batch, at half the price. "
        "Needs the scraper flags and ANTHROPIC_API_KEY; spends tokens. Answers are kept in the bucket "
        "(footnotes/departures/)", 'texts', 'departure_reader.MIN_MODEL')


def _say_tokens():
    """What the token budget of the footnote model still allows (the model commands end with it)."""
    from app.config import settings
    from app.scraper import footnote_model
    try:
        room, month = footnote_model.left(), footnote_model.usage()
        say = lambda n: "no limit" if n is None else f"{max(n, 0):,} left"     # noqa: E731
        print(f"  tokens: this run {say(room['run'])} of {settings.FOOTNOTE_TOKENS_PER_RUN:,}; this month "
              f"{month['input_tokens']:,} in + {month['output_tokens']:,} out over {month['requests']} request(s)"
              f"{', ' + format(month['reserved'], ',') + ' reserved' if month['reserved'] else ''}, "
              f"{say(room['month'])} of {settings.FOOTNOTE_TOKENS_PER_MONTH:,}")
    except footnote_model.Unavailable as exc:
        print(f"  tokens: {exc}")


def cmd_statement_overlaps(args):
    """Ask the footnote model which holders' own statements report the same shares
    (app/scraper/statement_overlaps.py, findings item 170) — spends tokens; cases and answers are kept in the bucket."""
    _apply_direct_db_url(args)
    from app.config import settings
    from app.scraper import proxy_footnotes, statement_overlaps
    model = args.model or settings.FOOTNOTE_MODEL
    if not proxy_footnotes.meets_minimum(model):
        print(f"{model} is below the minimum model ({settings.FOOTNOTE_MIN_MODEL}) — its answers would not be used")
        sys.exit(1)
    if not args.dry_run and not settings.ANTHROPIC_API_KEY:
        print("statement-overlaps asks a model: set ANTHROPIC_API_KEY (or run it with --dry-run to see what would be asked)")
        sys.exit(1)
    if args.token_limit is not None:
        settings.FOOTNOTE_TOKENS_PER_RUN = args.token_limit       # this run only
    res = statement_overlaps.read_statements(company=args.company, limit=args.limit, dry_run=args.dry_run,
                                             model=model, again=args.again)
    for line in res["lines"]:
        print(f"  {line}")
    if args.dry_run:
        print(f"{res['cases']} case(s) among the holders of {res['companies']} companies (dry run: nobody was asked, nothing kept)")
        print(f"  {res['to_ask']} request(s) to {model} are open: at most {res['worst_case']:,} tokens "
              "(the text sent, and the longest answer allowed — a real answer is far shorter)")
    else:
        print(f"{res['cases']} case(s) among the holders of {res['companies']} companies: {model} was asked "
              f"{res['asked']} time(s) ({res['kept']} answered before), {res['relations']} relation(s) stand, "
              f"{res['rejected']} dropped by the check; {res['input_tokens']:,} tokens in, {res['output_tokens']:,} out")
    _say_tokens()
    if res["asked"]:
        print("  the answers reach the graph with `manage.py mark-statement-overlaps` (a finishing step of a rebuild)")
    if res["stopped"]:
        print(f"  ! stopped: {res['stopped']}")
        sys.exit(1)


def _args_statement_overlaps(subparsers):
    """The arguments of `manage.py statement-overlaps`."""
    p_so = subparsers.add_parser(
        'statement-overlaps',
        help="Ask the footnote model which holders' own statements (13D/G, Forms 3/4/5) report the same shares — "
             "only where one security's holders add up past 100 %% or one holder's share count stands in another's "
             "statement, only where no answer is stored yet. Needs ANTHROPIC_API_KEY and the scraper flags (it reads "
             "the statements from EDGAR); spends tokens. Cases and answers are kept in the bucket (footnotes/statements/)")
    p_so.add_argument('--company', help='Only the companies whose name contains this (or the node id)')
    p_so.add_argument('--limit', type=int, help='Only the first N cases (a trial run)')
    p_so.add_argument('--dry-run', action='store_true', help='List what would be asked; ask nobody, keep nothing')
    p_so.add_argument('--model', help='Ask this model instead of FOOTNOTE_MODEL (it must meet FOOTNOTE_MIN_MODEL)')
    p_so.add_argument('--token-limit', type=int,
                      help='The most tokens (in + out) this run may spend, instead of FOOTNOTE_TOKENS_PER_RUN; '
                           'the monthly limit FOOTNOTE_TOKENS_PER_MONTH holds beside it')
    p_so.add_argument('--again', action='store_true', help='Ask even where this model has answered this prompt')
    p_so.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_so.set_defaults(func=cmd_statement_overlaps)


def cmd_statement_explanations(args):
    """Ask the footnote model what the share count of a 13D/G is made of, where its words speak of shares still to
    be issued (app/scraper/statement_explanations.py, findings item 253) — spends tokens; cases and answers are
    kept in the bucket."""
    _apply_direct_db_url(args)
    from app.config import settings
    from app.scraper import proxy_footnotes, statement_explanations
    model = args.model or settings.FOOTNOTE_MODEL
    if not proxy_footnotes.meets_minimum(model):
        print(f"{model} is below the minimum model ({settings.FOOTNOTE_MIN_MODEL}) — its answers would not be used")
        sys.exit(1)
    if not args.dry_run and not settings.ANTHROPIC_API_KEY:
        print("statement-explanations asks a model: set ANTHROPIC_API_KEY (or run it with --dry-run to see what would be asked)")
        sys.exit(1)
    if args.token_limit is not None:
        settings.FOOTNOTE_TOKENS_PER_RUN = args.token_limit       # this run only
    res = statement_explanations.read_explanations(company=args.company, limit=args.limit, dry_run=args.dry_run,
                                                   model=model, again=args.again)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"{res['cases']} of {res['statements']} structured 13D/G statements speak of shares still to be issued")
    if args.dry_run:
        print(f"  {res['to_ask']} request(s) to {model} are open: about {res['worst_case']:,} tokens at most "
              "(the text sent, and the longest answer allowed) — dry run: nobody was asked, nothing kept")
    else:
        kinds = ", ".join(f"{n} {kind}" for kind, n in sorted(res["kinds"].items())) or "none"
        print(f"  {model} was asked {res['asked']} time(s): {kinds}; "
              f"{res['input_tokens']:,} tokens in, {res['output_tokens']:,} out")
    _say_tokens()
    if res["asked"]:
        print("  the answers reach the graph when the statements are read again (a scrape of the company, a rebuild)")
    if res["stopped"]:
        print(f"  ! stopped: {res['stopped']}")
        sys.exit(1)


def _args_statement_explanations(subparsers):
    """The arguments of `manage.py statement-explanations`."""
    p_se = subparsers.add_parser(
        'statement-explanations',
        help="Ask the footnote model what the share count of a Schedule 13D/G is made of — shares held and shares "
             "still to be issued (warrants, options, notes) — for the open statements whose words speak of such "
             "shares, only where no answer is stored yet. Needs ANTHROPIC_API_KEY and the scraper flags (it reads "
             "the statements from EDGAR); spends tokens. Cases and answers are kept in the bucket "
             "(footnotes/explanations/)")
    p_se.add_argument('--company', help='Only the companies whose name contains this')
    p_se.add_argument('--limit', type=int, help='Only the first N cases (a trial run)')
    p_se.add_argument('--dry-run', action='store_true', help='List what would be asked; ask nobody, keep nothing')
    p_se.add_argument('--model', help='Ask this model instead of FOOTNOTE_MODEL (it must meet FOOTNOTE_MIN_MODEL)')
    p_se.add_argument('--token-limit', type=int,
                      help='The most tokens (in + out) this run may spend, instead of FOOTNOTE_TOKENS_PER_RUN; '
                           'the monthly limit FOOTNOTE_TOKENS_PER_MONTH holds beside it')
    p_se.add_argument('--again', action='store_true', help='Ask even where this model has answered this prompt')
    p_se.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_se.set_defaults(func=cmd_statement_explanations)


def cmd_mark_statement_overlaps(args):
    """Put the stored answers about holders' statements in force on the graph's edges, and take off the marks
    no case supports any more (app/scraper/statement_overlaps.py) — no model, no EDGAR."""
    _apply_direct_db_url(args)
    from app.scraper import statement_overlaps
    res = statement_overlaps.mark_in_graph(dry_run=args.dry_run)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"{res['cases']} case(s) in the bucket: {res['marked']} holding(s) counted in another holder's statement "
          f"({res['set']} marked now, {res['cleared']} mark(s) taken off){' — dry run, nothing written' if args.dry_run else ''}")


def _args_mark_statement_overlaps(subparsers):
    """The arguments of `manage.py mark-statement-overlaps`."""
    p_mo = subparsers.add_parser(
        'mark-statement-overlaps',
        help="Mark the holdings another holder's own statement counts again (the answers `statement-overlaps` stored), "
             "so a company's total leaves them out; takes off the marks no stored case supports any more. "
             "No model, no EDGAR — a finishing step")
    p_mo.add_argument('--dry-run', action='store_true', help='Say what would be marked and cleared; write nothing')
    p_mo.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_mo.set_defaults(func=cmd_mark_statement_overlaps)


def cmd_mark_company_shares(args):
    """Store each holding of a multi-class issuer as a share of the whole company, beside the filed percentage
    (app/scraper/company_share.py, findings item 176). Reads EDGAR for the issuers' share counts."""
    _apply_direct_db_url(args)
    from app.config import settings
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print("The SEC EDGAR scraper is disabled (SCRAPER_ENABLED, SCRAPER_SEC_EDGAR_ENABLED): nothing read, nothing changed")
        return
    from app.scraper import company_share
    res = company_share.mark_all(dry_run=args.dry_run, only=args.only)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"{res['issuers']} issuer(s) that may have several classes, {res['multi_class']} with several classes of "
          f"ordinary shares ({res['unequal']} of unequal weight, left out): "
          f"{res['set']} holding(s) set as a share of the whole company, {res['kept']} unchanged, "
          f"{res['cleared']} cleared; {res['beside']} changed by another 13D/G of the holder, about a second class; "
          f"{res['failed']} issuer(s) not read"
          f"{' — dry run, nothing written' if args.dry_run else ''}")


def _args_mark_company_shares(subparsers):
    """The arguments of `manage.py mark-company-shares`."""
    p_cs = subparsers.add_parser(
        'mark-company-shares',
        help="For a company with several classes of ordinary shares, store each SEC holding's share count as a "
             "percentage of ALL of them (company_percent) beside the filed percentage of one class; clears it where "
             "it no longer holds. What a holder's other 13D/G says of a second class is kept with the holding "
             "(other_classes) and added. Reads the issuers' share counts and the index of their 13D/Gs from EDGAR — "
             "a finishing step")
    p_cs.add_argument('--dry-run', action='store_true', help='Say what would be set and cleared; write nothing')
    p_cs.add_argument('--only', help='One issuer id (e.g. sec:0001982518)')
    p_cs.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_cs.set_defaults(func=cmd_mark_company_shares)


def cmd_mark_share_deals(args):
    """Store what a company reported as completed where its share total rose by a tenth or more above its
    holders' statements (app/scraper/sec_deals.py, findings item 257). Reads EDGAR's index of the issuers' filings."""
    _apply_direct_db_url(args)
    from app.config import settings
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print("The SEC EDGAR scraper is disabled (SCRAPER_ENABLED, SCRAPER_SEC_EDGAR_ENABLED): nothing read, nothing changed")
        return
    from app.scraper import sec_client, sec_deals
    with sec_client.filer_records_for_a_pass():
        res = sec_deals.mark_all(dry_run=args.dry_run, only=args.only)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"{res['issuers']} issuer(s) with recalculated holdings, {res['risen']} whose share total rose by a tenth "
          f"or more: {res['mergers']} share merger(s) with the other company named, {res['completions']} other "
          f"completion(s) reported; {res['set']} issuer(s) written, {res['kept']} unchanged, {res['cleared']} cleared; "
          f"{res['failed']} issuer(s) not read"
          f"{' — dry run, nothing written' if args.dry_run else ''}")


def _args_mark_share_deals(subparsers):
    """The arguments of `manage.py mark-share-deals`."""
    p_sd = subparsers.add_parser(
        'mark-share-deals',
        help="For a company whose share total rose by a tenth or more above what its holders' statements divided "
             "by, store the deals it reported as completed in between (8-K Item 2.01; the other company where a "
             "Form 425 names it) on its node (sec_deals) — the timeline tells them beside the new total. Reads "
             "EDGAR's index of the issuers' filings — a finishing step")
    p_sd.add_argument('--dry-run', action='store_true', help='Say what would be written and cleared; write nothing')
    p_sd.add_argument('--only', help='One issuer id (e.g. sec:0000004127)')
    p_sd.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_sd.set_defaults(func=cmd_mark_share_deals)


def cmd_mark_merger_estimates(args):
    """Store an estimate of what a holder of both companies of a share merger holds of the merged one, where its
    statement is from before the closing (app/scraper/merger_share.py, findings item 309). Reads EDGAR."""
    _apply_direct_db_url(args)
    from app.config import settings
    if not (settings.SCRAPER_ENABLED and settings.SCRAPER_SEC_EDGAR_ENABLED):
        print("The SEC EDGAR scraper is disabled (SCRAPER_ENABLED, SCRAPER_SEC_EDGAR_ENABLED): nothing read, nothing changed")
        return
    from app.scraper import merger_share, sec_client
    with sec_client.filer_records_for_a_pass():
        res = merger_share.mark_all(dry_run=args.dry_run, only=args.only)
    for line in res["lines"]:
        print(f"  {line}")
    print(f"{res['issuers']} issuer(s) with a reported deal or an estimate: {res['set']} holding(s) given an estimate "
          f"across a share merger, {res['kept']} unchanged, {res['cleared']} cleared; {res['failed']} issuer(s) not read"
          f"{' — dry run, nothing written' if args.dry_run else ''}")


def _args_mark_merger_estimates(subparsers):
    """The arguments of `manage.py mark-merger-estimates`."""
    p_me = subparsers.add_parser(
        'mark-merger-estimates',
        help="For a holder with a 13D/G statement on both companies of a share merger (the issuer's sec_deals), "
             "store an estimate of its holding of the merged company beside the recalculated percentage "
             "(merger_percent): that percentage plus its part of the shares issued for the target; clears it where "
             "it no longer holds. Reads the issuer's share counts and the target's statements from EDGAR — a "
             "finishing step, after mark-share-deals")
    p_me.add_argument('--dry-run', action='store_true', help='Say what would be set and cleared; write nothing')
    p_me.add_argument('--only', help='One issuer id (e.g. sec:0001941365)')
    p_me.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_me.set_defaults(func=cmd_mark_merger_estimates)


def cmd_close_reported_by_parent(args):
    """End every subsidiary 13D/G holding its parent's newer statement replaces
    (findings item 34), and every one a newer joint report speaks for (item 385)
    — the whole graph, for a rebuild where a parent link (GLEIF, Exhibit 21)
    arrived after both statements."""
    _apply_direct_db_url(args)
    from app.scraper.sec_writer import close_reported_by_parent
    print(f"Closed {close_reported_by_parent()} 13D/G holdings now reported by the holder's parent or in a joint report")


def _args_close_reported_by_parent(subparsers):
    """The arguments of `manage.py close-reported-by-parent`."""
    p_crp = subparsers.add_parser('close-reported-by-parent',
                                  help="End a subsidiary's Schedule 13D/G holding once its parent (an open controlling edge) reports the same company in a newer 13D/G (until_reason reported_by_parent), and any holder's that a newer joint report speaks for (reported_by_co_filer)")
    p_crp.add_argument('--db-url',
                       help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_crp.set_defaults(func=cmd_close_reported_by_parent)


def cmd_quality_report(args):
    """Data quality as numbers — run before and after any change to the source mix."""
    _apply_direct_db_url(args)
    from app.quality import format_report, quality_report
    report = quality_report()
    print(format_report(report) if not args.json else __import__("json").dumps(report, indent=2))


def _args_quality_report(subparsers):
    """The arguments of `manage.py quality-report`."""
    # quality-report command
    p_qr = subparsers.add_parser('quality-report',
                                 help='Data quality as numbers: stakes, corroboration, official ids, freshness, contradiction gauges')
    p_qr.add_argument('--json', action='store_true', help='Machine-readable output')
    p_qr.add_argument('--db-url',
                      help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_qr.set_defaults(func=cmd_quality_report)


def cmd_weekly_report(args):
    """The weekly activity digest: searches, scrapes (first vs refreshed),
    imports, graph growth. Prints it; --email sends it to REPORT_EMAIL (or
    ADMIN_EMAIL); each run stores the digest so the next can report the change.
    Manual-first — see docs/operations.md for the Monday cron line."""
    _apply_direct_db_url(args)
    import json as _json
    from app.config import settings
    from app.weekly_report import (format_report_html, format_report_text,
                                   store_report, weekly_report)
    report = weekly_report(args.week)
    store_report(report)
    if args.json:
        print(_json.dumps(report, indent=2))
    else:
        print(format_report_text(report), end="")
    if args.email:
        to = settings.REPORT_EMAIL or settings.ADMIN_EMAIL
        if not to:
            print("no recipient: set REPORT_EMAIL or ADMIN_EMAIL")
            raise SystemExit(1)
        from app.notifications.email import get_email_sender
        report["recipient"] = to          # the footer names who this went to
        get_email_sender().send(to, f"Owlgraph Report — {report['label']}",
                                format_report_text(report), format_report_html(report))
        print(f"sent to {to}")


def _args_weekly_report(subparsers):
    """The arguments of `manage.py weekly-report`."""
    # prune-analytics command
    p_wr = subparsers.add_parser('weekly-report',
        help='The weekly activity digest (last completed week by default)')
    p_wr.add_argument('--week', help='ISO week id, e.g. 2026-W38')
    p_wr.add_argument('--email', action='store_true',
                      help='Send it to REPORT_EMAIL (or ADMIN_EMAIL)')
    p_wr.add_argument('--json', action='store_true', help='Print the report as JSON')
    p_wr.add_argument('--db-url', dest='db_url', default=None,
                      help='Talk to ArcadeDB directly (bypasses the proxy timeout)')
    p_wr.set_defaults(func=cmd_weekly_report)


def cmd_source_calls(args):
    """Calls to each outside source and to the bucket, from the `SourceCall`
    rows (app/source_calls.py), for the UTC days FROM <= day < TO."""
    _apply_direct_db_url(args)
    from datetime import date, timedelta
    from app.source_calls import format_totals, totals, totals_by_type
    to = args.to or (date.today() + timedelta(days=1)).isoformat()
    since = getattr(args, "from") or (date.fromisoformat(to) - timedelta(days=args.days)).isoformat()
    print(f"source calls {since} to {to} (UTC days, end exclusive)")
    print(format_totals(totals(since, to), totals_by_type(since, to)), end="")


def _args_source_calls(subparsers):
    """The arguments of `manage.py source-calls`."""
    p_sc = subparsers.add_parser('source-calls',
        help='Calls to each outside source and to the bucket, per kind (app/source_calls.py)')
    p_sc.add_argument('--from', help='First UTC day, YYYY-MM-DD (default: TO minus --days)')
    p_sc.add_argument('--to', help='Day after the last, YYYY-MM-DD (default: tomorrow)')
    p_sc.add_argument('--days', type=int, default=7, help='Days back from TO when --from is not given')
    p_sc.add_argument('--db-url', dest='db_url', default=None,
                      help='Talk to ArcadeDB directly (bypasses the proxy timeout)')
    p_sc.set_defaults(func=cmd_source_calls)


def cmd_alerts(args):
    """What is wrong right now: failed/stale imports, a stale or missing backup,
    disk nearly full, /health down (on change), a source refusing requests, a
    source endpoint that no longer answers as the scrapers read it. Prints the list; --email mails it
    to REPORT_EMAIL (or ADMIN_EMAIL) only when there is something. Exits 0 when
    the checks ran — an alert is an answer, not a failure. Manual-first; the
    cron lines are in docs/operations.md (Monitoring)."""
    _apply_direct_db_url(args)
    from datetime import datetime, timezone
    from app.alerts import CHECKS, collect, format_text, subject
    from app.config import settings
    only = {c.strip() for c in args.only.split(",")} if args.only else None
    if only and not only <= set(CHECKS):
        print(f"unknown check(s) {sorted(only - set(CHECKS))}; choose from {', '.join(CHECKS)}")
        raise SystemExit(2)
    now = datetime.now(timezone.utc)
    alerts = collect(only, now)
    text = format_text(alerts, now)
    print(text, end="")
    if args.email and alerts:
        to = settings.REPORT_EMAIL or settings.ADMIN_EMAIL
        if not to:
            print("no recipient: set REPORT_EMAIL or ADMIN_EMAIL")
            raise SystemExit(2)
        from app.notifications.email import get_email_sender
        get_email_sender().send(to, subject(alerts), text)
        print(f"sent to {to}")


def _args_alerts(subparsers):
    """The arguments of `manage.py alerts`."""
    p_al = subparsers.add_parser('alerts', help='What is wrong right now: failed/stale imports, stale backup, '
                                         'disk nearly full, /health down (see docs/operations.md)')
    p_al.add_argument('--only', help='Comma-separated subset of checks: imports,backup,disk,health,refused,probes')
    p_al.add_argument('--email', action='store_true', help='Mail the alerts (only when there are any)')
    p_al.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_al.set_defaults(func=cmd_alerts)


def cmd_prune_analytics(args):
    """Drop usage counters nothing has touched inside the retention window."""
    _apply_direct_db_url(args)
    from app.analytics import prune
    result = prune(days=args.days, dry_run=args.dry_run)
    verb = "Would delete" if args.dry_run else "Deleted"
    print(f"{verb} rows older than {result.pop('cutoff')}:")
    for vtype, n in result.items():
        print(f"  {vtype:14} {n}")


def _args_prune_analytics(subparsers):
    """The arguments of `manage.py prune-analytics`."""
    p_prune = subparsers.add_parser('prune-analytics',
                                    help='Delete usage counters untouched within the retention window')
    p_prune.add_argument('--days', type=int, default=365,
                         help='Retention window in days (default 365)')
    p_prune.add_argument('--dry-run', action='store_true', help='Report without deleting')
    p_prune.add_argument('--db-url',
                         help='Override ARCADEDB_URL for this run — point straight at ArcadeDB to bypass a proxy timeout')
    p_prune.set_defaults(func=cmd_prune_analytics)


def cmd_set_password(args):
    """Set a user's password directly against the database.

    The operator escape hatch for when the in-app flows can't be used: the reset
    flow needs email (blocked on Render) and /auth/change-password needs the
    current password. ADMIN_PASSWORD deliberately does NOT help here — it only
    seeds a *missing* account and never overwrites an existing one.

    The password is read from a hidden prompt, never an argv (which would land in
    shell history and `ps` output). Same policy as the API — both call
    password_policy_error. And as there, whoever is signed in with the old one is
    signed out (findings item 458).
    """
    import getpass
    from app.auth.password_policy import password_policy_error
    from app.auth.refresh import revoke_all_for_user
    from app.auth.security import hash_password
    from app.config import settings
    from app.db.arcadedb import run_sql

    email = args.email.strip().lower()
    rows = run_sql("SELECT id FROM User WHERE email = :e", {"e": email})
    if not rows:
        print(f"No user with email {email!r}.")
        raise SystemExit(1)

    password = args.password or getpass.getpass(f"New password for {email}: ")
    if not args.password:
        if password != getpass.getpass("Repeat new password: "):
            print("Passwords don't match.")
            raise SystemExit(1)

    problem = password_policy_error(password)
    if problem:
        print(problem)
        raise SystemExit(1)

    run_sql("UPDATE User SET password_hash = :h WHERE email = :e",
            {"h": hash_password(password), "e": email})
    print(f"Password updated for {email}.")
    ended = revoke_all_for_user(rows[0]["id"])
    if ended is None:
        print("! Its open sessions could not be ended: run the command once more.")
        raise SystemExit(1)
    print(f"{ended} open session(s) ended. A page still open somewhere works for up to "
          f"{settings.ACCESS_TOKEN_EXPIRE_MINUTES} minutes more.")


def _args_set_password(subparsers):
    """The arguments of `manage.py set-password`."""
    # set-password: operator reset when neither in-app route is usable (the email
    # reset flow needs SMTP; /auth/change-password needs the current password).
    p_sp = subparsers.add_parser('set-password',
                                 help="Set a user's password (prompts; ADMIN_PASSWORD only seeds new accounts)")
    p_sp.add_argument('email', help='Email address of the account to update')
    p_sp.add_argument('--password',
                      help='Non-interactive password (avoid — lands in shell history and ps)')
    p_sp.set_defaults(func=cmd_set_password)


def cmd_backfill_former_registers(args):
    """Recover former register identities from historical GLEIF snapshots.

    Point it at one or more downloaded golden-copy lei2 CSV files (zipped or
    bare) — GLEIF's archive reaches back to 2018-02-09, and every publish is a
    complete snapshot, so a handful of yearly samples recovers most moves.
    Local files only, deliberately: a multi-hundred-MB download must never
    start as a side effect of a backfill. After it, run deduplicate-entities —
    the recovered pairs join the hard-id keys.
    """
    from app.config import settings
    if args.confirm_database != settings.ARCADEDB_DATABASE:
        print(f"refusing: --confirm-database must be {settings.ARCADEDB_DATABASE!r} "
              f"(the configured database), got {args.confirm_database!r}.")
        raise SystemExit(2)
    from app.scraper.register_history import backfill_former_registers
    counts = backfill_former_registers(args.snapshots)
    print(f"{counts['snapshots']} snapshot(s), {counts['rows']:,} rows read, "
          f"{counts['matched']:,} matched entities here, "
          f"{counts['backfilled']} gained former register ids.")
    if counts["backfilled"]:
        print("Now run the entity dedup so the recovered pairs can merge:")
        print("  POST /scraper/deduplicate-entities  (or the scraper panel)")


def _args_backfill_former_registers(subparsers):
    """The arguments of `manage.py backfill-former-registers`."""
    # ensure-user: put a service account back after a rebuild. Idempotent, so the
    # import scripts can call it unconditionally.
    p_bfr = subparsers.add_parser('backfill-former-registers',
        help='Recover former register ids from historical GLEIF snapshot files')
    p_bfr.add_argument('snapshots', nargs='+',
                       help='Golden-copy lei2 CSV files (zip or csv), downloaded beforehand')
    p_bfr.add_argument('--confirm-database', required=True,
                       help='Must equal the configured ARCADEDB_DATABASE')
    p_bfr.set_defaults(func=cmd_backfill_former_registers)


def cmd_ensure_user(args):
    """Create or update a service account — idempotent, for use after a rebuild.

    `new-database.sh` drops the whole database, users included. Only the account
    named by ADMIN_EMAIL comes back, because the app re-provisions that one at
    startup; a separate scraper account simply vanishes, and the next
    `update.sh` dies on a 401 having scraped nothing. This is the step that puts
    it back.

    The password comes from the environment (default `ENSURE_USER_PASSWORD`),
    never from argv — an argument lands in shell history and in `ps` output for
    every user on the box. Existing accounts keep their password and only have
    role/verified corrected, so re-running is safe.

    Guarded like the other destructive-adjacent commands: this mints a
    privileged account from whatever the environment says, so it refuses to run
    unless --confirm-database matches the database actually configured.
    """
    import os
    import uuid as _uuid
    from app.auth.password_policy import password_policy_error
    from app.auth.security import hash_password
    from app.config import settings
    from app.db.arcadedb import run_sql

    if args.confirm_database != settings.ARCADEDB_DATABASE:
        print(f"refusing: --confirm-database must be {settings.ARCADEDB_DATABASE!r} "
              f"(the configured database), got {args.confirm_database!r}.")
        raise SystemExit(2)

    email = args.email.strip().lower()
    password = os.getenv(args.password_env, "")
    role = args.role

    rows = run_sql("SELECT email, role FROM User WHERE email = :e", {"e": email})
    if rows:
        run_sql("UPDATE User SET role = :r, email_verified = true WHERE email = :e",
                {"r": role, "e": email})
        print(f"{email}: already present — role set to {role}, email verified. "
              f"Password left alone.")
        return

    if not password:
        print(f"refusing: {email} does not exist and ${args.password_env} is empty, "
              f"so there is no password to create it with.")
        raise SystemExit(1)
    problem = password_policy_error(password)
    if problem:
        print(f"refusing: {problem}")
        raise SystemExit(1)

    run_sql("INSERT INTO User SET id = :id, email = :e, password_hash = :h, "
            "role = :r, email_verified = true, created_at = :now",
            {"id": str(_uuid.uuid4()), "e": email, "h": hash_password(password),
             "r": role, "now": _now_iso_manage()})
    print(f"{email}: created with role {role}, email verified.")


def _args_ensure_user(subparsers):
    """The arguments of `manage.py ensure-user`."""
    p_eu = subparsers.add_parser('ensure-user',
        help='Create or correct a service account (password from an env var, not argv)')
    p_eu.add_argument('--email', required=True, help='Account to create or correct')
    p_eu.add_argument('--role', default='contributor',
                      choices=['viewer', 'contributor', 'moderator', 'admin'],
                      help='Role to set (default: contributor)')
    p_eu.add_argument('--password-env', default='ENSURE_USER_PASSWORD',
                      help='Environment variable holding the password for a NEW account')
    p_eu.add_argument('--confirm-database', required=True,
                      help='Must match the configured database — this mints a privileged account')
    p_eu.set_defaults(func=cmd_ensure_user)


def _now_iso_manage() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def cmd_geocache_forget(args):
    """Erase one address from the geocode cache — table AND shared bucket.

    The erasure runbook's step: suppression covers the graph, but the address
    cache is keyed by the address text and outlives the record; and since the
    bucket mirror, a deleted row would come back on the next lookup."""
    from app.scraper import geo_cache
    r = geo_cache.forget(args.address)
    print(f"removed {r['rows']} row(s); bucket object "
          f"{'removed' if r['object'] else 'absent or store off'}")


def _args_geocache_forget(subparsers):
    """The arguments of `manage.py geocache-forget`."""
    # sec-holdings: read what an institutional filer OWNS (its own 13D/13G
    # filings), as opposed to a normal scrape which reads filings about a company.
    p_gf = subparsers.add_parser('geocache-forget',
        help='Erase one address from the geocode cache (table + shared bucket) — the erasure runbook step')
    p_gf.add_argument('address', help='The address text exactly as stored (see GeoCache.query)')
    p_gf.set_defaults(func=cmd_geocache_forget)


def cmd_sec_cache(args):
    """Report the on-disk EDGAR filing cache (SEC_CACHE_DIR)."""
    from app import objectstore
    from app.config import settings
    from app.scraper import sec_cache
    if not settings.SEC_CACHE_DIR and not objectstore.enabled():
        print("Neither SEC_CACHE_DIR nor the object store is set — the filing cache is off.")
        raise SystemExit(1)
    info = sec_cache.summary(settings.SEC_CACHE_DIR or None)
    if "local" in info:
        L = info["local"]
        print(f"local  {L['dir']}: {L['files']} file(s) in {L['filings']} filing(s) "
              f"from {L['filers']} filer(s), {L['bytes'] / 1_048_576:,.1f} MB gzipped")
    if "shared" in info:
        S = info["shared"]
        tail = f" — {S['error']}" if S.get("error") else ""
        print(f"shared {settings.OBJECT_STORE_BUCKET}/{S['prefix']}: {S['objects']} object(s), "
              f"{S['bytes'] / 1_048_576:,.1f} MB{tail}")
    ses = info["session"]
    print(f"this process: local {ses['hits']} hit / {ses['misses']} miss / {ses['writes']} written; "
          f"shared {ses['s3_hits']} hit / {ses['s3_writes']} written")


def _args_sec_cache(subparsers):
    """The arguments of `manage.py sec-cache`."""
    p_sc = subparsers.add_parser('sec-cache',
        help='On-disk EDGAR filing cache: stats')
    p_sc.add_argument('action', choices=['stats'])
    p_sc.set_defaults(func=cmd_sec_cache)


def cmd_sec_formd(args):
    """Ingest one issuer's board and officers from its newest SEC Form D.

    The private-company window: Form D is issuer-filed for a Reg D raise and
    is the only statutory family naming a private company's board. The company
    must already be in the graph with a CIK."""
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    settings.SCRAPER_SEC_EDGAR_ENABLED = True
    from app.scraper.runner_sec_filings import run_sec_formd
    result = run_sec_formd(args.company, force=args.force)
    if result["status"] == "fresh":
        print(f"Form D for {result['company']!r} already ingested "
              f"(filing of {result['filing_date']}); --force re-reads.")
        return
    if result["status"] in ("needs_sec_scrape", "no_filing"):
        print(result["detail"])
        raise SystemExit(1)
    if result["status"] != "ok":
        print(f"No entity in the graph matches {args.company!r}.")
        raise SystemExit(1)
    print(f"{result['total']} role edges for {result['company']!r} "
          f"from the {result['form']} filed {result['filing_date']}.")
    if result.get("corporate_skipped"):
        print(f"{result['corporate_skipped']} corporate related person(s) skipped "
              f"(GP vehicles are entities, not people).")


def _args_sec_formd(subparsers):
    """The arguments of `manage.py sec-formd`."""
    p_formd = subparsers.add_parser('sec-formd',
        help="One issuer's board/officers from its newest SEC Form D (private companies)")
    p_formd.add_argument('company', help='Company name as known to the graph')
    p_formd.add_argument('--force', action='store_true',
                         help='Re-read even if this filing is already ingested')
    p_formd.set_defaults(func=cmd_sec_formd)


def cmd_sec_ex21_history(args):
    """Date an issuer's Exhibit 21 subsidiaries by their oldest unbroken listing
    in earlier annual filings: a lower bound, marked as such."""
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    settings.SCRAPER_SEC_EDGAR_ENABLED = True
    from app.scraper.runner_sec_filings import run_sec_ex21_history
    r = run_sec_ex21_history(args.company, max_filings=args.max_filings)
    if r["status"] != "ok":
        print(r.get("detail") or f"{r['status']} for {args.company!r}")
        raise SystemExit(1)
    print(f"{r['total']} of {r['subsidiaries']} subsidiaries of {r['company']!r} dated "
          f"'owned since at least' (earliest {r['earliest_dated'] or '—'}), from "
          f"{r['readable']} readable of {r['filings']} annual filings back to "
          f"{r['oldest_filing']}; {r['unmatched']} named differently in the exhibit.")


def _args_sec_ex21_history(subparsers):
    """The arguments of `manage.py sec-ex21-history`."""
    p_ex21h = subparsers.add_parser('sec-ex21-history',
        help="Date an issuer's subsidiaries by their oldest listing in earlier 10-K Exhibit 21s "
             "(\"owned since at least\")")
    p_ex21h.add_argument('company', help='Company name as known to the graph')
    p_ex21h.add_argument('--max-filings', type=int, default=None,
                         help='Annual filings to read, newest first (default 25; ~2 requests each)')
    p_ex21h.set_defaults(func=cmd_sec_ex21_history)


def cmd_sec_ex21(args):
    """Ingest one issuer's statutory subsidiary list from its annual filing.

    Exhibit 21 of the 10-K (Exhibit 8.1 of a 20-F): the statutory who-owns-what
    the Wikidata subsidiary lists used to approximate. Significant subsidiaries
    only — that is the rulebook's own cut, not ours. The company must already
    be in the graph with a CIK."""
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    settings.SCRAPER_SEC_EDGAR_ENABLED = True
    from app.scraper.runner_sec_filings import run_sec_ex21
    result = run_sec_ex21(args.company, force=args.force)
    if result["status"] == "fresh":
        print(f"Exhibit 21 for {result['company']!r} already ingested "
              f"(filing of {result['filing_date']}). A newer annual filing opens "
              f"the gate by itself; --force re-reads now.")
        return
    if result["status"] in ("needs_sec_scrape", "no_exhibit"):
        print(result["detail"])
        raise SystemExit(1)
    if result["status"] != "ok":
        print(f"No entity in the graph matches {args.company!r} — "
              f"sec-ex21 enriches, it does not discover.")
        raise SystemExit(1)
    print(f"{result['total']} subsidiary edges for {result['company']!r} "
          f"from the {result['form']} filed {result['filing_date']}.")
    if result.get("unmapped_jurisdictions"):
        print(f"{result['unmapped_jurisdictions']} jurisdiction(s) could not be "
              f"mapped to a country code — stored as text only.")
    print("Note: filers list only SIGNIFICANT subsidiaries; absence proves nothing.")


def _args_sec_ex21(subparsers):
    """The arguments of `manage.py sec-ex21`."""
    p_ex21 = subparsers.add_parser('sec-ex21',
        help="One issuer's statutory subsidiary list from its 10-K Exhibit 21")
    p_ex21.add_argument('company', help='Company name as known to the graph')
    p_ex21.add_argument('--force', action='store_true',
                        help='Re-read even if this annual filing is already ingested')
    p_ex21.set_defaults(func=cmd_sec_ex21)


def cmd_sec_acquisitions(args):
    """Ingest the acquisitions one filer's own 10-K / 10-Q XBRL facts state:
    acquirer → acquired company, the closing date as a stated start, the price
    paid — read from fields. The company must already be in the graph with a
    CIK. Only closed deals (a consideration-transferred fact); announced ones
    are counted and left alone."""
    from app.config import settings
    settings.SCRAPER_ENABLED = True
    settings.SCRAPER_SEC_EDGAR_ENABLED = True
    from app.scraper.runner_sec_filings import run_sec_acquisitions
    result = run_sec_acquisitions(args.company, force=args.force, max_filings=args.max_filings)
    if result["status"] == "fresh":
        print(f"Acquisitions of {result['company']!r} already ingested from its newest "
              f"10-K / 10-Q. A newer filing opens the gate by itself; --force re-reads now.")
        return
    if result["status"] in ("needs_sec_scrape", "no_filings"):
        print(result["detail"])
        raise SystemExit(1)
    if result["status"] != "ok":
        print(f"No entity in the graph matches {args.company!r} — "
              f"sec-acquisitions enriches, it does not discover.")
        raise SystemExit(1)
    print(f"{result['total']} acquisition edges for {result['company']!r} from "
          f"{result['filings']} filings ({result['enriched']} already listed, now dated "
          f"and priced; {result['shortcuts']} redundant with a chain; "
          f"{result['pending_only']} pending deals not written).")
    for s in result["scraped"]:
        price = f"{s['value_usd'] / 1e9:.2f} bn USD" if s.get("value_usd") else "price not stated"
        print(f"  {s['name']}: closed {s['since'] or 'date not stated'}, {price} "
              f"({s['form']} filed {s['filing_date']}, {s['outcome']})")
    print("Note: filers tag only MATERIAL acquisitions; absence proves nothing.")


def _args_sec_acquisitions(subparsers):
    """The arguments of `manage.py sec-acquisitions`."""
    p_acq = subparsers.add_parser('sec-acquisitions',
        help="One filer's acquisitions from its own 10-K / 10-Q XBRL facts "
             "(acquirer → acquired company, closing date, price)")
    p_acq.add_argument('company', help='Acquirer name as known to the graph')
    p_acq.add_argument('--force', action='store_true',
                       help='Re-read even if the newest 10-K / 10-Q is already ingested')
    p_acq.add_argument('--max-filings', type=int, default=None,
                       help='10-K / 10-Q filings to read, newest first (default 8; ~2 requests each)')
    p_acq.set_defaults(func=cmd_sec_acquisitions)


def cmd_sec_13f(args):
    """Ingest one issuer's institutional holders from Form 13F filings.

    The inverse of sec-holdings: WHO HOLDS this company, including everyone
    below the 5% line that 13D/G never shows. The company must already be in
    the graph. Percentages are computed from share counts against shares
    outstanding — 13F reports counts and dollars, never percentages — and a
    company with no XBRL denominator (a private issuer like SpaceX) keeps the
    counts with no percentage, which is honest.
    """
    from app.config import settings
    # Manual command: flip the flags for this run, like the gleif commands do —
    # sec-holdings requiring pre-set env flags is a known wart, not a pattern.
    settings.SCRAPER_ENABLED = True
    settings.SCRAPER_SEC_EDGAR_ENABLED = True
    from app.scraper.runner_sec_filings import run_sec_13f
    result = run_sec_13f(args.company, limit=args.limit,
                         window_days=args.window_days, force=args.force)
    if result["status"] == "fresh":
        print(f"13F for {result['company']!r} is current (last run {result['last_run']}); "
              f"new filings are due by {result['next_deadline']}. --force re-reads anyway.")
        return
    if result["status"] == "needs_sec_scrape":
        print(result["detail"])
        raise SystemExit(1)
    if result["status"] not in ("ok", "partial"):
        print(f"No entity in the graph matches {args.company!r} — "
              f"sec-13f enriches, it does not discover.")
        raise SystemExit(1)
    out = int(result.get("shares_outstanding") or 0)
    print(f"{result['total']} holder edges for {result['company']!r} "
          f"(period {result.get('period')}, cusip {result.get('cusip')}).")
    print(f"Read {result['filings_fetched']} of {result['filings_total']} filings "
          f"on EDGAR — raise --limit for more of a widely-held issuer.")
    print("Percentages computed against shares outstanding: "
          + (f"{out:,.0f}" if out else "UNKNOWN (no XBRL) — counts only, no percentages."))
    if result["status"] == "partial":
        # what was read is written; the quarter is not marked as read (findings
        # items 331, 343, 362), so the same command reads again without --force
        print(f"PARTIAL: {result['searches_failed']} search(es) of EDGAR's full-text index were not answered "
              f"and {result['tables_failed']} filing(s) not read, so holders may be missing. Run the command again.")
        raise SystemExit(1)


def _args_sec_13f(subparsers):
    """The arguments of `manage.py sec-13f`."""
    p_13f = subparsers.add_parser('sec-13f',
        help="Institutional holders of one company from Form 13F (the sub-5%% view)")
    p_13f.add_argument('company', help='Company name as known to the graph')
    p_13f.add_argument('--limit', type=int, default=100,
                       help='Filers to read beside those the graph knows, for each search — every CUSIP '
                            'and the name (relevance-ordered; default 100)')
    p_13f.add_argument('--force', action='store_true',
                       help='Ignore the quarterly deadline gate and re-read now')
    p_13f.add_argument('--window-days', type=int, default=None,
                       help='Only filings from the last N days — one quarter plus the '
                            '45-day deadline, so only CURRENT positions come in. 0 = all time')
    p_13f.set_defaults(func=cmd_sec_13f)


def cmd_sec_holdings(args):
    """Ingest the >5% stakes one SEC filer discloses in other companies.

    The mirror of a normal SEC scrape, which reads filings ABOUT a company. An
    asset manager has none of those — it is privately held and not a listed
    issuer — so its node stays empty until its own 13D/13G filings are read.

    Keyed on CIK: Vanguard's live book is filed by VANGUARD CAPITAL MANAGEMENT
    LLC (0002100119), not the VANGUARD GROUP INC (0000102909) you would search
    for. Pass --succeeds to record that handover as a SUCCEEDED_BY edge.
    """
    from app.scraper.runner_sec_filings import run_sec_holdings
    result = run_sec_holdings(args.cik, limit=args.limit, succeeds_cik=args.succeeds)
    if result["status"] != "ok":
        print(f"No EDGAR filer found for CIK {args.cik}.")
        raise SystemExit(1)
    print(f"{result['filer']}: {result['total']} holdings written "
          f"({result['ended']} already ended, {result.get('affiliates', 0)} affiliated managers linked).")
    if result.get("succession"):
        print(f"  succession: {result['succession']['predecessor']} → "
              f"{result['succession']['successor']}")


def _args_sec_holdings(subparsers):
    """The arguments of `manage.py sec-holdings`."""
    p_sh = subparsers.add_parser('sec-holdings',
                                 help="Ingest the >5%% stakes a SEC filer discloses in others")
    p_sh.add_argument('cik', help='CIK of the filer (e.g. 0002100119 for Vanguard Capital Management)')
    p_sh.add_argument('--limit', type=int, default=100, help='Max subject companies (default 100)')
    p_sh.add_argument('--succeeds', help='CIK this filer took over from → SUCCEEDED_BY edge')
    p_sh.set_defaults(func=cmd_sec_holdings)


def cmd_list_mixed_generations(args):
    """Name every Person whose own names carry two different generational
    marks — "…, Sr." beside "…, Jr." — the shape a relative folded into a node
    leaves behind (app.generations). The duplicate scan refuses that merge since
    2026-10-25; these are the ones made before, to split by hand."""
    from app.generations import mixed_generation_persons
    rows = mixed_generation_persons()
    print(f"{len(rows)} person(s) carry mixed generational marks")
    for r in rows:
        print(f"  {r['full_name']} ({r['id']}; wikidata {r['wikidata_id'] or '-'}, cik {r['sec_cik'] or '-'}): "
              f"{'/'.join(r['marks'])} — aliases: {', '.join(r['alias'])}")


def _args_list_mixed_generations(subparsers):
    """The arguments of `manage.py list-mixed-generations`."""
    p_lmg = subparsers.add_parser('list-mixed-generations',
        help="Persons whose names carry both Sr. and Jr. (or II and III) — a relative folded in by a merge; "
             "report only, split by hand")
    p_lmg.set_defaults(func=cmd_list_mixed_generations)


def cmd_finish(args):
    """The finishing steps a caller's profile needs, in order (app/finishing.py)."""
    from app import finishing
    skip = [name for part in (args.skip or []) for name in part.split(",") if name]
    try:
        if args.list:
            print("\n".join(finishing.listing(args.profile, skip)))
            return
        code = finishing.run(args.profile, only=args.only, skip=skip, db_url=args.db_url,
                             isin_dir=args.isin_dir, geocode_limit=args.geocode_limit, dry_run=args.dry_run)
    except ValueError as exc:
        print(f"finish: {exc}", file=sys.stderr)
        sys.exit(2)
    sys.exit(code)


def _args_finish(subparsers):
    """The arguments of `manage.py finish`."""
    # finish: the one list of finishing steps (app/finishing.py) — what the import
    # scripts, the nightly delta and the rebuild each run after their load.
    p_fin = subparsers.add_parser('finish',
        help="Run the finishing steps a load needs, in order: --profile import (after a bulk import), "
             "nightly (after the GLEIF delta) or after-scrapes (after a batch of scrapes)")
    p_fin.add_argument('--profile', required=True, choices=['import', 'nightly', 'after-scrapes'])
    p_fin.add_argument('--list', action='store_true',
                       help='Print the steps (name<TAB>label) and run nothing')
    p_fin.add_argument('--dry-run', dest='dry_run', action='store_true',
                       help='Print each manage.py command the run would make and run nothing')
    p_fin.add_argument('--only', help='Run this one step and exit with its exit code')
    p_fin.add_argument('--skip', action='append',
                       help='Leave a step out (repeat, or separate with commas)')
    p_fin.add_argument('--db-url', dest='db_url', help='Direct database URL, for the steps that take one')
    p_fin.add_argument('--isin-dir', dest='isin_dir',
                       help="Where GLEIF's LEI-ISIN file is kept (the securities bridge)")
    p_fin.add_argument('--geocode-limit', dest='geocode_limit', type=int,
                       help='Max entities the geocode step takes this run')
    p_fin.set_defaults(func=cmd_finish)


def cmd_heal_ends_at_dissolution(args):
    """Close every open holding and seat of a dissolved company on its
    `dissolved_on` (app.dissolution.heal_ends_at_dissolution): the rule the
    Wikidata writer applies since 2026-10-25, for a database written before
    it or loaded in bulk. Founders stay open; an edge the source dates after
    the dissolution is reported, not closed. Dry run unless --apply."""
    from app.dissolution import heal_ends_at_dissolution
    res = heal_ends_at_dissolution(apply=args.apply)
    verb = "closed" if args.apply else "would close (dry run — add --apply)"
    print(f"{res['closed']} open holdings and seats of {res['companies']} dissolved companies {verb}; "
          f"{res['founders_kept']} founder roles kept open; "
          f"{res['after_dissolution']} edges dated after the dissolution left open")
    for line in res["lines"]:
        print("  " + line)


def _args_heal_ends_at_dissolution(subparsers):
    """The arguments of `manage.py heal-ends-at-dissolution`."""
    p_hed = subparsers.add_parser('heal-ends-at-dissolution',
        help="Close every open holding and seat of a dissolved company on its dissolved_on "
             "(until_reason = dissolution); founders stay open. Dry run unless --apply")
    p_hed.add_argument('--apply', action='store_true', help='Write the change (default: count only)')
    p_hed.set_defaults(func=cmd_heal_ends_at_dissolution)


def cmd_wikidata_suggestions(args):
    """What the registers would correct on Wikidata: a CSV of findings and a
    QuickStatements batch of the confident additions, for a person to review
    and submit. Reads the graph, Wikidata, GLEIF and EDGAR; writes nothing to
    either (app.scraper.wikidata_suggestions)."""
    import os
    from app.scraper.wikidata_suggestions import build_report, write_report
    report = build_report(limit=args.limit)
    paths = write_report(report, os.path.expanduser(args.out))
    c = report["counts"]
    print(f"{c.get('nodes', 0)} nodes with a Wikidata item, "
          f"{c.get('refused_pairs', 0)} item{'' if c.get('refused_pairs') == 1 else 's'} "
          "refused for a node without one; findings: "
          + ", ".join(f"{k} {v}" for k, v in sorted(c.items())
                      if k not in ("nodes", "items", "refused_pairs")))
    print(f"CSV: {paths['csv']}")
    print(f"QuickStatements: {paths['quickstatements']} ({paths['statements']} statements)")


def _args_wikidata_suggestions(subparsers):
    """The arguments of `manage.py wikidata-suggestions`."""
    p_wds = subparsers.add_parser('wikidata-suggestions',
        help="What GLEIF and EDGAR would correct on Wikidata (LEI P1278, CIK P5531): a CSV of "
             "findings + a QuickStatements batch of the confident additions. Read-only; a person submits")
    p_wds.add_argument('--out', default='.', help='Directory for the two files (default: the current one)')
    p_wds.add_argument('--limit', type=int, help='Only the first N nodes (by item id)')
    p_wds.set_defaults(func=cmd_wikidata_suggestions)


def cmd_schema_audit(args):
    """Name every property the stored rows carry that the schema does not
    declare (app.db.schema.undeclared_properties) — a typo'd writer, a field
    nobody put into the ledger, or a leftover of a renamed one. Samples
    --sample rows per type (default 5000). Exit 1 when it finds any."""
    from app.db.schema import undeclared_properties
    drift = undeclared_properties(sample=args.sample)
    if not drift:
        print("Every stored property is declared.")
        return
    def _what(d: dict) -> str:
        return "null only — a leftover to REMOVE" if d["null_only"] else f"{d['rows']} rows"
    for vtype, props in drift.items():
        print(f"{vtype}: " + ", ".join(f"{p} ({_what(d)})" for p, d in props.items()))
    print(f"\n{sum(len(v) for v in drift.values())} undeclared propert(y|ies) on {len(drift)} type(s) — "
          "declare them in app/db/schema.py, or remove the leftovers")
    sys.exit(1)


def _args_schema_audit(subparsers):
    """The arguments of `manage.py schema-audit`."""
    p_sa = subparsers.add_parser('schema-audit',
        help="Name every stored property the schema does not declare (a typo'd writer, an "
             "undeclared field, a leftover). Samples --sample rows per type; exit 1 on drift")
    p_sa.add_argument('--sample', type=int, default=5000, help='Rows read per type (default 5000)')
    p_sa.set_defaults(func=cmd_schema_audit)


def cmd_init_schema(args):
    from app.config import settings
    from app.db.arcadedb import NoDatabase, create_database
    from app.db.schema import ensure_indexes
    if args.create_database:
        try:
            created = create_database()
        except (ConnectionError, NoDatabase) as exc:
            print(f"No database created — {exc}")
            sys.exit(1)
        print(f"Database '{settings.ARCADEDB_DATABASE}' " + ("created." if created else "is there already."))
    result = ensure_indexes()
    if result.get("skipped"):
        sys.exit(1)                      # ensure_indexes has said why
    print(f"Schema bootstrap: {len(result['ok'])} applied, {len(result['failed'])} failed")
    for f in result["failed"]:
        print(f"  FAILED: {f['stmt']}\n          -> {f['error']}")


def _args_init_schema(subparsers):
    """The arguments of `manage.py init-schema`."""
    p_schema = subparsers.add_parser('init-schema', help='Create vertex types and indexes')
    p_schema.add_argument('--create-database', action='store_true',
                          help='First create the configured database if the server does not have it')
    p_schema.set_defaults(func=cmd_init_schema)


def cmd_sample_data(args):
    """Fill an empty database on this computer with invented companies, people and
    accounts (`sample_data.py`; what there is to see: docs/sample-data.md)."""
    import sample_data
    from app.db.arcadedb import NoDatabase
    from app.db.schema import ensure_indexes
    try:
        why = sample_data.wrong_place()                 # before anything is written, the schema included
        if not why:
            if ensure_indexes().get("skipped"):
                sys.exit(1)                             # ensure_indexes has said why
            if sample_data.already_there():
                print("The sample data is in this database already; nothing changed.")
                return
            why = sample_data.not_empty()
    except (ConnectionError, NoDatabase) as exc:
        why = str(exc)
    if why:
        print(f"No sample data written — {why}.")
        sys.exit(1)
    counts = sample_data.write()
    print("Sample data written: " + ", ".join(f"{n} {what}" for what, n in counts.items()))
    print(f"Search for Tesselane. Sign in as {', '.join(sample_data.ACCOUNTS)} — password {sample_data.PASSWORD}")


def _args_sample_data(subparsers):
    """The arguments of `manage.py sample-data`."""
    p_sample = subparsers.add_parser('sample-data',
        help='Fill an empty database on this computer with invented companies, people and accounts')
    p_sample.set_defaults(func=cmd_sample_data)


def cmd_duplicate_names(args):
    """List same-name entity duplicates (same company under different LEIs/ids)
    for review after an import."""
    from app.scraper.maintenance import count_duplicate_entity_names, find_duplicate_entity_names
    c = count_duplicate_entity_names()
    print(f"Duplicate-name groups: {c['duplicate_name_groups']}  "
          f"(redundant nodes: {c['redundant_nodes']})")
    for g in find_duplicate_entity_names(limit=getattr(args, "limit", None) or 50,
                                         min_confidence=getattr(args, "min_confidence", None)):
        print(f"\n  [{g['confidence']}] {g['name_normalized']!r}  ({g['count']} nodes):")
        for m in g["members"]:
            print(f"    {m.get('id'):<28} {m.get('name')!r:40} "
                  f"country={m.get('country')} lei={m.get('lei_id')} "
                  f"wd={m.get('wikidata_id')} addr={m.get('registered_address')}")


def _args_duplicate_names(subparsers):
    """The arguments of `manage.py duplicate-names`."""
    # duplicate-names command
    p_dn = subparsers.add_parser('duplicate-names',
        help='List same-name entity duplicates (same company under different LEIs) for review')
    p_dn.add_argument('--limit', type=int, default=50, help='Max groups to list (default 50)')
    p_dn.add_argument('--min-confidence', choices=['definitive', 'high', 'medium', 'low'],
                      help='Only show groups at least this confident they are the same company')
    p_dn.set_defaults(func=cmd_duplicate_names)


def cmd_backfill_search(args):
    """Write the FULL_TEXT-indexed `search_text` of every row that has none, as the
    writers make it (`app.searchable`), so `/search` finds it. Batched to stay under
    the DB proxy timeout; a row without a name gets an empty text, or it would be
    read again for ever."""
    from app.db.arcadedb import run_sql, run_sqlscript
    from app.searchable import COMPANY_FIELDS, of_company, searchable
    batch = getattr(args, "batch", None) or 2000
    kinds = (("Entity", COMPANY_FIELDS, of_company),
             ("Person", ("full_name", "aliases"), lambda p: searchable(p.get("full_name"), *(p.get("aliases") or []))))
    for t, fields, text in kinds:
        total = 0
        while True:
            try:
                rows = run_sql(f"SELECT @rid AS rid, {', '.join(fields)} FROM {t} WHERE search_text IS NULL LIMIT {batch}") or []
            except RuntimeError as exc:
                if "was not found" not in str(exc):
                    print(f"  {t}: {exc}")
                break
            if rows:
                run_sqlscript("\n".join(f"UPDATE {r['rid']} SET search_text = :t{k};" for k, r in enumerate(rows)),
                              {f"t{k}": text(r) for k, r in enumerate(rows)})
                total += len(rows)
                print(f"  {t}: +{len(rows)} (total {total})")
            if len(rows) < batch:
                break
        print(f"  Done {t}: {total} rows")
    print("Backfill complete. Ensure the FULL_TEXT index exists: python manage.py init-schema")


def _args_backfill_search(subparsers):
    """The arguments of `manage.py backfill-search`."""
    # backfill-search command
    p_bfs = subparsers.add_parser('backfill-search',
        help='Fill the FULL_TEXT search_text column of the rows that have none')
    p_bfs.add_argument('--batch', type=int, default=2000,
                       help='Rows updated per request — keep under the DB proxy timeout (default 2000)')
    p_bfs.set_defaults(func=cmd_backfill_search)


def cmd_rebuild_search(args):
    """REBUILD the FULL_TEXT search indexes so /search (CONTAINSTEXT) finds every row.
    Needed after a non-bulk import (e.g. the --only test subset): entities are written
    with search_text set, but the FULL_TEXT index isn't maintained incrementally, so
    freshly imported companies aren't findable until this runs. Instant on a small
    test-only DB; minutes on the full ~4M graph."""
    _apply_direct_db_url(args)
    from app.db.schema import rebuild_fulltext_indexes
    res = rebuild_fulltext_indexes(hard=getattr(args, "hard", False))
    print(f"FULL_TEXT rebuilt (hard={getattr(args, 'hard', False)}): "
          f"ok={res.get('ok')} failed={res.get('failed')}")


def _args_rebuild_search(subparsers):
    """The arguments of `manage.py rebuild-search`."""
    # rebuild-search command (make freshly non-bulk-imported rows findable via /search)
    p_rbs = subparsers.add_parser('rebuild-search',
        help='REBUILD the FULL_TEXT search indexes (run after a non-bulk / --only import)')
    p_rbs.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_rbs.add_argument('--hard', action='store_true',
        help='DROP + re-CREATE the FULL_TEXT indexes before rebuilding — recovers a '
             'stuck/corrupted index a plain REBUILD reports "ok" on but never repopulates. '
             'Run against --db-url http://localhost:2480 to avoid a proxy read-timeout.')
    p_rbs.set_defaults(func=cmd_rebuild_search)


def cmd_wipe_source(args):
    """Delete ONE source's data (edges + the nodes only it created). There is no
    whole-database wipe — a fresh dev start is a database DROP. Guards mirror the
    old wipe-data: an opt-in env var, a --confirm-database that must match the
    connected DB, and a final interactive retype (of the source name)."""
    import os
    from app.config import settings
    from app.scraper.maintenance import wipe_source

    target_db = settings.ARCADEDB_DATABASE
    source = args.source

    # Guard 1 — a dedicated opt-in var (NOT DEBUG, so debugging prod can't arm it).
    if os.getenv("ALLOW_DESTRUCTIVE_WIPE", "").lower() not in ("1", "true", "yes"):
        print("wipe-source is disabled. Set ALLOW_DESTRUCTIVE_WIPE=true to enable it.")
        print("(Not tied to DEBUG on purpose, so debugging prod cannot arm a delete.)")
        sys.exit(1)

    # Guard 2 — name the database you intend to modify; it must match the connected one.
    confirm_db = getattr(args, "confirm_database", None)
    if not confirm_db:
        print(f"Refusing: connected database is '{target_db}'.")
        print(f"Re-run with --confirm-database {target_db} to confirm the target.")
        sys.exit(1)
    if confirm_db != target_db:
        print(f"Refusing: --confirm-database '{confirm_db}' does not match the "
              f"connected database '{target_db}'.")
        sys.exit(1)

    # Guard 3 — final interactive check: retype the SOURCE name (the delete target).
    if not args.yes:
        print(f"This will delete the '{source}' source's data from '{target_db}': its ownership/")
        print("role edges and the nodes ONLY it created. Nodes another source also references")
        print("are kept. Other sources, user accounts and config are NOT affected.")
        print("(There is no whole-DB wipe — drop the database for a fresh start.)")
        confirm = input(f"Retype the source name '{source}' to confirm: ")
        if confirm.strip() != source:
            print("Aborted.")
            sys.exit(1)

    _apply_direct_db_url(args)   # point straight at ArcadeDB so the reindex isn't cut off by a proxy timeout
    prefixes = [p.strip() for p in (getattr(args, "id_prefix", None) or "").split(",") if p.strip()]
    try:
        result = wipe_source(source, batch=getattr(args, "batch", None) or 10000,
                             id_prefixes=prefixes or None)
    except ValueError as exc:
        print(exc)
        sys.exit(1)
    edges = sum(result["edges"].values())
    nodes = sum(result["nodes"].values())
    print(f"Wiped source '{source}': {edges:,} edges, {nodes:,} nodes deleted.")
    print(f"  edges: {result['edges']}")
    print(f"  nodes: {result['nodes']}")
    if result.get("reset_import_state"):
        print("  reset GLEIF import checkpoints (re-baseline with full-import.sh before the delta cron).")
    if result.get("reindexed") is False:
        print(f"  ⚠️ index rebuild failed ({result.get('reindex_error')}) — run REBUILD INDEX * "
              "against ArcadeDB (e.g. --db-url http://localhost:2480) before any re-import.")
    else:
        print(f"  rebuilt indexes (cleared stale entries from the deletes): {result.get('reindexed')}")
    print("Done.")


def _args_wipe_source(subparsers):
    """The arguments of `manage.py wipe-source`."""
    # wipe-source command (replaces the removed whole-DB wipe-data; drop the
    # database for a fresh start instead)
    p_wipe = subparsers.add_parser('wipe-source',
                                   help="Delete ONE source's data (its edges + the nodes only it created). "
                                        "No whole-DB wipe — drop the database for a fresh start.")
    p_wipe.add_argument('--source', required=True,
                        help='Source name to delete, e.g. "UK PSC" / "GLEIF" / "Wikidata" / "SEC EDGAR"')
    p_wipe.add_argument('--confirm-database',
                        help='Name of the connected database; must match, to confirm the target')
    p_wipe.add_argument('--yes', action='store_true', help='Skip the interactive retype-the-source-name prompt')
    p_wipe.add_argument('--batch', type=int, default=10000,
                        help='Rows deleted per request — keep each well under the DB proxy timeout (default 10000)')
    p_wipe.add_argument('--id-prefix',
                        help='Comma-separated node id prefixes for this source (e.g. "chpsc:,gb-coh:" for UK PSC) — '
                             'deletes nodes by an indexed id range instead of an unindexed source_id scan (much '
                             'faster on millions of rows). Still degree-aware + source_id-guarded.')
    p_wipe.add_argument('--db-url',
                        help='Override ARCADEDB_URL — point straight at ArcadeDB (only via an SSH tunnel to the DB '
                             'host; localhost here is the test container) so the reindex is not cut off by a proxy timeout')
    p_wipe.set_defaults(func=cmd_wipe_source)


def cmd_geocode(args):
    from app.config import settings
    settings.GEOCODING_ENABLED = True
    from app.scraper.geocode_backfill import backfill
    result = backfill(limit=args.limit, target=args.target)
    for name, p in result["passes"].items():
        print(f"  {name:10} geocoded {p['geocoded']} of {p['total']} candidates")
    print(f"Geocoded {result['geocoded']} of {result['entities_total']} candidates")


def _args_geocode(subparsers):
    """The arguments of `manage.py geocode`."""
    # geocode command
    p_geo = subparsers.add_parser('geocode',
        help='Backfill entity coordinates via Nominatim (headquarters AND registered office)')
    p_geo.add_argument('--limit', type=int, help='Max entities to geocode this run')
    p_geo.add_argument('--target', default='both', choices=['both', 'hq', 'registered'],
                       help="Which address to geocode (default both — a company has two places)")
    p_geo.set_defaults(func=cmd_geocode)


def cmd_backfill_industry(args):
    """Give every company a sector its sources already know (app.industry):
    EDGAR's SIC code for SEC filers, the register's SIC codes for UK companies."""
    from app.scraper.industry_fill import backfill
    res = backfill(limit=args.limit)
    for c in res["sec_changes"][:20]:
        print(f"  {c['name'][:40]:42} SIC {c['code']}  → NACE {c['nace'] or '—'}")
    print(f"SEC: {res['sec_filled']} of {res['sec_candidates']} filers given a code; "
          f"UK: {res['uk_statements']} statements for {res['uk_companies']} companies")
    if res.get("sec_no_filer_record") or res.get("sec_no_filer_record_resting"):
        print(f"SEC: {res['sec_no_filer_record']} CIK(s) newly without a filing list of their own, "
              f"{res['sec_no_filer_record_resting']} left alone until their recheck (findings item 210)")


def _args_backfill_industry(subparsers):
    """The arguments of `manage.py backfill-industry`."""
    # backfill-industry: EDGAR's SIC + the UK register's SIC codes -> IndustryCode statements + nace_code
    p_ind = subparsers.add_parser('backfill-industry',
        help="Give every company a sector its sources already know: SEC filers' SIC from EDGAR, "
             "UK companies' SIC codes from the stored register snapshot (NACE Rev. 2 tree)")
    p_ind.add_argument('--limit', type=int, help='Max SEC filers to fetch this run')
    p_ind.set_defaults(func=cmd_backfill_industry)


def cmd_gen_federation_key(args):
    from app.federation_keys import generate_keypair, fingerprint
    priv, pub = generate_keypair()
    print("Ed25519 federation signing keypair generated.\n")
    print("Set this SECRET on your instance (env var, never commit):")
    print(f"  FEDERATION_SIGNING_KEY={priv}\n")
    print("Share this PUBLIC key with peers so they can verify your exports:")
    print(f"  public_key={pub}")
    print(f"  key_id={fingerprint(pub)}")


def _args_gen_federation_key(subparsers):
    """The arguments of `manage.py gen-federation-key`."""
    p_fedkey = subparsers.add_parser('gen-federation-key',
        help='Generate an Ed25519 signing keypair for federation')
    p_fedkey.set_defaults(func=cmd_gen_federation_key)


def cmd_backup_database(args):
    """Take a consistent online backup of the connected database.

    The file is written by the SERVER, into its own backup directory — the
    command cannot choose a path — so all this prints is the filename. On a
    production box, where the database is local, ~/scripts/backup-database.sh
    wraps this to verify, rotate and copy the archive off the machine.
    """
    _apply_direct_db_url(args)
    from app.db.backup import backup_database, BackupError
    try:
        res = backup_database()
    except BackupError as exc:
        print(f"BACKUP FAILED: {exc}")
        raise SystemExit(1)
    print(f"Backed up '{res['database']}' on the server.")
    # Machine-readable last line: the wrapper script reads the filename from it.
    print(f"backup_file={res['file']}")


def _args_backup_database(subparsers):
    """The arguments of `manage.py backup-database`."""
    # backup-database: server-side online backup (app/db/backup.py explains why a
    # disk snapshot is not a substitute).
    p_bk = subparsers.add_parser('backup-database',
        help="Take a consistent online backup (written to the SERVER's backup directory)")
    p_bk.add_argument('--db-url', help='Override ARCADEDB_URL for this run')
    p_bk.set_defaults(func=cmd_backup_database)


#: Every command's arguments, in the order `manage.py --help` lists the commands. A new
#: command is a `cmd_…` function, an `_args_…` function below it, and a line here.
COMMANDS = (
    _args_gen_federation_key,
    _args_list_mixed_generations,
    _args_heal_ends_at_dissolution,
    _args_wikidata_suggestions,
    _args_schema_audit,
    _args_init_schema,
    _args_sample_data,
    _args_duplicate_names,
    _args_backfill_search,
    _args_rebuild_search,
    _args_merge_entities,
    _args_dedupe_entities,
    _args_dedupe_persons,
    _args_prove_persons,
    _args_undo_person_merge,
    _args_audit_registers,
    _args_audit_psc_registers,
    _args_mark_shortcuts,
    _args_wipe_source,
    _args_geocode,
    _args_backfill_industry,
    _args_gleif_succession,
    _args_gleif_rr,
    _args_gleif_rr_history,
    _args_gleif_repex,
    _args_ch_psc,
    _args_ch_psc_update,
    _args_ch_company_data,
    _args_gleif_lei_cdf,
    _args_import_lock,
    _args_gleif_isin_bridge,
    _args_gleif_update,
    _args_flag_nominees,
    _args_close_reported_by_parent,
    _args_close_ended_classes,
    _args_sec_name_list,
    _args_ch_officers,
    _args_write_table_statements,
    _args_write_group_history,
    _args_close_absent_from_table,
    _args_proxy_footnotes,
    _args_second_reader,
    _args_departure_reader,
    _args_statement_overlaps,
    _args_statement_explanations,
    _args_mark_statement_overlaps,
    _args_close_held_by_subsidiary,
    _args_mark_stale,
    _args_mark_own_lists,
    _args_mark_company_shares,
    _args_mark_share_deals,
    _args_mark_merger_estimates,
    _args_quality_report,
    _args_weekly_report,
    _args_source_calls,
    _args_alerts,
    _args_prune_analytics,
    _args_geocache_forget,
    _args_sec_cache,
    _args_sec_formd,
    _args_sec_ex21,
    _args_sec_ex21_history,
    _args_sec_acquisitions,
    _args_sec_13f,
    _args_sec_holdings,
    _args_set_password,
    _args_backfill_former_registers,
    _args_ensure_user,
    _args_finish,
    _args_backup_database,
)


def _build_parser():
    parser = argparse.ArgumentParser(description='Owlgraph management')
    subparsers = parser.add_subparsers()
    for add_arguments in COMMANDS:
        add_arguments(subparsers)
    return parser


if __name__ == "__main__":
    args = _build_parser().parse_args()
    if hasattr(args, 'func'):
        # count every call to an outside source and the bucket this command makes,
        # flushed each minute and at exit (app/source_calls.py)
        from app import source_calls
        source_calls.start()
        args.func(args)
    else:
        _build_parser().print_help()
