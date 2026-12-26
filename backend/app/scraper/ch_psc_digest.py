"""
The digest of a Companies House PSC snapshot — one hash per record — and the diff of two.

The full import writes one from the bytes it loads (`DigestSink`), the refresh writes one
of today's snapshot and compares it with the last (`diff_digests`); what the difference
means for the graph is `ch_psc_incremental.py`'s.

## What gets hashed, and why not the obvious things

Not the raw line, and not Companies House's own `etag`. Both are cheaper and both
are wrong for the same reason: `identity_verification_details` is mid-rollout
across the register, present on 44% of individual records and climbing. Either
would report millions of records as changed for a field the graph does not read.
A false positive costs one idempotent rewrite; a *mass* false positive costs a
multi-hour run that changes nothing.

So the digest covers a **projection**: exactly the fields `psc_record()` consumes.
Its failure mode is drift between the two — which is a test, not a mystery, and
`test_ch_psc_incremental.py` asserts every mapped field moves the digest and that
the ignored ones do not.

## Memory

The register is ~15.6M records. Everything here streams: a `dict` of that many
keys would want ~4.4 GB and this box has ~1.5 GB free. The digest sidecar is a
sorted TSV (gzipped, ~583 MB), and the diff is a two-cursor merge over two of
them — about 50 MB of resident memory regardless of register size.

`LC_ALL=C` on the sort is load-bearing, not a micro-optimisation: it is ~6× faster,
and it is the only collation whose ordering a Python string comparison reproduces.
A locale-collated sidecar walked by a byte-ordered merge silently mis-classifies
every record whose link straddles a collation difference.
"""
import gzip
import json
import logging
import os
import re
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from hashlib import blake2b
from typing import IO, Iterator

from app.scraper.bulk_import import _ProgressBar, _loads

log = logging.getLogger(__name__)

#: Bump when `_projection` changes. Every stored digest is invalidated by such a
#: change, and a refresh that did not notice would report the whole register as
#: changed and rewrite 15.6M edges.
PROJECTION_VERSION = 1

#: `persons-with-significant-control-snapshot-2026-07-27.txt`
_ENTRY_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")
#: Pulls the self link out of a raw line without parsing the JSON — pass B tests
#: ~15.6M lines for membership and full-parses only the handful that changed.
#:
#: Anchored on the `links` object rather than on `"self"` alone. Position is not a
#: safe tiebreak: Companies House emits keys alphabetically, so `links` sits in the
#: middle of the line, and neither the first nor the last `"self"` is reliably the
#: right one if any other object ever carries that key.
_SELF_RE = re.compile(rb'"links"\s*:\s*\{[^{}]*?"self"\s*:\s*"([^"]+)"')


def _projection(rec: dict) -> list:
    """The parts of a record the graph actually reads, in a fixed order.

    Deliberately a hand-written list rather than `psc_record()`'s output: the
    mapping returns derived values (band floors, parsed names), and a change in
    *derivation* should not look like a change in the *record*. This is the source
    data those derivations read, and nothing else.
    """
    data = rec.get("data") or {}
    return [
        rec.get("company_number"),
        data.get("kind"),
        data.get("name"),
        data.get("name_elements"),
        data.get("nationality"),
        data.get("country_of_residence"),
        data.get("date_of_birth"),
        data.get("natures_of_control"),
        data.get("notified_on"),
        data.get("ceased_on"),
        data.get("identification"),
        data.get("address"),
        (data.get("links") or {}).get("self"),
        # the identity-verification day the import keeps as a match key
        # (findings item 124). Only where there is one: a record without it
        # keeps the digest it had, so adding this did not make the whole
        # register look changed.
        *([verified] if (verified := (data.get("identity_verification_details") or {})
                         .get("identity_verified_on")) else []),
    ]


def record_digest(rec: dict) -> str:
    """A short, stable digest of everything the graph would store for this record."""
    blob = json.dumps(_projection(rec), sort_keys=True, separators=(",", ":"),
                      default=str).encode()
    return blake2b(blob, digest_size=9).hexdigest()


