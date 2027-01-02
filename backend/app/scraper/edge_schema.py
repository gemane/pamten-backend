"""
The one place that knows what sits on an edge.

Eight bugs in two days shared a single shape: a property added to one code path
and not its siblings. The worst offenders were the merge paths, which RECREATE
an edge from a hand-written property list — four such blocks existed, the
newest docstring knew about three of them, and the lists were between 6 and 18
properties long against a real universe of 25. Every gap was silent: the merge
succeeded, the edge existed, the data was simply gone.

The obvious generic fix — copy ``properties(r)`` server-side — is unavailable:
prod ArcadeDB silently no-ops cross-edge property reads (see the arcadedb
gotchas memory; it shipped broken twice before being understood). So the
mechanism here is the opposite: the property list is **data**, and the Cypher
fragments are **derived** from it with bound ``$params``, which is the one
write shape proven reliable on prod.

Adding a property to an edge now means adding it to the tuple below — once.
The merge paths carry it automatically, and the parity test in
``tests/scraper/test_writer_parity.py`` fails on any writer that invents a
property this module does not know.
"""

#: Every property any writer puts on an OWNS edge. Audited 2026-08-29 across
#: all 13 writers (runner ×2, bulk_import, companies_house_psc,
#: ch_psc_incremental ×2, gleif_incremental ×2, maintenance ×3, persons,
#: federation, relationships). Order is cosmetic; membership is the contract.
OWNS_PROPS: tuple = (
    "stake_percent",
    "voting_power_pct",
    "ownership_type",
    "since",
    "until",
    "until_reason",
    # The record that states the end, where a rule set it (`until_reason`): the
    # Form 25, the issuer's table, the estate's first statement. The rules write
    # it with a bare UPDATE, and until 2026-12-30 it was not in this list: every
    # merge of two entries kept the end and lost its source.
    "until_source_url",
    "source_id",
    "credibility_score",
    "source_url",
    "source_date",
    "last_scraped_at",
    "interest_types",
    "direct_or_indirect",
    "psc_self_link",
    "share_class",
    "shares",
    "shares_outstanding",
    # The filing date `shares_outstanding` comes from, when it is NEWER than
    # the holder's own filing: the stake was re-divided by the issuer's latest
    # stated total (sec_13dg._restate_against_newest_denominator). Unset when
    # the total is the holder's own filing's.
    "denominator_date",
    # What the statement FILED, when `stake_percent` is its count re-divided by
    # a newer total (`denominator_date` set): the holder's own percent, of the
    # class as it was then. Kept because it is what the holder and the issuer
    # knew: Morgan Stanley filed 4.9 % of Teleflex, which a later buyback makes
    # 5.45 % — and the issuer's table of April, which lists the holders of more
    # than 5 %, was right to leave it out (findings item 250). Unset where the
    # stake is the filed figure.
    "filed_stake_percent",
    # The day the filing states the position as of — a 13D/G cover's "date of
    # event". The count and the percentage are true AS OF this day; the filing
    # date (source_date) is when it was said, often weeks later.
    "event_date",
    # The issuer's CUSIP as THIS statement's cover states it (13D/G). The
    # evidence behind the issuer node's `cusip`: one filer's cover can name
    # another company's security (findings item 178), so the node takes what
    # its statements state together (`ownership_filings.settle_cover_cusip`) and the
    # securities bridge counts them when two registrants claim one security.
    "cover_cusip",
    # The other reporting persons of a joint 13G, as one JSON text
    # (`app.co_filers`, findings item 241): a fund family or a parent with its
    # subsidiaries files ONE statement, the graph draws one holding from the
    # filer of record, and these are the names that stood beside it. Belongs
    # to the source holding the answer (owns_merge.ANSWER_FIELDS); the SEC
    # writer sets or clears it with every write of the edge.
    "co_filers",
    # The percentage of its SHARE CLASS a 13D filing group's statement reports —
    # or the statement of one party to a voting agreement, which repeats the
    # bloc's — with the bloc's own count (`voting_shares`). On the group's
    # holding `shares` says how many of these are its parties' own (findings
    # item 394), which is fewer where they vote others' too
    # (`stake_figures.owned_together`). No stake, which is one holder's;
    # and no share of the votes: TPG's founders report
    # 54 % of the Class A stock and cast 93.7 % of the votes. It stood in
    # `voting_power_pct` until findings item 378, and every reader took it for
    # that. With one class of shares the two are the same number, which is the
    # reading's to say (`app.stake_views`).
    "bloc_percent",
    "voting_shares",
    "stale",
    # WHY the edge is dimmed and SINCE WHEN — the evidence behind `stale`, so
    # the timeline can show the day a holding stopped being confirmed and the
    # reader can see why it went grey. `stale_reason` is one of STALE_REASONS;
    # `stale_since` the day the evidence is dated (the 13F quarter that no
    # longer lists the position, the newer Exhibit 21 that no longer names the
    # subsidiary, the last day a community source confirmed it, the LEI
    # record's last update once it lapsed); `stale_source_url` the newer
    # filing that did not confirm it, when there is one. All three are cleared
    # with the mark (STALE_CLEAR).
    "stale_since",
    "stale_reason",
    "stale_source_url",
    "shortcut",
    "also_ultimate",
    "ultimate_since",
    "ultimate_until",
    "value_usd",
    # How far the register checked the RECORD behind the edge, as the register
    # states it — GLEIF's `ValidationSources` (FULLY_CORROBORATED /
    # PARTIALLY_CORROBORATED / ENTITY_SUPPLIED_ONLY / PENDING) and
    # `ValidationDocuments` (ACCOUNTS_FILING, REGULATORY_FILING, …) of a
    # relationship record. Provenance, not credibility: 42 % of GLEIF's active
    # consolidation records are entity-supplied only, so scaling the score by
    # it would drop them out of the official tier. Belongs to the source holding
    # the answer (owns_merge.ANSWER_FIELDS).
    "validation_sources",
    "validation_documents",
    # Which KIND of record asserted this — "13G/A", "13F", "RR", "PSC". The
    # source names the register; this names the rulebook the fact lives under,
    # which is what a reader needs to judge it (a 13G is a >5% event filing,
    # a 13F a quarterly snapshot). Unset where there is no filing (Wikidata).
    "filing_type",
    # How `since` is known, when it is not the start of the holding itself:
    # "first_listed" = the oldest annual subsidiary list (Exhibit 21/8.1) in an
    # unbroken run naming it — a LOWER bound ("owned since at least");
    # "newly_listed" = the same, and the list for the year before does not name
    # it, nor any older one ("first listed 2025"). Unset when `since` is the
    # stated start. `since_source_url` is that filing.
    "since_basis",
    "since_source_url",
    # GLEIF's own archive refutes a start before this date: the child was still
    # the top of a tree then (gleif_rr_history). The stated start stays in the
    # source's claim; the edge and every merge ignore anything earlier.
    "since_not_before",
    # How the edge's PLACE in the tree is known when a source showed it by
    # layout rather than stating it: "ex21_indent" (the filer indented the
    # subsidiary under another), "ex21_heading" (it sits under a "Subsidiaries
    # of X" heading), "ex21_column" (a "Direct controlling entity" column names
    # its holder). Unset for GLEIF's stated direct/ultimate markers — which
    # is how the GLEIF delta tells its own markers from an inferred one.
    "structure_basis",
    # How reliably the answer was READ from its document — not how credible the
    # source is (that is `credibility_score`: who speaks) but how much of the
    # value is ours. One of `READ_GRADES`, from best to worst: "field" (a named
    # field in XML/JSON — GLEIF, PSC, 13F, a structured 13D/G), "table" (a cell
    # under a header the filer wrote — most Exhibit 21s), "form" (a numbered
    # item of a regulator's form read off its text rendering — a pre-2024 13D/G
    # cover page), "layout" (inferred from how the page is laid out: an
    # indented parent, a heading, a header carried onto the next page, a
    # headerless table), "prose" (items written as text lines — a subsidiary
    # list of "Name (Jurisdiction)" paragraphs), "narrative" (a fact picked out
    # of running text — an 8-K's departure sentence). An edge is as good as its
    # weakest value (`weakest_reading`). Unset where nobody read anything: a
    # manual entry, an edge from before the grade existed.
    "read_from",
    # The language model that read the answer, where it did
    # (app/scraper/second_reader.py): it pointed at the cells of the issuer's
    # ownership table, code took the figures out of them. Beside `read_from`,
    # which stays "table": the figures are the filing's, only who found them is
    # another. Set where the model's reading differed from our own reader's or
    # ours had no such row; unset everywhere else. Goes and comes with the
    # answer, as `read_from` does.
    "read_by_model",
    # The issuer's own ownership table says this holder's shares are counted
    # in ANOTHER holder's row (a person and the vehicle they control, a
    # subsidiary and its parent, co-trustees) — read from the table's
    # footnotes by a language model and checked against the filing
    # (app/scraper/proxy_footnotes.py). `counted_in` is that other owner's id;
    # `_extent` "full" (all of these shares are in the other row) or
    # "same_block" (both rows report one block); `_basis` "stated" (a footnote
    # says it outright) or "inferred"; `_quote` the footnote's words; `_via`
    # the table rows in between when the link runs through a row the graph
    # holds no owner for; `_model` the model that read it; `_source_url` the
    # filing. Set and cleared together (COUNTED_IN) by the table pass
    # (`table_pass.mark_counted_in`); the stake itself stays as filed, the sum
    # leaves it out (`ownership_summary._looked_through`).
    # The same mark says that ANOTHER HOLDER'S OWN STATEMENT counts these
    # shares (a Form 3 row "By Spouse", a 13D's shared block — findings item
    # 170, app/scraper/statement_overlaps.py): `_read_from` tells the two
    # apart, "table" or "statement", and each pass sets and clears only its
    # own; where both speak, the table's stays.
    "counted_in",
    "counted_in_extent",
    "counted_in_basis",
    "counted_in_quote",
    "counted_in_via",
    "counted_in_model",
    "counted_in_source_url",
    "counted_in_read_from",
    # The holding as a share of the WHOLE company, where the issuer has more
    # than one class of ordinary shares (findings item 176,
    # app/scraper/company_share.py): `shares` over every ordinary share the
    # issuer states on its cover — `company_shares`, counted on
    # `company_as_of`. Beside `stake_percent`, which stays the filed
    # percentage of ONE class ("81.2 % of Class A, assuming my own
    # conversion"): those do not add up, these do. Derived, never a source's
    # statement — set and cleared together (COMPANY_SHARE) by the finishing
    # step `mark-company-shares` and at the end of a scrape, cleared by the SEC
    # writer with another statement or count (`sec_writer._kept_marks`). Unset
    # for a one-class issuer, a holding without a count, a statement older than
    # a split.
    "company_percent",
    "company_shares",
    "company_as_of",
    # … and True where that share is known to leave shares out ("at least"): the
    # statement is about one class, another one trades as well, and nobody says how
    # many of it the holder has (`company_share._leaves_out`, findings item 474)
    "company_partial",
    # What the holder has of the issuer's OTHER classes, as its own quarterly list
    # names them beside the class the statement is about (`app/other_classes.py`):
    # one JSON text, counted in `company_percent`. Unset where nobody could be asked.
    # Set by the finishing step `mark-own-lists`, kept by the SEC writer as long as
    # the holder's statement is about the same class.
    "other_classes",
    # An ESTIMATE of what a holder of both companies of a share merger holds of
    # the merged one, where its 13D/G statement is from before the closing
    # (findings item 309, app/scraper/merger_share.py): the recalculated
    # `stake_percent` plus its part of the shares the acquirer issued —
    # `merger_target_percent` of the target (`merger_target_name`), as its
    # last statement about it said (`merger_source_url`), across the merger
    # closed on `merger_day`. Derived, never a source's statement — set and
    # cleared together (MERGER_ESTIMATE) by the finishing step
    # `mark-merger-estimates` and at the end of a scrape, cleared by the SEC
    # writer with the holder's next statement: that is the answer. Shown and
    # added in the ownership reading (`stake_views`), marked as an estimate.
    "merger_percent",
    "merger_target_percent",
    "merger_target_name",
    "merger_day",
    "merger_source_url",
    # What the holder's OWN quarterly list (its Form 13F) says of a holding whose
    # statement speaks for today no more: its last report, one nobody restated
    # in its window, a row of an ownership table of years ago; and of one whose
    # statement is in force and from before the list
    # (app/scraper/own_lists.py; the user, 2026-12-31 and 2027-01-02). The statement stays what
    # it is in every field of its own. Beside it `own_list_shares` are the
    # issuer's shares, of all classes, on the list of the quarter that ended on
    # `own_list_day`, `own_list_percent` is that count over all the issuer's
    # shares (none where it rounds to 0.0), `own_list_class` the titles the list
    # gives them and `own_list_url` the list. Neither count nor percentage where
    # the statement is as new as the list: it stands with its own, and the list
    # says no more than that the shares are still there. `own_list_partial` is
    # True where the list is known to carry only a part of what the holder
    # reports ("at least"), `own_list_why` the mark of `STALE_REASONS` the
    # holding would have without the list, none where it is in force. Set and cleared together (OWN_LIST) by
    # the finishing step `mark-own-lists`, kept by the SEC writer as long as the
    # edge carries the same statement (`sec_writer._kept_marks`); a holding that
    # has them is not dimmed.
    "own_list_day",
    "own_list_url",
    "own_list_shares",
    "own_list_percent",
    "own_list_class",
    "own_list_partial",
    "own_list_why",
    # Of a 13D/G's count, the shares the holder HOLDS — issued shares, without
    # the warrants, options and notes its beneficial ownership counts as well
    # (findings item 253, option B): `held_shares`, and `held_percent` — them
    # over the class's total (the newest the issuer side knows, else the
    # statement's own). From a model's reading of the statement's explanation
    # that the check let stand (`statement_explanations`), never estimated.
    # `stake_percent` stays what the holder filed; a company's holders are
    # added up with these (`stake_views`), because shares still to be issued
    # are in nobody's total — Wolfspeed's holders made 108 % with them. Set
    # by the SEC writer with the statement and cleared by its next one.
    # Where no reading tells the two apart, the holder's own quarterly list does
    # (findings item 252): `held_shares` is then the count on the list of
    # `held_day`, whose address is `held_url`. So it is where the list is a later
    # word than the statement's own, which `filed_held_shares` keeps meanwhile (item
    # 491). The finishing step `mark-own-lists` sets and clears these five.
    "held_shares",
    "held_percent",
    "held_day",
    "held_url",
    "filed_held_shares",
    # The count behind the percentage may hold shares still to be issued: the
    # statement's explanation speaks of warrants, options or notes to convert, and
    # no checked reading says that it counts none (`sec_13dg.makeup_fields`,
    # findings item 252). True or unset; the statement's word, written and replaced
    # with it. Whom `mark-own-lists` asks about, and a reason why a company's
    # holders can make more than 100 %.
    "counts_unissued",
    # What the percentage is a percentage OF, where it is not the company's
    # own shares (findings item 239, app/scraper/security_kind.py):
    # `fund_series` (one fund of an umbrella trust), `preferred`, `debt`.
    # Read off `share_class` — and the issuer's name, for a fund — by the SEC
    # writer with every write; unset for ordinary shares and for a title that
    # does not say. Such a holding is shown with its label and is in no sum
    # of the company's owners.
    "security_kind",
    # The statement gives its percentage as a CEILING — "Less than 5%" on a
    # closing 13G/A (findings item 291). `stake_percent` keeps the number the
    # filing wrote; this says the holding is under it: shown "< 5 %", under the
    # 5 % line for every rule that asks, and in no sum. True or unset; set by
    # the SEC writer with every write, never beside a recalculated stake.
    "stake_is_upper_bound",
    # The statement's count and its percent cannot both be true: together they
    # give the class a hundred times the shares its issuer counted then, or a
    # hundredth, and another holder bears the issuer's count out
    # (`sec_13dg._count_contradicts_percent`, findings item 289) — a slip of
    # the filer's, and the filing does not say in which of the two. Both stay
    # as filed; the holding is shown with a hint and is in no sum. True or
    # unset; a verdict on one statement and count, kept by every later write
    # of the same two and replaced by the next statement's.
    "count_contradicts_percent",
)

