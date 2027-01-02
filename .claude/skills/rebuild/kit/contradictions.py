"""Records of the dev database that contradict each other (read-only).

Every rule is something that cannot be: a holding that ends before it begins, an open seat of a
dead person, two companies with one LEI. The rules ran once by hand, on 2026-12-27; since
2026-12-28 they run with every snapshot (the user), because a search nobody starts finds nothing.
The diff runs them over the records of BOTH rebuilds, so a rule added later is not a hundred new
cases, and names those that came and went. Most of those that stay are what the sources say
themselves — Alphabet was founded in 2015, and its directors' years there are Google's —, so a NEW
case is the question, not their number.

No rule on purpose: a holding older than the day its company was incorporated on. A company that
moves to another state or changes its form is incorporated anew (73 holdings on 2026-12-28)."""
import collections
import html
import itertools
import json
import re

COMPANY_IDS = ("lei_id", "sec_cik", "companies_house_id", "register_id", "wikidata_id")
PERSON_IDS = ("sec_cik", "wikidata_id")
#: what a record is found by: the search reads `search_text`, which holds every word of these
SEARCHED = {"Entity": ("name", "description", "aliases", "other_names", "gleif_trading_names", "former_names",
                       "gleif_former_names", "registration_number"),
            "Person": ("full_name", "aliases"), "VotingGroup": ("name",)}
#: whose records are at an address: a link there belongs under no other source's name
RECORDS_AT = {"www.sec.gov": ("sec-edgar",), "www.wikidata.org": ("wikidata",), "search.gleif.org": ("gleif",),
              "find-and-update.company-information.service.gov.uk": ("uk-psc", "ch-officers")}
#: what a holder's own quarterly list says beside its statement: together or not at all
LIST_FIELDS = ("own_list_day", "own_list_url", "own_list_shares", "own_list_percent", "own_list_class", "own_list_partial", "own_list_why")
_COMPANY_WORD = re.compile(r"\b(LLC|LP|L\.P\.|Inc|Corp|Ltd|Fund|Trust|Partners|Capital|Holdings|Foundation"
                           r"|Company|GmbH|S\.A\.)\b", re.I)


class _Graph:
    def __init__(self, records: dict, today: str):
        self.records, self.today = records, today
        nodes = [r for t in ("Entity", "Person", "VotingGroup") for r in self.rows(t)]
        self.at = {r["@rid"]: r for r in nodes}
        self.by_id = {r["id"]: r for r in nodes}

    def rows(self, kind: str) -> list:
        return self.records.get(kind) or []

    def ends(self, edge: dict) -> tuple:
        """Both ends of an edge, and how the two are named together."""
        a, b = self.at.get(edge["@out"]) or {}, self.at.get(edge["@in"]) or {}
        return a, b, f"{_say(a)} -> {_say(b)}"


def _say(r: dict) -> str:
    """A record by its name and its id. A random id is made anew by every rebuild: the name alone."""
    name = r.get("name") or r.get("full_name") or "(no name)"
    return f"{name} ({r['id']})" if ":" in (r.get("id") or "") else name


def _before(a, b) -> bool:
    """Whether day `a` lies before day `b`, as far as BOTH are stated: 2015 is not before 2015-10-02."""
    if not a or not b:
        return False
    a, b = str(a)[:10], str(b)[:10]
    n = min(len(a), len(b))
    return a[:n] < b[:n]


def _year(day) -> int:
    return int(str(day)[:4])


def _cites_another(e: dict) -> bool:
    """Whether a holding or a seat links to the records of another source than the one it names (eBay's chief
    executive was Wikidata's, by the link of a Form 4: findings item 468)."""
    whose = RECORDS_AT.get((str(e.get("source_url") or "").split("/") + ["", ""])[2])
    return bool(whose) and e.get("source_id") not in whose


