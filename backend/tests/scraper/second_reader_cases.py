"""Two ownership tables of 2026 proxies, trimmed, and answers of the second reader about them, written by the text of the cells
they point at — for the unit and the integration tests of app/scraper/second_reader.py. Not a test module."""
from app.scraper import second_reader as sr

MODEL = "claude-opus-5-6"
A, B = "Class A Common Stock", "Class B Common Stock"
URL = "https://www.sec.gov/Archives/edgar/data/1415404/000110465926012345/sats-20260301xdef14a.htm"
BEFORE = "Security ownership of certain beneficial owners as of March 2, 2026."

#: EchoStar 2026: the heading of the votes on three lines, the founder's convertible shares counted in his percentage
ECHOSTAR = [["", "Amount and", "", ""],
            ["", "Nature of", "", "Total"],
            ["", "Beneficial", "Percentage", "Voting"],
            ["Name (1)", "Ownership", "of Class (2)", "Power (3)"],
            ["Class A Common Stock:", "", "", ""],
            ["Charles W. Ergen (4), (5)", "148,681,347", "50.9%", "90.3%"],
            ["State Street Corporation (7)", "10,669,170", "6.7%", "*"],
            ["BlackRock, Inc. (8)", "10,564,121", "6.6%", "*"],
            ["Vanguard Capital Management LLC (9)", "9,852,274", "6.2%", "*"],
            ["A Director Example (11)", "807,935", "*", "*"]]
#: Strive 2026: a trust whose name begins like a person's
STRIVE = [["", "Amount of Class A Common Stock", "Amount of Class B Common Stock", "Percent of Class A (%)", "Percent of Class B (%)"],
          ["Named Executive Officers and Directors:", "", "", "", ""],
          ["A Director Example (1)", "60,020", "375,264", "*", "3.80%"],
          ["5% Stockholders:", "", "", "", ""],
          ["Vivek Ramaswamy (7)", "—", "5,693,897", "—", "57.63%"],
          ["Ramaswamy 2021 Irrevocable Trust (8)", "—", "1,418,942", "—", "14.36%"]]


def page(*tables, before=BEFORE):
    out = "<html><body>"
    for rows in tables:
        out += f"<p>{before}</p><table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows) + "</table>"
    return out + "</body></html>"


def cell_of(tables, text, beside=None):
    """The number of the cell with this text, in the row of ``beside`` where the text stands on several."""
    for t in tables:
        for r, row in enumerate(t["grid"]):
            if beside is None or any(s == beside for _, _, s in row):
                for a, _, s in row:
                    if s == text:
                        return f"T{t['t']}R{r}C{a}"
    raise AssertionError(f"no cell {text!r}")


def holder(tables, cell, *percents, names=None, group=False):
    """A holder as the model reports one. ``percents``: (the cell's text, the shares' or None, of, security)."""
    return {"cell": cell_of(tables, cell), "names": names or [cell.split(" (")[0]], "group": group,
            "percents": [{"cell": cell_of(tables, p, cell), "shares": n and cell_of(tables, n, cell), "of": of, "security": security}
                         for p, n, of, security in percents]}



def echostar():
    tables = sr.case_of(page(ECHOSTAR))
    return tables, {"holders": [
        holder(tables, "Charles W. Ergen (4), (5)", ("50.9%", "148,681,347", "class", A), ("90.3%", "148,681,347", "votes", None)),
        holder(tables, "State Street Corporation (7)", ("6.7%", "10,669,170", "class", A)),
        holder(tables, "BlackRock, Inc. (8)", ("6.6%", "10,564,121", "class", A)),
        holder(tables, "Vanguard Capital Management LLC (9)", ("6.2%", "9,852,274", "class", A))],
        "others": [cell_of(tables, "A Director Example (11)")]}


def strive():
    tables = sr.case_of(page(STRIVE))
    return tables, {"holders": [
        holder(tables, "Vivek Ramaswamy (7)", ("57.63%", "5,693,897", "class", "Class B")),
        holder(tables, "Ramaswamy 2021 Irrevocable Trust (8)", ("14.36%", "1,418,942", "class", "Class B"))],
        "others": [cell_of(tables, "A Director Example (1)")]}