#: The mark a table's footnotes put on a holder's edge — one unit.
COUNTED_IN: tuple = ("counted_in", "counted_in_extent", "counted_in_basis", "counted_in_quote",
                     "counted_in_via", "counted_in_model", "counted_in_source_url", "counted_in_read_from")

#: The issued shares among a 13D/G's count — one unit.
HELD: tuple = ("held_shares", "held_percent", "held_day", "held_url", "filed_held_shares")

#: The holding as a share of the whole company — one unit (company_share.PROPS).
COMPANY_SHARE: tuple = ("company_percent", "company_shares", "company_as_of", "company_partial")
#: … and what it counts of the classes the statement does not speak of (app.other_classes).
OTHER_CLASSES: tuple = ("other_classes",)

#: The estimate across a share merger — one unit (merger_share.PROPS).
MERGER_ESTIMATE: tuple = ("merger_percent", "merger_target_percent", "merger_target_name", "merger_day",
                          "merger_source_url")

#: What the holder's own quarterly list says of the holding — one unit (own_lists).
OWN_LIST: tuple = ("own_list_day", "own_list_url", "own_list_shares", "own_list_percent", "own_list_class",
                   "own_list_partial", "own_list_why")

ROLE_PROPS: tuple = (
    "role",
    "since",
    "until",
    # why the seat ended when it was not the source that said so — `death`
    # (app.roles.end_seats_at_death) — and the record that stated the end
    # when it is not the one that stated the seat (an 8-K after a Form 4)
    "until_reason",
    "until_source_url",
    "source_id",
    "credibility_score",
    "source_url",
    "source_date",
    "last_scraped_at",
    "read_from",
    # when EDGAR was last asked for the holder's own Form 4s at the company
    # (`runner_sec._mark_seat_asked`, findings item 154): a merge carries it, or
    # the seat pass would start its turns again at the merged node
    "form4_asked_at",
)