def self_link_of(line: bytes) -> str | None:
    """The self link in a raw snapshot line, found without parsing it.

    Anchored on `links.self`, not on any `"self"` in the line. Being wrong here is
    silent — the record simply never matches the change set and is skipped — so the
    pattern names the structure it wants rather than relying on where it falls.
    """
    m = _SELF_RE.search(line)
    return m.group(1).decode() if m else None


def snapshot_entry(zf: zipfile.ZipFile) -> str:
    """The single NDJSON member of a PSC snapshot zip."""
    names = [n for n in zf.namelist() if not n.endswith("/")]
    if len(names) != 1:
        raise ValueError(f"expected one entry in the snapshot, found {len(names)}: {names}")
    return names[0]


def snapshot_date(entry_name: str) -> str:
    """The date Companies House stamped into the entry name.

    The register's own truth-time, and better than the file's mtime: it survives a
    copy, and it is what a closed edge is dated with, so the same input produces
    the same graph whenever it is applied.
    """
    m = _ENTRY_DATE.search(entry_name)
    if not m:
        raise ValueError(f"no snapshot date in entry name {entry_name!r}")
    return m.group(1)


def _open_snapshot(filepath: str) -> tuple[IO[bytes], str, int]:
    """(stream, entry name, uncompressed size) for a snapshot zip or bare NDJSON."""
    if filepath.lower().endswith(".zip"):
        zf = zipfile.ZipFile(filepath)
        entry = snapshot_entry(zf)
        return zf.open(entry), entry, zf.getinfo(entry).file_size
    return open(filepath, "rb"), os.path.basename(filepath), os.path.getsize(filepath)  # noqa: WPS515


class DigestSink:
    """Collects `link\tdigest` rows on disk, then sorts and gzips them.

    On disk, not in a list: the register is ~15.6M rows and the unsorted text is
    1.6 GB. Buffering that in memory is precisely the mistake this whole design
    exists to avoid, and it is an easy one to make when the code reads as "collect
    then write".

    `sort` does the external merge — it spills to `-T` and is bounded by `-S`, so
    peak memory is the sort buffer rather than the file.
    """

    def __init__(self, out_path: str, tmp_dir: str | None = None):
        self.out_path = out_path
        self.tmp_dir = (tmp_dir or os.environ.get("SCRAPER_TMP_DIR")
                        or os.path.dirname(out_path) or ".")
        os.makedirs(self.tmp_dir, exist_ok=True)
        self._unsorted = os.path.join(self.tmp_dir, f"{os.path.basename(out_path)}.unsorted")
        self._fh = open(self._unsorted, "w", encoding="utf-8")  # noqa: WPS515
        self.rows = 0

    def add(self, link: str, digest: str) -> None:
        self._fh.write(f"{link}\t{digest}\n")
        self.rows += 1

    def add_record(self, rec: dict) -> bool:
        """Digest one snapshot record. False when it carries no link to key on."""
        link = ((rec.get("data") or {}).get("links") or {}).get("self")
        if not link:
            return False
        self.add(link, record_digest(rec))
        return True

    def finish(self) -> str:
        self._fh.close()
        env = {**os.environ, "LC_ALL": "C"}       # see the module docstring
        sorted_path = f"{self._unsorted}.sorted"
        subprocess.run(["sort", "-S", "256M", "-T", self.tmp_dir, "-o", sorted_path,
                        self._unsorted], check=True, env=env)
        with open(sorted_path, "rb") as src, gzip.open(self.out_path, "wb", compresslevel=1) as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
        os.unlink(self._unsorted)
        os.unlink(sorted_path)
        return self.out_path

    def abandon(self) -> None:
        try:
            self._fh.close()
            os.unlink(self._unsorted)
        except OSError:
            pass


