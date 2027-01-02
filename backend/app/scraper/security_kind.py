"""
What a holding's percentage is a percentage OF, where it is not the company's
ordinary shares (findings item 239).

A Schedule 13D/G is filed on a CLASS of securities, and the class is not
always the registrant's shares:

* one fund of an umbrella trust — Bank of New York Mellon's 47.4 % of the
  "Genter Capital Taxable Quality Intermediate ETF" is filed under the trust
  that issues it, Spinnaker ETF Series, and read as 47.4 % of the trust;
* preferred shares — Wells Fargo's 76.84 % of Nuveen Municipal High Income's
  "MuniFund Preferred Shares" is three quarters of one preferred issue, not
  of the fund;
* debt — CIBC Private Wealth's 5.28 % of Barclays' "Global Medium Term Notes
  Series A" is a share of one note series.

Each is true as filed and none is a stake in the company. `kind` reads the
class title the statement gives (`share_class`) and, for a fund, the issuer's
name; the writer stores the answer on the holding (`security_kind`):

    fund_series   one fund of a trust that issues several
    preferred     preferred shares only
    debt          notes, bonds, debentures

Unset means the company's own shares — ordinary shares, depositary shares, a
SPAC's units — and everything the title does not let tell: a wrong mark takes
a real holder out of the total, a missing one leaves the total as it was.
Such a holding is shown with what it is a percentage of and is in no sum of
the company's owners (`ownership_summary._ownership_summary`).
"""
from __future__ import annotations

import re

FUND_SERIES, PREFERRED, DEBT = "fund_series", "preferred", "debt"
KINDS = (FUND_SERIES, PREFERRED, DEBT)

_FUND = re.compile(r"\b(?:etfs?|funds?|portfolios?)\b")
_DEBT = re.compile(r"\b(?:notes?|debentures?|bonds?|etns?)\b")
_LISTED_NOTE = re.compile(r"\b(?:etns?|exchange[ -]traded notes?)\b", re.IGNORECASE)
_OWN_SHARES = re.compile(r"\b(?:common|ordinary)\b")
#: words of a title that name the KIND of fund, not a fund: "Exchange Traded Fund"
_GENERIC = frozenset("exchange traded closed open end ended fund funds etf etfs shares share of the units unit "
                     "beneficial interest".split())
#: what a name ends with behind the fund's own name
_NAME_TAIL = frozenset("inc incorporated corp corporation co llc lp ltd plc trust the "
                       "i ii iii iv v vi vii viii ix x".split())


def _words(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower().replace("-", " ").replace("'", ""))


def _one_fund(issuer_name: str | None, tail: frozenset = _NAME_TAIL) -> bool:
    """Is the issuer itself ONE fund ("PowerShares DB Silver Fund", "New America
    High Income Fund Inc")? Its name ends with the word, a legal form or a
    number aside. "SPDR Index Shares Funds" and "iShares Trust" issue many."""
    words = _words(issuer_name)
    while words and words[-1] in tail:
        words.pop()
    return bool(words) and words[-1] in ("fund", "etf")


def names_a_note(line: str) -> bool:
    """Does a cover name listed notes where it should name the company that
    issues them ("iPath S&P 500 Dynamic VIX ETN", about Barclays)?"""
    return bool(_LISTED_NOTE.search(line))


def of_the_line(line: str | None, issuer_names: list[str]) -> str | None:
    """`fund_series` or `debt` where a cover names, on the line for the issuer,
    one thing the issuer issues and not the issuer: "ISHARES IBONDS DEC 2034
    TERM CORPORATE ETF (Name of Issuer) Common Stock (Title of Class of
    Securities)", filed about iShares Trust (findings item 488). None for the
    issuer's own name, which for a closed-end fund is a fund's, in any spelling
    of it. "VanEck ETF Trust" is no fund: it issues many."""
    if not line or names_a_note(line):
        return DEBT if line else None
    no_trust = _NAME_TAIL - {"trust"}
    kinds = [None if _one_fund(name, no_trust) else kind(line, name) for name in issuer_names]
    return kinds[0] if kinds and all(k == FUND_SERIES for k in kinds) else None


def _same_name(title: str, issuer_name: str | None) -> bool:
    drop = _NAME_TAIL | {"shares", "share"}
    return [w for w in _words(title) if w not in drop] == [w for w in _words(issuer_name) if w not in drop]


def _only_preferred(title: str) -> bool:
    """Does the title name preferred shares and nothing beside them? "Series A
    Shares; Series B Shares; Dividend Preferred Shares" names three classes,
    also where the cover prints them on lines of their own and nothing stands
    between them (findings item 364);
    the depositary shares that represent a preferred share are that share."""
    for part in re.split(r";|,\s*(?=series\b|class\b)|\band\b|(?:(?<=shares)|(?<=stock)|(?<=\))) (?=(?:series|class) [a-z]\b)", title):
        if re.search(r"\b(?:shares?|stock)\b", part) and "prefer" not in part and "deposit" not in part:
            return False
    return True


def kind(share_class: str | None, issuer_name: str | None = None) -> str | None:
    """`fund_series`, `preferred`, `debt` — or None for the company's own
    shares and for a title that does not say."""
    title = " ".join((share_class or "").lower().split())
    if not title or _OWN_SHARES.search(title):
        return None
    if "prefer" in title:                  # "MuniFund Term Preferred Shares" is no fund
        return PREFERRED if _only_preferred(title) else None
    if _FUND.search(title.replace("-", " ")):  # before debt: a "Bond ETF" is a fund
        if all(w in _GENERIC for w in _words(title)):
            # the kind of fund, not its name: the issuer's name has to tell
            return None if not issuer_name or _one_fund(issuer_name) else FUND_SERIES
        return None if not issuer_name or _same_name(title, issuer_name) else FUND_SERIES
    if _DEBT.search(title):
        return DEBT
    return None