#: `read_from` values, best first. The order is the rank: a grade further
#: right is a weaker reading. `form` sits above `layout` because a form's
#: labels are the regulator's — numbered, fixed, not the filer's to vary — so
#: only the number is read, while a layout reading recovers a relationship the
#: filer expressed through spacing alone. The three text grades differ in how
#: much text the pattern has to understand: a line shaped like a list item,
#: against a whole sentence.
READ_FIELD, READ_TABLE, READ_FORM = "field", "table", "form"
READ_LAYOUT, READ_PROSE, READ_NARRATIVE = "layout", "prose", "narrative"
READ_GRADES: tuple = (READ_FIELD, READ_TABLE, READ_FORM, READ_LAYOUT, READ_PROSE, READ_NARRATIVE)

#: The forms an issuer's ownership table is read from, and so the `filing_type` of
#: a holding its row gives: the proxy, that of a contested election, and a 10-K/A
#: whose Part III stands in for it (Skydance, 2026).
TABLE_FORMS = ("DEF 14A", "DEFC14A", "10-K/A")

#: `until_reason` of a dead person's holding: their estate reports it now, under
#: the number that was theirs. The reader says so (`sec_13dg.fetch_ownership_filings`),
#: the writer ends it (`sec_writer.close_passed_to_estate`, findings item 341).
PASSED_TO_ESTATE = "passed_to_estate"
#: `stale_reason` of a holder's last report (STALE_REASONS, findings item 35)
FINAL_REPORT = "final_report"


