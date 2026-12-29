"""Every record of the dev database, with every field, beside a snapshot (read-only).

The snapshot counts and names. What a record says in full it does not keep, so two records that
contradict each other were invisible to it. `snapshot.py` reads them all once and keeps them, one
gzipped file a type, in `<snapshot>-records/`; `contradictions.py` looks through them.

Left out on purpose: the accounts and their tokens, the statistics, the import lock."""
import gzip
import json
import os

NODES = ("Entity", "Person", "VotingGroup")
EDGES = ("OWNS", "HAS_ROLE", "MEMBER_OF", "SUCCEEDED_BY", "RELATED_TO", "DUAL_LISTED_WITH", "NOT_DUPLICATE")
TYPES = NODES + EDGES + ("Claim", "StakeHistory", "IndustryCode", "MergedId", "MergeLog", "Source",
                         "GeoCache", "ScrapeRun")
PAGE = 4000


def read(q) -> dict:
    """{type: [record, ...]} in storage order. `q` runs a SQL query."""
    out = {}
    for t in TYPES:
        rows, page = [], None
        while page is None or len(page) == PAGE:
            after = f"WHERE @rid > {page[-1]['@rid']} " if page else ""
            page = q(f"SELECT FROM {t} {after}ORDER BY @rid LIMIT {PAGE}")
            rows += page
        out[t] = rows
    return out


def folder(snapshot: str) -> str:
    """Where the records of a snapshot stand: `after.json` -> `after-records`."""
    return os.path.splitext(snapshot)[0] + "-records"


def save(path: str, records: dict, day: str) -> None:
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "day.txt"), "w") as f:
        f.write(day)
    for t, rows in records.items():
        with gzip.open(os.path.join(path, f"{t}.jsonl.gz"), "wt", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def load(path: str) -> tuple[dict, str]:
    """The records of a folder, and the day they were read."""
    with open(os.path.join(path, "day.txt")) as f:
        out, day = {}, f.read().strip()
    for name in sorted(os.listdir(path)):
        if name.endswith(".jsonl.gz"):
            with gzip.open(os.path.join(path, name), "rt", encoding="utf-8") as f:
                out[name.removesuffix(".jsonl.gz")] = [json.loads(line) for line in f]
    return out, day
