"""The deals a company reported as completed — `Entity.sec_deals`
(findings items 257 and 309, 2026-12-19).

A holder's percentage is recalculated when the company counts more shares
than the holder's statement divided by (`sec_13dg._restate_against_newest_denominator`),
and the company's timeline tells the new total once (`stake_history.share_totals`).
Where the count rose by a tenth or more, the reader asks what happened: on
dev 61 issuers stood a quarter or more above — about a dozen had merged with another listed
company and paid in their own shares (Skyworks + Qorvo, 150 M → 235 M shares;
MasterBrand + American Woodmark, 128 M → 203 M), the others had sold shares.
For a holder of the acquirer alone the recalculated number is the better
estimate (38 of 48 back-tested holders); for a holder of both companies it is
too low, because it also received shares (BlackRock, MasterBrand: 9.5 %
recalculated, about 15 % in fact). The timeline can only tell the reader so
if it knows that a merger was completed in between.

Stored on the node as a list of strings, one per deal, as the other dated
lists are (`gleif_events`, `former_names`):

    "2026-10-05|share_merger|0001604778|Qorvo, Inc.|https://www.sec.gov/…-index.htm"
     reported  |kind        |other CIK |other name |the 8-K that reports it

* `share_merger` — the company filed merger communications (Form 425) that
  name another registrant, and its 8-K Item 2.01 ("completion of acquisition
  or disposition of assets") names the same company. A Form 425 exists only
  where securities are offered in the deal: shares were issued for it.
* `completion` — an 8-K Item 2.01 and nothing that names the other side. It
  may be an acquisition or a sale, for cash or for shares: the entry says
  that a completion was reported, with the filing, and no more.

The day is the day the 8-K was filed (within four business days of the
closing), which is what the index states; the closing day itself stands in
the filing's text, which nothing reads. `sec_deals.mark_all` alone writes the
list (the finishing step `mark-share-deals`) and overwrites it, so it is what
EDGAR states today. No statement here says that a deal CAUSED a share count
to rise: the timeline puts the two dated facts side by side.
"""
import re
from decimal import Decimal

SEP = "|"
SHARE_MERGER = "share_merger"
COMPLETION = "completion"
KINDS = (SHARE_MERGER, COMPLETION)
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: A share count this much above what the holders' statements divided by is
#: told on the timeline with its size, and the deals completed in between
#: with it. A tenth (the user, 2026-12-20; a quarter before): between a tenth
#: and a quarter stand 52 more issuers on dev, and 13 holdings fall under 5 %
#: there (23 above a quarter) — with nothing said about them.
#: The recalculated number is no surer there either: of 21 back-tested holders
#: the next filed percentage was nearer it for 11 and nearer the filed one for
#: 10 (above a quarter: 38 and 10), because a holder's own trading outweighs
#: a rise that small. Below a tenth lies ordinary issuance.
NOTABLE_RISE_PCT = 10.0


def entry(day: str | None, kind: str, other_cik: str | None, other_name: str | None, url: str | None) -> str | None:
    """One deal as its stored string; None without a day or for a kind
    outside the vocabulary. A separator inside a name becomes a blank."""
    if not _DAY.match(str(day or "")) or kind not in KINDS:
        return None
    name = re.sub(r"\s+", " ", str(other_name or "").replace(SEP, " ")).strip()
    return SEP.join((day, kind, str(other_cik or ""), name, str(url or "").replace(SEP, "")))


def parse(value: str) -> dict | None:
    """``"day|kind|cik|name|url"`` → ``{day, kind, other_cik, other_name,
    source_url}``, or None for a malformed entry."""
    parts = (value or "").split(SEP)
    if len(parts) != 5 or not _DAY.match(parts[0]) or parts[1] not in KINDS:
        return None
    return {"day": parts[0], "kind": parts[1], "other_cik": parts[2] or None,
            "other_name": parts[3] or None, "source_url": parts[4] or None}


def between(entries: list[str] | None, after: str | None, until: str | None) -> list[dict]:
    """The deals reported after ``after`` and on or before ``until``, oldest
    first — those a share total of ``until`` can hold and the statements of
    ``after`` cannot."""
    if not after or not until:
        return []
    deals = [p for p in (parse(e) for e in entries or []) if p and after < p["day"] <= until]
    return sorted(deals, key=lambda d: (d["day"], d["kind"], d["other_name"] or ""))


def rounding_half(percent: float) -> float:
    """Half a unit of a filed percent's last digit — how far the number that
    was rounded may lie from it: 0.005 for "5.34", 0.05 for "0.1". A percent
    without decimals, or one that reads so ("4.0" — the stored number does not
    keep the difference), leaves half a point either way."""
    percent = float(percent)
    return 0.5 if percent.is_integer() else 0.5 * 10 ** Decimal(repr(percent)).as_tuple().exponent


def rise_percent(pairs: list[tuple[float | None, float | None]]) -> float | None:
    """By how much a share total lies above what its holders' statements
    divided by, in percent: from each holder's (filed, recalculated) pair —
    the same count over two totals, so filed ÷ recalculated is new ÷ old —
    the largest. The holders' statements are of different days, and the one
    that matters is the one from before the jump: of MasterBrand's seven
    recalculated holders two had filed before its merger (+ 59 %, + 60 %) and
    five after it (0 %) — a median says nothing happened, and did for 50 of
    the 61 issuers on dev. None below `NOTABLE_RISE_PCT`, and where no pair
    says anything.

    A pair says a rise only if the filed percent's rounding cannot explain it
    (`rounding_half`): ThredUp's holder filed "0.1 %" — anything from 0.05 to
    0.15 — and is recalculated to 0.0718 %, which read as a rise of 39 % where
    the share count had moved by 3 %. So each pair is judged at the low end of
    what was filed; the rise told is still filed ÷ recalculated, the best
    estimate. On dev 25 of 113 risen issuers were risen inside the rounding
    alone (findings item 317)."""
    rises = [(filed / now - 1) * 100 for filed, now in pairs
             if filed and now and filed > 0 and now > 0
             and ((filed - rounding_half(filed)) / now - 1) * 100 >= NOTABLE_RISE_PCT]
    return round(max(rises), 1) if rises else None