def is_table_filing(filing_type: str | None) -> bool:
    """A holding read from the issuer's ownership table (findings item 86)."""
    return (filing_type or "").strip().upper() in TABLE_FORMS


def read_rank(grade: str | None) -> int:
    """Higher is better; an unset grade ranks below every real one — an edge
    that says how it was read beats one that cannot say, all else equal."""
    return len(READ_GRADES) - READ_GRADES.index(grade) if grade in READ_GRADES else 0


def weakest_reading(*grades: str | None) -> str | None:
    """The grade of a value built from several readings: the weakest of them.
    An Exhibit 21 row read from a table whose parent came from indentation is
    a `layout` edge — the stake is only as placed as the parent is. Unset
    grades are ignored; all unset gives None."""
    known = [g for g in grades if g in READ_GRADES]
    return max(known, key=READ_GRADES.index) if known else None

RELATED_TO_PROPS: tuple = (
    "relation",
    "source_id",
    "source_url",
    "source_date",
    "last_scraped_at",
)

#: A company's successor (a rename, a merger) and its dual-listed twin — carried
#: by an entity merge like the other kinds (findings item 92)
SUCCEEDED_BY_PROPS: tuple = (
    "since",
    "source_id",
    "credibility_score",
    "source_url",
    "source_date",
    "last_scraped_at",
)
DUAL_LISTED_PROPS: tuple = (
    "source_id",
    "source_url",
    "source_date",
    "last_scraped_at",
)

