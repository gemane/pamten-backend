"""The Dependency audit's exceptions (`audit-exceptions.txt`, findings item
237): each is granted for one locked version, with a date and a reason, and
the CI job reads exactly that file."""
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
LINE = re.compile(r"^(?P<id>(?:PYSEC|GHSA|CVE)-\S+)\s+(?P<package>[A-Za-z0-9_.-]+)==(?P<version>\S+)"
                  r"\s+(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<why>\S.{15,})$")


def _exceptions(text: str | None = None) -> list[dict]:
    text = (BACKEND / "audit-exceptions.txt").read_text() if text is None else text
    rows = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    out = []
    for row in rows:
        m = LINE.match(row)
        assert m, f"audit-exceptions.txt: not '<id> <package>==<version> <date> <why>': {row!r}"
        out.append(m.groupdict())
    return out


def _locked(package: str, lock: str) -> set[str]:
    return set(re.findall(rf"(?mi)^{re.escape(package)}==(\S+)", (BACKEND / lock).read_text()))


def stale(exceptions: list[dict], locked) -> list[str]:
    """The exceptions whose package is no longer locked at the version they were granted for."""
    return [f"{e['id']} ({e['package']}=={e['version']})" for e in exceptions
            if not any(e["version"] in locked(e["package"], lock)
                       for lock in ("requirements.txt", "requirements-dev.txt"))]


def test_every_exception_names_its_version_date_and_reason():
    ids = [e["id"] for e in _exceptions()]
    assert len(ids) == len(set(ids))


def test_an_exception_holds_only_for_the_locked_version_it_was_granted_for():
    # the lock moved — a fixed release, or the package is gone: remove the line
    assert stale(_exceptions(), _locked) == []


def test_a_moved_lock_makes_its_exception_stale():
    rows = _exceptions("PYSEC-2026-4403  orjson==3.12.0  2026-12-11  loads() key substitution\n"
                       "PYSEC-2026-1  other==1.0  2026-12-11  some reason long enough\n")
    assert stale(rows, lambda package, lock: {"3.13.1"} if package == "orjson" else {"1.0"}) \
        == ["PYSEC-2026-4403 (orjson==3.12.0)"]


def test_a_line_without_a_reason_is_refused():
    import pytest
    with pytest.raises(AssertionError):
        _exceptions("PYSEC-2026-4403  orjson==3.12.0  2026-12-11\n")


def test_the_ci_job_reads_this_file_for_both_locks():
    ci = (BACKEND.parent / ".github/workflows/ci.yml").read_text()
    assert "audit-exceptions.txt" in ci
    audits = [line for line in ci.splitlines() if line.strip().startswith("pip-audit -r")]
    assert len(audits) == 2 and all(line.rstrip().endswith("$ignore") for line in audits)
    assert "--ignore-vuln PYSEC" not in ci and "--ignore-vuln GHSA" not in ci   # no id outside the file
