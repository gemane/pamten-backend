"""The number EDGAR gives a filing, read out of a filing's address.

Two addresses can be of one filing: the company's side reads Berkshire's
statement in the company's folder, Berkshire's own scrape in Berkshire's. The
number says so, and the writer, the joint reports and the page's sums ask it
here."""
import re

_ACCESSION = re.compile(r"(?<!\d)(\d{10})-?(\d{2})-?(\d{6})(?!\d)")


def accession_of(url: str | None) -> str | None:
    """The accession number in a filing URL: "0001140361-26-010293". The first
    one: a document can be named like another, by its filer's number and a day."""
    m = _ACCESSION.search(url or "")
    return "-".join(m.groups()) if m else None