def _holdings(g: _Graph):
    standing = collections.Counter()
    for e in g.rows("OWNS"):
        a, b, who = g.ends(e)
        since, until, stake = e.get("since"), e.get("until"), e.get("stake_percent")
        what = f"{e.get('filing_type')} of {e.get('source_date')}, {since} to {until or 'now'}, {stake} %"
        if _before(until, since):
            yield "holding ends before it begins", who, what
        if _before(g.today, until):
            yield "holding ends in the future", who, what
        if _before(g.today, since):
            yield "holding begins in the future", who, what
        if not until:
            if a.get("dissolved_on"):
                yield "open holding of a dissolved company", who, f"dissolved {a['dissolved_on']}; {what}"
            if b.get("dissolved_on"):
                yield "open holding in a dissolved company", who, f"dissolved {b['dissolved_on']}; {what}"
            if a.get("death_date"):
                yield "open holding of a dead person", who, f"died {a['death_date']}; {what}"
            standing[e["@out"], e["@in"], e.get("source_id"), e.get("direct_or_indirect"), who] += 1
        if _before(since, a.get("birth_date")):
            yield "holding older than its owner", who, f"born {a['birth_date']}; {what}"
        if _before(since, b.get("founded")):
            yield "holding older than the company held", who, f"founded {b['founded']}; {what}"
        shares, total = e.get("shares"), e.get("shares_outstanding")
        if shares and total and stake is not None and not e.get("count_contradicts_percent"):
            if abs(100 * shares / total - stake) > 1:
                yield "shares by the total are not the percentage", who, f"{100 * shares / total:.2f} %; {what}"
        if stake is not None and (e.get("held_percent") or 0) > stake + 0.01:
            yield "more held than the percentage says", who, f"{e['held_percent']} % held; {what}"
        if _before(until, e.get("denominator_date")):
            # its figure is that of its last day, never by a total of afterwards (findings item 480)
            yield "ended holding by a later share total", who, f"total of {e['denominator_date']}; {what}"
        if e.get("stale") and until:
            yield "ended and marked as outdated", who, f"{e.get('stale_reason')}; {what}"
        if e.get("stale") and not e.get("stale_reason"):
            yield "outdated without a reason", who, what
        if e.get("own_list_day") and e.get("stale"):
            yield "outdated though its holder's own list names the shares", who, f"{e.get('stale_reason')}, list of {e['own_list_day']}; {what}"
        if any(e.get(f) is not None for f in LIST_FIELDS) and not (e.get("own_list_day") and e.get("own_list_url")):
            yield "figure of a holder's list without the list", who, f"{[f for f in LIST_FIELDS if e.get(f) is not None]}; {what}"
        if e.get("own_list_day") and not e.get("own_list_why") and e.get("own_list_shares") is None:
            # beside a statement in force the list is there for its figure (findings item 493)
            yield "a holder's list that says nothing beside a statement in force", who, f"list of {e['own_list_day']}; {what}"
        if e.get("held_day") and not (e.get("held_url") and e.get("held_shares") is not None and e.get("counts_unissued")):
            yield "issued shares by a list without the list or the count they are of", who, f"list of {e['held_day']}; {what}"
        if e.get("held_day") and e.get("stale"):
            yield "issued shares by a list beside a statement that has run out", who, f"list of {e['held_day']}; {what}"
        if e.get("company_partial") and e.get("company_percent") is None:
            yield "at least a share that is not stated", who, what
        if any(r.get("shares") is not None and not (r.get("class") and r.get("day") and r.get("url")) for r in json.loads(e.get("other_classes") or "[]")):
            yield "shares of another class without the list or the statement that names them", who, f"{e['other_classes']}; {what}"
        if not e.get("source_id"):
            yield "holding without a source", who, what
        if _cites_another(e):
            yield "one source's name over another's link", who, f"{e.get('source_id')}, {e['source_url']}; {what}"
    for (*_, source, _how, who), n in standing.items():
        if n > 1:
            yield "one holding open twice", who, f"{n} times from {source}"


