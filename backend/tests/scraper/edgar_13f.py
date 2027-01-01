"""A small EDGAR for the 13F tests: managers and what their tables say. A search
finds the filings whose table holds the phrase, as the full-text index does, in
the order given; `ciks=` keeps the filers asked for."""
import re
from contextlib import contextmanager
from unittest.mock import patch
from xml.sax.saxutils import escape

import httpx

from app.scraper import sec_client


class Edgar13F:
    """``filings``: (cik, filing day, [(issuer, title, CUSIP, shares), …]) in the
    index's order of relevance; ``first`` ranks one search's filers itself:
    {query: [cik, …]}. ``fail`` maps a query to how often its search is down,
    ``lost`` a filer's document ("index.json", "infotable.xml", "primary_doc.xml")
    to how often it does not come; ``answer`` is what comes instead. A filing may
    name its quarter and the kind of amendment it is behind its rows:
    (…, rows, "2026-06-30", "RESTATEMENT")."""

    def __init__(self, filings, first=None, fail=None, lost=None, answer=503):
        self.filings = [(cik, f"{int(cik):010d}-26-{i:06d}", day, rows) for i, (cik, day, rows, *_) in enumerate(filings)]
        self.of = {f[1]: given[3:] or (QUARTER,) for f, given in zip(self.filings, filings)}     # (quarter, kind of amendment)
        self.first, self.fail = first or {}, dict(fail or {})
        self.lost, self.answer = dict(lost or {}), answer
        self.searched, self.fetched = [], []

    def _may_be_lost(self, url):
        cik = next((c for c, acc, *_ in self.filings if acc.replace("-", "") in url), None)
        key = (cik, url.rsplit("/", 1)[1])
        if self.lost.get(key, 0) > 0:
            self.lost[key] -= 1
            raise httpx.HTTPStatusError("lost", request=httpx.Request("GET", url), response=httpx.Response(self.answer))

    def _table(self, rows):
        return ('<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">' + "".join(
            f"<infoTable><nameOfIssuer>{escape(n)}</nameOfIssuer><titleOfClass>{t}</titleOfClass><cusip>{c}</cusip><value>1</value>"
            f"<shrsOrPrnAmt><sshPrnamt>{k}</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>"
            for n, t, c, k in rows) + "</informationTable>")

    def get(self, url, params=None):
        params = params or {}
        if url == sec_client.SEARCH_URL:
            query = params["q"].strip('"')
            self.searched.append((query, "ciks" in params, int(params.get("from", 0))))
            if self.fail.get(query, 0) > 0:
                self.fail[query] -= 1
                raise httpx.HTTPStatusError("500", request=httpx.Request("GET", url), response=httpx.Response(500))
            words = re.sub(r"[^a-z0-9]+", " ", query.lower()).strip()
            hits = [f for f in self.filings if f" {words} " in re.sub(r"[^a-z0-9]+", " ", " ".join(f" {n} {c} " for n, _t, c, _k in f[3]).lower())]
            if "ciks" in params:
                hits = [f for f in hits if f"{int(f[0]):010d}" in params["ciks"].split(",")]
            order = self.first.get(query, [])
            hits.sort(key=lambda f: order.index(f[0]) if f[0] in order else len(order))
            at = int(params.get("from", 0))
            return {"hits": {"total": {"value": len(hits)}, "hits": [
                {"_id": f"{acc}:infotable.xml", "_source": {"ciks": [f"{int(cik):010d}"], "file_date": day, "period_ending": self.of[acc][0],
                                                            "display_names": [f"Manager {cik}  (CIK {int(cik):010d})"]}}
                for cik, acc, day, _rows in hits[at:at + 100]]}}
        if url.endswith("/index.json"):
            self.fetched.append(url.split("/")[-2])
            self._may_be_lost(url)
            return {"directory": {"item": [{"name": "infotable.xml"}, {"name": "primary_doc.xml"}]}}
        raise httpx.ConnectError(f"unexpected JSON fetch: {url}")

    def text(self, url, params=None):
        self._may_be_lost(url)
        for cik, acc, _day, rows in self.filings:
            if acc.replace("-", "") in url and url.endswith("infotable.xml"):
                return self._table(rows)
            if acc.replace("-", "") in url and url.endswith("primary_doc.xml"):
                quarter, *kind = self.of[acc]
                return (f"<edgarSubmission><periodOfReport>{quarter[5:]}-{quarter[:4]}</periodOfReport>"
                        + "".join(f"<amendmentInfo><amendmentType>{k}</amendmentType></amendmentInfo>" for k in kind)
                        + f"<filingManager><name>Manager {cik}</name></filingManager></edgarSubmission>")
        raise httpx.ConnectError(f"unexpected text fetch: {url}")

    @contextmanager
    def serve(self):
        with patch.object(sec_client, "_get", side_effect=self.get), \
             patch.object(sec_client, "_get_text", side_effect=self.text):
            yield self


A, B = "084670108", "084670702"
BRK = "BERKSHIRE HATHAWAY INC"
#: the list's spelling, and one nobody would recognise: only the number tells it
CLASS_A, CLASS_B = ("BERKSHIRE HATHAWAY INC DEL", "CL A", A), ("BERKSHIRE HATHAWAY INC DEL", "CL B NEW", B)
ODD_B = ("BERKSHIRE HATH-B", "Equities", B)
SOLAR = ("FIRST SOLAR INC", "COM", "336433107", 5)
DAY, QUARTER = "2026-11-10", "2026-09-30"


def berkshire(**kw):
    """Holders of class A, of class B and of both, each more than a sample of five;
    one of class B whom no name finds. Three filers of each sample hold the other
    class as well, so either teaches it — in two tables by the number alone."""
    return Edgar13F([
        *((str(100 + i), DAY, [(*CLASS_A, i), SOLAR]) for i in range(1, 8)),
        *((str(200 + i), DAY, [(*CLASS_B, 10 * i), SOLAR]) for i in range(1, 8)),
        ("301", DAY, [(*CLASS_A, 7), (*ODD_B, 7000)]), ("302", DAY, [(*CLASS_A, 8), (*CLASS_B, 8000)]),
        ("303", DAY, [(*CLASS_A, 9), (*ODD_B, 9000)]), ("401", DAY, [(*ODD_B, 4000)]),
    ], first={A: ["301", "302", "303", "101", "102"], B: ["401", "201", "202", "302", "303"],
              BRK: ["105", "205", "104", "204", "302"]}, **kw)
