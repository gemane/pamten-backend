"""A CUSIP: the nine characters a US security is numbered with, the last of them a check digit.

EDGAR states CUSIPs on 13D/G covers, in 13F tables and on Form F-6; every reader of one, and the
securities bridge (`gleif_isin`), asks here whether it is one."""
import re

_CUSIP = re.compile(r"^[0-9A-Z*@#]{8}[0-9]$")


def _char_value(c: str) -> int:
    if c.isdigit():
        return int(c)
    if c.isalpha():
        return ord(c) - ord("A") + 10
    return {"*": 36, "@": 37, "#": 38}[c]


#: What a filer types where an issuer has no CUSIP — an unlisted fund's shares
#: mostly. Its check digit is right, so the check alone let it through: nine of
#: dev's 4,871 13D/G covers state it, and four unrelated companies carried it as
#: their security (findings item 227). Only this code: real CUSIPs begin with
#: zeros ("000360206"), and no other code of one repeated character passes the
#: check digit.
PLACEHOLDER_CUSIP = "000000000"


def cusip_valid(cusip: str | None) -> bool:
    """A nine-character CUSIP whose check digit is right — a 13F table's
    typo or a truncated value is no security, and an ISIN derived from it
    could name another issuer. Nine zeros are no security either
    (`PLACEHOLDER_CUSIP`)."""
    c = (cusip or "").strip().upper()
    if not _CUSIP.match(c) or c == PLACEHOLDER_CUSIP:
        return False
    total = 0
    for i, ch in enumerate(c[:8]):
        v = _char_value(ch)
        if i % 2 == 1:
            v *= 2
        total += v // 10 + v % 10
    return (10 - total % 10) % 10 == int(c[8])