def _parties(group: dict) -> set:
    """The parties of a filing group, each by its number and by its name."""
    return {part for key in group.get("member_keys") or [] for part in key.split("|", 1) if part}


def _groups(g: _Graph):
    """Two open groups over one company that share a party and go back to one original schedule, the oldest of
    the days their statements continue: a Schedule 13D that changed its filer (Mid Penn Bancorp, item 383)."""
    groups, over = {r["@rid"] for r in g.rows("VotingGroup")}, collections.defaultdict(set)
    for e in g.rows("OWNS"):
        if e["@out"] in groups and not e.get("until"):
            over[e["@in"]].add(e["@out"])
    for company, held in over.items():
        for a, b in itertools.combinations(sorted((g.at[rid] for rid in held), key=lambda r: str(r.get("name"))), 2):
            first = min(a.get("continued_days") or [""])
            if first and first == min(b.get("continued_days") or [""]) and _parties(a) & _parties(b):
                yield "one Schedule 13D under two groups", f"{_say(a)} and {_say(b)} -> {_say(g.at[company])}", f"filed on {first}"


def _in_any_order(name) -> str:
    """A name by its words: EDGAR writes a person "DOE JANE", the cover "Jane Doe"."""
    return " ".join(sorted(re.findall(r"\w+", str(name or "").casefold())))


def _joint_reports(g: _Graph):
    """A joint Schedule 13D/G speaks for every party it names (findings item 385): the one holding of a 13G states its
    largest line, and what a party had reported by itself before is over."""
    reports = collections.defaultdict(list)
    for e in g.rows("OWNS"):
        if str(e.get("filing_type") or "")[:3] in ("13D", "13G"):
            reports[e["@in"]].append(e)
    for held in reports.values():
        for e in held:
            a, _, who = g.ends(e)
            signed = [r for r in json.loads(e.get("co_filers") or "[]") if r.get("name")]
            stated = e.get("filed_stake_percent") or e.get("stake_percent") or 0
            more = [f"{r['name']} {r['percent']} %" for r in signed if (r.get("percent") or 0) > stated + 0.05]
            if more:
                yield "co-filer that states more than the joint holding", who, f"{more[0]}, not {stated} of {e.get('source_date')}"
            parties = {_in_any_order(r["name"]) for r in signed}
            if a.get("kind") == "joint_filing":
                parties |= {p if p.isdigit() else _in_any_order(p) for p in _parties(a)}
            for old in held:
                b, _, whose = g.ends(old)
                called = {b.get("sec_cik"), *map(_in_any_order, (b.get("name"), b.get("full_name"), *(b.get("aliases") or [])))}
                if not old.get("until") and _before(old.get("source_date"), e.get("source_date")) and parties & (called - {""}):
                    yield "open holding of a party to a newer joint report", whose, f"{old['source_date']}, {_say(a)} {e['source_date']}"


def _seats(g: _Graph):
    standing, ended = collections.Counter(), collections.Counter()
    for e in g.rows("HAS_ROLE"):
        p, c, who = g.ends(e)
        role, since, until = e.get("role") or "", e.get("since"), e.get("until")
        what = f"{role}, {since} to {until or 'now'}"
        if _before(until, since):
            yield "seat ends before it begins", who, what
        if _before(g.today, since):
            yield "seat begins in the future", who, what
        # an end in the future is none: a departure can be announced (findings item 415)
        if not until:
            if "found" not in role.lower():                 # who founded a company stays its founder
                if p.get("death_date"):
                    yield "open seat of a dead person", who, f"died {p['death_date']}; {what}"
                if c.get("dissolved_on"):
                    yield "open seat at a dissolved company", who, f"dissolved {c['dissolved_on']}; {what}"
            if p.get("birth_date") and not p.get("death_date") and _year(g.today) - _year(p["birth_date"]) > 95:
                yield "open seat at over 95", who, f"born {p['birth_date']}; {what}"
            standing[e["@out"], e["@in"], role.lower(), who] += 1
        else:
            # a company read again wrote the seat once more, or the end without its filing (findings item 472)
            ended[e["@out"], e["@in"], role.lower(), until, who] += 1
            if e.get("source_id") == "sec-edgar" and not e.get("until_source_url"):
                yield "seat ended without the record of its end", who, what
        if _cites_another(e):
            yield "one source's name over another's link", who, f"{e.get('source_id')}, {e['source_url']}; {what}"
        if p.get("birth_date") and since and _year(since) - _year(p["birth_date"]) < 18:
            yield "seat held under 18", who, f"born {p['birth_date']}; {what}"
        if _before(since, c.get("founded")):
            yield "seat older than the company", who, f"founded {c['founded']}; {what}"
    for (*_, role, who), n in standing.items():
        if n > 1:
            yield "one seat open twice", who, f"{role}, {n} times"
    for (*_, role, until, who), n in ended.items():
        if n > 1:
            yield "one seat ended twice", who, f"{role}, until {until}, {n} times"