def write_digest(filepath: str, out_path: str, limit: int | None = None,
                 tmp_dir: str | None = None) -> dict:
    """Digest every record in a snapshot into a sorted, gzipped `link\\tdigest` TSV.

    Sorted with `LC_ALL=C sort` so the merge walk can compare bytes — see the module
    docstring on why that is correctness rather than speed.
    """
    raw, entry, _ = _open_snapshot(filepath)
    sink = DigestSink(out_path, tmp_dir)
    counts = {"records": 0, "skipped": 0, "errors": 0}
    bar = _ProgressBar("PSC digest")
    try:
        for line in raw:
            if limit and counts["records"] >= limit:
                break
            counts["records"] += 1
            try:
                rec = _loads(line)          # orjson where available: ~2× on 15.8M lines
            except ValueError:
                counts["errors"] += 1
                continue
            # No link, no key — such a record can never be matched to an edge, so
            # it cannot take part in a diff. Counted, not silently dropped.
            if not sink.add_record(rec):
                counts["skipped"] += 1
            if counts["records"] % 200000 == 0:
                bar.render(counts["records"], 0)
    except BaseException:
        sink.abandon()
        raise
    finally:
        raw.close()
    sink.finish()

    counts["entry"] = entry
    counts["snapshot_date"] = snapshot_date(entry)
    counts["digest"] = out_path
    bar.finish(f"{counts['records']:,} records digested → {os.path.basename(out_path)}")
    log.info("PSC digest done: %s", counts)
    return counts


@dataclass
class DiffResult:
    """What moved between two snapshots. `touched` is the membership set pass B
    tests each line against; `vanished` needs no snapshot, only the graph."""
    touched: set[str] = field(default_factory=set)     # added + changed
    vanished: list[str] = field(default_factory=list)
    added: int = 0
    changed: int = 0
    prev_records: int = 0
    new_records: int = 0

    @property
    def total(self) -> int:
        return self.added + self.changed + len(self.vanished)


def _digest_rows(path: str) -> Iterator[tuple[str, str]]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            link, _, digest = line.rstrip("\n").partition("\t")
            if link:
                yield link, digest


def diff_digests(prev_path: str, new_path: str) -> DiffResult:
    """Two-cursor merge over two sorted digest files.

    Both are byte-sorted, so this walks each exactly once and holds only the change
    set — the reason the whole design fits in ~50 MB whatever the register's size.
    """
    out = DiffResult()
    prev, new = _digest_rows(prev_path), _digest_rows(new_path)
    p, n = next(prev, None), next(new, None)
    while p is not None or n is not None:
        if n is None or (p is not None and p[0] < n[0]):
            out.vanished.append(p[0])
            out.prev_records += 1
            p = next(prev, None)
        elif p is None or n[0] < p[0]:
            out.touched.add(n[0])
            out.added += 1
            out.new_records += 1
            n = next(new, None)
        else:
            if p[1] != n[1]:
                out.touched.add(n[0])
                out.changed += 1
            out.prev_records += 1
            out.new_records += 1
            p, n = next(prev, None), next(new, None)
    return out


def default_digest_path(filepath: str) -> str:
    return os.path.join(os.path.dirname(filepath) or ".", "psc-digest.tsv.gz")


def rotate_digest(new_path: str, live_path: str) -> None:
    """Install the new digest as the baseline, keeping one generation back.

    Only ever called after a clean apply. Rotating first would lose those changes
    permanently on a crash; rotating last leaves tomorrow's diff computed against
    the older digest — a superset, redone idempotently. That asymmetry is why the
    writes must be idempotent even though the diff itself is exact.

    One generation back is kept as `.prev`, so a run applied against the wrong
    baseline can be re-derived instead of requiring a full re-import.
    """
    if os.path.exists(live_path):
        os.replace(live_path, f"{live_path}.prev")
    os.replace(new_path, live_path)


def new_digest_tempfile(live_path: str) -> str:
    fd, path = tempfile.mkstemp(prefix="psc-digest-", suffix=".tsv.gz",
                                dir=os.path.dirname(live_path) or ".")
    os.close(fd)
    os.unlink(path)
    return path