#: A party of a 13D filing group pointing at its VotingGroup (2026-10-26;
#: membership was RELATED_TO {relation: 'group_member'} before)
#: Dated since findings item 339 (`sec_writer._settle_group_membership`):
#: `since` / `source_date` the oldest and the newest filing day of a statement
#: naming the party, `until` the day of the statement that no longer does,
#: `since_basis` whether `since` is a lower bound or the day the party joined.
MEMBER_OF_PROPS: tuple = (
    "since",
    "since_basis",
    "until",
    "source_id",
    "source_date",
    "last_scraped_at",
)


def edge_return_clause(var: str, props: tuple) -> str:
    """``r.x AS x, r.y AS y, …`` — reads every schema property off an edge."""
    return ", ".join(f"{var}.{p} AS {p}" for p in props)


#: The reasons an OWNS edge is dimmed, and what each `stale_since` means.
STALE_REASONS: dict[str, str] = {
    "13f_not_confirmed": "the holder's 13F for the quarter ending `stale_since` no longer lists the position",
    "ex21_not_listed":   "the newer Exhibit 21 / 8.1 dated `stale_since` (`stale_source_url`) no longer names the subsidiary",
    "unconfirmed":       "no source has confirmed this community-tier edge since `stale_since`",
    "lei_lapsed":        "the GLEIF relationship record lapsed; last updated `stale_since`",
    "not_restated":      "the holder's last Schedule 13D/G, filed `stale_since`, is older than the form's restatement window (maintenance.RESTATEMENT_WINDOW_DAYS)",
    "table_outdated":    "the issuer's last ownership table to name the holder, filed `stale_since`, is older than proxy_statement.TABLE_MAX_AGE_DAYS",
    "final_report":      "the holder's last Schedule 13D/G says so in Item 5 — at 5 % or less as of `stale_since` (`stale_source_url`), it reports no more",
}