def _ids(g: _Graph):
    for kind, word, keys in (("Entity", "companies", COMPANY_IDS), ("Person", "persons", PERSON_IDS)):
        for key in keys:
            bearers = collections.defaultdict(list)
            for r in g.rows(kind):
                if r.get(key):
                    bearers[r[key]].append(_say(r))
            for value, names in bearers.items():
                if len(names) > 1:
                    yield f"two {word} with one {key}", str(value), " | ".join(sorted(names))


def _names(g: _Graph):
    for kind, word, field in (("Entity", "company", "name"), ("Person", "person", "full_name")):
        for r in g.rows(kind):
            name, who = r.get(field) or "", _say(r)
            if not name:
                yield f"{word} without a name", r["id"], ""
            if name != name.strip() or "  " in name:
                yield f"{word} name with stray spaces", who, repr(name)
            if html.unescape(name) != name:
                yield f"{word} name with HTML codes", who, name
            if re.search("[\x00-\x1f\ufffd]", name):
                yield f"{word} name with control characters", who, repr(name)
            if re.search("Ã.|â€", name):
                yield f"{word} name wrongly decoded", who, name
            if name and name in (r.get("aliases") or []):
                yield f"{word} with its own name among the others", who, ""


def _words(text) -> set:
    return set(re.findall(r"\w+", str(text or "").lower()))


def _searched(g: _Graph):
    """Names nobody finds the record by (findings items 411 and 428): 382 companies and 18 people on
    2026-12-28, each written last by somebody who knew only a part of what it is called."""
    for kind, word in (("Entity", "company"), ("Person", "person"), ("VotingGroup", "group")):
        for r in g.rows(kind):
            held, lost = _words(r.get("search_text")), []
            for field in SEARCHED[kind]:
                for value in r[field] if isinstance(r.get(field), list) else [r.get(field)]:
                    if field.endswith("former_names"):
                        value = str(value or "").rpartition("|")[0] or value      # "NAME|day it ended"
                    if _words(value) - held:
                        lost.append(f"{field}: {value}")
            if lost:
                yield f"{word} not found by a name of its own", _say(r), "; ".join(lost)


def _lei_is_sound(lei: str) -> bool:
    """The two check digits of an LEI (ISO 7064, mod 97-10)."""
    return (bool(re.fullmatch(r"[A-Z0-9]{18}\d\d", lei))
            and int("".join(str(int(c, 36)) for c in lei)) % 97 == 1)


