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
    ``lost`` a filer's document ("index.json", "infotable.xml", "primary_doc.xml",
    "record", "page") to how often it does not come; ``answer`` is what comes
    instead. A filing may name its quarter behind its rows, and the kind of
    amendment it is or what else its cover says: (…, rows, "2026-06-30",
    "RESTATEMENT"), (…, rows, "2026-06-30", {"confidential": "true", "includes":
    {1: cik}}); a row the numbers of included managers behind its shares, and its
    value with them: (issuer, title, CUSIP, (shares, value)), else a dollar each. One with
    the cover {"form": "13F-NT"} is a notice, without a table. In a filer's record
    stand its newest ``inline`` filings, the others on a page."""

    def __init__(self, filings, first=None, fail=None, lost=None, answer=503, inline=1000):
        self.filings = [(cik, f"{int(cik):010d}-26-{i:06d}", day, rows) for i, (cik, day, rows, *_) in enumerate(filings)]
        self.of = {}                                                                             # (quarter, what the cover says)
        for f, given in zip(self.filings, filings):
            quarter, says = (*given[3:], *(QUARTER, {})[len(given) - 3:])
            self.of[f[1]] = (quarter, {"amendmentType": says} if isinstance(says, str) else says)
        self.inline = inline
        self.first, self.fail = first or {}, dict(fail or {})
        self.lost, self.answer = dict(lost or {}), answer
        self.searched, self.fetched = [], []

    def _may_be_lost(self, url, cik=None, what=None):
        cik = cik or next((c for c, acc, *_ in self.filings if acc.replace("-", "") in url), None)
        key = (cik, what or url.rsplit("/", 1)[1])
        if self.lost.get(key, 0) > 0:
            self.lost[key] -= 1
            raise httpx.HTTPStatusError("lost", request=httpx.Request("GET", url), response=httpx.Response(self.answer))

    def _table(self, rows):
        return ('<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">' + "".join(
            f"<infoTable><nameOfIssuer>{escape(n)}</nameOfIssuer><titleOfClass>{t}</titleOfClass><cusip>{c}</cusip><value>{usd}</value>"
            f"<shrsOrPrnAmt><sshPrnamt>{k}</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt>"
            f"{''.join(f'<otherManager>{m}</otherManager>' for m in managers)}</infoTable>"
            for n, t, c, held, *managers in rows for k, usd in [held if isinstance(held, tuple) else (held, held)]) + "</informationTable>")

    def _cover(self, cik, accession):
        quarter, says = self.of[accession]
        included = "".join(f"<otherManager2><sequenceNumber>{n}</sequenceNumber><otherManager><cik>{c}</cik><name>Manager {c}</name>"
                           "</otherManager></otherManager2>" for n, c in says.get("includes", {}).items())
        tags = [("periodOfReport", f"{quarter[5:]}-{quarter[:4]}"), ("amendmentType", says.get("amendmentType")), ("name", f"Manager {cik}"),
                ("reportType", says.get("reportType", "13F HOLDINGS REPORT")), ("isConfidentialOmitted", says.get("confidential")),
                ("otherManagers2Info", included)]
        return f"<edgarSubmission>{''.join(f'<{tag}>{value}</{tag}>' for tag, value in tags if value)}</edgarSubmission>"

    def _record(self, cik):
        """(A filer's record, its page of older filings), the newest filing first."""
        its = sorted((f for f in self.filings if int(f[0]) == int(cik)), key=lambda f: f[2], reverse=True)
        recent, older = ({"form": [self.of[f[1]][1].get("form") or ("13F-HR/A" if "amendmentType" in self.of[f[1]][1] else "13F-HR") for f in part],
                          "accessionNumber": [f[1] for f in part], "filingDate": [f[2] for f in part],
                          "reportDate": [self.of[f[1]][0] for f in part]} for part in (its[:self.inline], its[self.inline:]))
        page = {"name": f"CIK{int(cik):010d}-submissions-001.json", "filingFrom": min(older["filingDate"], default=""),
                "filingTo": max(older["filingDate"], default="")}
        return {"name": f"Manager {cik}", "filings": {"recent": recent, "files": [page] if older["form"] else []}}, older

    def get(self, url, params=None):
        params = params or {}
        if url == sec_client.SEARCH_URL:
            query = params["q"].strip('"')
            self.searched.append((query, "ciks" in params, int(params.get("from", 0))))
            if self.fail.get(query, 0) > 0:
                self.fail[query] -= 1
                raise httpx.HTTPStatusError("500", request=httpx.Request("GET", url), response=httpx.Response(500))
            words = re.sub(r"[^a-z0-9]+", " ", query.lower()).strip()
            hits = [f for f in self.filings if f" {words} " in re.sub(r"[^a-z0-9]+", " ", " ".join(f" {r[0]} {r[2]} " for r in f[3]).lower())
                    and params.get("startdt", "") <= f[2]]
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
        if m := re.fullmatch(re.escape(sec_client.SUBMISSIONS_URL) + r"/CIK0*(\d+)(-submissions-001)?\.json", url):
            cik, page = m.groups()
            self.fetched.append("page" if page else "record")
            self._may_be_lost(url, cik, self.fetched[-1])
            return self._record(cik)[bool(page)]
        raise httpx.ConnectError(f"unexpected JSON fetch: {url}")

    def text(self, url, params=None):
        self._may_be_lost(url)
        for cik, acc, _day, rows in self.filings:
            if acc.replace("-", "") in url and url.endswith("infotable.xml"):
                return self._table(rows)
            if acc.replace("-", "") in url and url.endswith("primary_doc.xml"):
                return self._cover(cik, acc)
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
