"""What a share count, its percentage and the total of the class say of one another.

A Schedule 13D/G states a count and a percentage; the total of the class follows. The issuer states the total, and
the percentage of an insider's count follows, or a new one of a holder's. The same three lines of arithmetic are
needed where a statement is read, where a newer total divides it again and where a holding ends and has to state
what it came to on its last day (`stake_history.figure_at_end`), so they stand here, below all of them. So does what
a filing group's holding says its parties own (`owned_together`), which the page's reading and the share of the
whole company both start from."""
import logging

log = logging.getLogger(__name__)


def pct_of(part: float | None, whole: int | float | None) -> float | None:
    """`part` as a percentage of `whole`, or None when no percentage can be stated.

    A holding can be entirely real and still round to 0.0 at four decimals: six
    Apple directors hold 1,139 shares each, which is 0.0000076% of ~15bn shares.
    Storing that as `0.0` says "owns nothing" — the opposite of the truth, and
    indistinguishable from a filer who has actually exited. None says "we know
    the share count, not a meaningful percentage", and the count is on the edge
    to say the rest; `unknown_owners` in the ownership summary already accounts
    for owners whose share cannot be put in a number.

    Same reasoning as `_split_stake`'s sole-dispositive-of-nothing branch, which
    returns None for exactly this reason.
    """
    if part is None or not whole:
        return None
    pct = round(part / whole * 100, 4)
    if pct == 0 and part:
        return None                 # real, but below the precision floor
    if pct > 100:
        # More shares than the class has: the denominator is wrong (a scaled
        # cover read as written — Toast's 514 for 514 million gave 693.77 %),
        # never the holding. No percentage beats a confidently wrong one, and
        # the database refuses a stake above 100, failing the whole scrape.
        log.warning("SEC EDGAR: %s shares of %s outstanding is %s%% — no percentage stated",
                    part, whole, pct)
        return None
    return pct


def class_total(aggregate: int | None, percent: float | None) -> int | None:
    """Shares outstanding implied by "this many shares are that percent".

    `percent > 0` is not defensive dressing: a 13G/A amending to 0% — the
    filer announcing it has exited — is common, and would divide by zero.
    """
    if not aggregate or not percent or percent <= 0:
        return None
    return round(aggregate / (percent / 100))


def owned_together(holding: dict) -> tuple[float | None, float | None]:
    """(count, percentage of its class) of what the parties of a 13D filing
    group own together, from the group's holding: the bloc they report
    (`voting_shares`, `bloc_percent`), less the shares of others they only vote
    (`shares`, where that is fewer): AB InBev's nine vote 52.3 % of it and own
    39.02 (findings item 394). A holding written before the two were told apart
    has the bloc's count alone."""
    pct, bloc, own = (holding.get(k) for k in ("bloc_percent", "voting_shares", "shares"))
    if not pct or not bloc or not own or own >= bloc:
        return bloc, pct
    return own, round(pct * own / bloc, 4)


def held_percent(count, pct, held, total: int | None = None) -> float | None:
    """The shares a holder HOLDS as a percent of its class — of ``total``, or
    of the class total the statement's own percent is of: count ÷ percent less
    the unissued shares the percent counts on both sides (Rule 13d-3(d)(1)).
    Renesas on Wolfspeed files 18,745,855 = 39.9 %, of which 16,852,372 are
    held and 1,893,483 come from its notes: the class is 45,088,610 and the
    held shares 37.4 % of it — 31.5 % of the 53,581,878 the issuer counts
    since. None without a split, and for a part too small for a percent
    (`pct_of`): the count on the edge says the rest."""
    if held is None or not count or not pct or held > count:
        return None
    if total is None:
        total = count / pct * 100 - (count - held)
    return pct_of(held, total) if held and total > 0 else None