def _companies(g: _Graph):
    for r in g.rows("Entity"):
        who, ends, country, place = _say(r), r.get("dissolved_on"), r.get("country"), r.get("jurisdiction_code")
        if r.get("lei_id") and not _lei_is_sound(r["lei_id"]):
            yield "LEI with wrong check digits", who, r["lei_id"]
        for field in ("founded", "incorporated_on"):
            if _before(ends, r.get(field)):
                yield "company ends before it begins", who, f"{field} {r[field]}, dissolved {ends}"
            if _before(g.today, r.get(field)):
                yield "company begins in the future", who, f"{field} {r[field]}"
        if _before(g.today, ends):
            yield "company dissolved in the future", who, ends
        if country and not re.fullmatch("[A-Z]{2}", country):
            yield "country that is no two-letter code", who, country
        if place and country and place.split("-")[0] != country:
            yield "country and place of registration differ", who, f"{country}, {place}"
        for lat, lng in (("hq_lat", "hq_lng"), ("reg_lat", "reg_lng")):
            x, y = r.get(lat), r.get(lng)
            if (x is None) != (y is None):
                yield "half a coordinate", who, f"{lat} {x}, {lng} {y}"
            elif x is not None and (abs(x) > 90 or abs(y) > 180 or (abs(x) < .01 and abs(y) < .01)):
                yield "coordinate that is nowhere", who, f"{x}, {y}"


def _persons(g: _Graph):
    for r in g.rows("Person"):
        name, who = r.get("full_name") or "", _say(r)
        if _before(r.get("death_date"), r.get("birth_date")):
            yield "person died before being born", who, f"born {r['birth_date']}, died {r['death_date']}"
        if re.search(r"\d", name):
            yield "person name with digits", who, ""
        if _COMPANY_WORD.search(name):
            yield "person with a company's name", who, ""


def _references(g: _Graph):
    claimed = collections.defaultdict(set)
    for c in g.rows("Claim"):
        ends = c.get("from_id"), c.get("to_id")
        claimed[c.get("kind")].add(ends)
        if not all(i in g.by_id for i in ends):
            yield "claim about a record that is gone", " -> ".join(map(str, ends)), f"{c.get('kind')}, {c.get('source_id')}"
    for edge, kind, word in (("OWNS", "owns", "holding"), ("HAS_ROLE", "role", "seat")):
        for e in g.rows(edge):
            a, b, who = g.ends(e)
            if (a.get("id"), b.get("id")) not in claimed[kind]:
                yield f"{word} without a claim", who, str(e.get("source_id"))
    for h in g.rows("StakeHistory"):
        if h.get("from_id") not in g.by_id or h.get("to_id") not in g.by_id:
            yield "history of a record that is gone", f"{h.get('from_id')} -> {h.get('to_id')}", str(h.get("as_of"))
    for i in g.rows("IndustryCode"):
        if i.get("entity_id") not in g.by_id:
            yield "industry code of a company that is gone", str(i.get("entity_id")), str(i.get("code"))
    onward = {m["old_id"]: m["new_id"] for m in g.rows("MergedId")}
    for old, new in onward.items():
        if new not in g.by_id and new not in onward:
            yield "forwarding to a record that is gone", old, new
        if old in g.by_id:
            yield "forwarded id still in use", old, new


def _loose(g: _Graph):
    tied = {end for t in ("OWNS", "HAS_ROLE", "MEMBER_OF", "SUCCEEDED_BY", "RELATED_TO", "DUAL_LISTED_WITH")
            for e in g.rows(t) for end in (e["@out"], e["@in"])}
    for kind, word in (("Entity", "company"), ("Person", "person"), ("VotingGroup", "group")):
        for r in g.rows(kind):
            if r["@rid"] not in tied:
                yield f"{word} tied to nothing", _say(r), str(r.get("source_id"))


def find(records: dict, today: str) -> dict:
    """{rule: [[who, what], ...]} for the records of `records.read`, read on the day `today`; a rule
    without a case is left out."""
    g, found = _Graph(records, today), collections.defaultdict(list)
    for part in (_holdings, _groups, _joint_reports, _seats, _ids, _names, _searched, _companies, _persons, _references, _loose):
        for rule, who, what in part(g):
            found[rule].append([who, what])
    return {rule: sorted(rows) for rule, rows in sorted(found.items())}