#: The property values that clear the mark — every writer that sets
#: ``stale = false`` sets these with it, so a healed edge carries no old reason.
STALE_CLEAR: dict = {"stale": False, "stale_since": None, "stale_reason": None, "stale_source_url": None}
STALE_CLEAR_CYPHER = "r.stale = false, r.stale_since = null, r.stale_reason = null, r.stale_source_url = null"
STALE_CLEAR_SQL = "stale = false, stale_since = null, stale_reason = null, stale_source_url = null"


def edge_create_clause(props: tuple) -> str:
    """``x: $x, y: $y, …`` — writes every schema property from bound params.

    Bound ``$params`` only, never interpolated values: that is the write shape
    proven reliable on prod ArcadeDB, and it also means a property whose value
    is None is written as null rather than omitted — so a recreated edge has
    the same key set however sparse the original was.
    """
    return ", ".join(f"{p}: ${p}" for p in props)


def edge_params(record, props: tuple) -> dict:
    """The bound-parameter dict for a record read via `edge_return_clause`."""
    return {p: record.get(p) for p in props}


def owns_props(**kwargs) -> dict:
    """The full property bag for one OWNS edge — every schema field, None where
    the caller did not say.

    Strict on purpose: an unknown keyword raises, so a new property must be
    added to ``OWNS_PROPS`` before any writer can pass it. That inverts the
    failure mode — instead of a writer silently carrying a field the schema
    (and therefore the merges) does not know, the write fails loudly at the
    first call.

    Writers keep their own update semantics (matching keys, COALESCE
    direction, credibility defaults differ per source, deliberately); what
    they share is this vocabulary.
    """
    unknown = set(kwargs) - set(OWNS_PROPS)
    if unknown:
        raise TypeError(
            f"owns_props: {sorted(unknown)} not in OWNS_PROPS — "
            f"add the property to the schema first, so the merge paths and "
            f"parity tests know it exists")
    return {p: kwargs.get(p) for p in OWNS_PROPS}
