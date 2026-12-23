"""`manage.py prove-persons` (findings item 276): asks about the pairs the duplicate check leaves to a
human, joins those a filing proves, and says which filing."""
import pytest

import manage

PROOF = {"keep_id": "sec:0000928265", "keep_name": "Nelson Peltz", "name": "Nelson Peltz", "form": "6-K", "filed": "2022-05-31",
         "url": "https://www.sec.gov/Archives/edgar/data/217410/000165495422007672/a3638n.htm",
         "quote": "Mr Peltz currently serves as Non-Executive Chairman of The Wendy's Company"}


@pytest.fixture
def calls(monkeypatch):
    from app.config import settings
    from app.scraper import person_proof
    seen = []
    monkeypatch.setattr(settings, "SCRAPER_ENABLED", True)
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", True)
    monkeypatch.setattr(person_proof, "join_proved_persons",
                        lambda **kw: seen.append(kw) or {"asked": 18, "proved": [PROOF], "lost": 1, "left": 2, "followed": 3})
    monkeypatch.setattr(manage, "_hard_id_person_ids", lambda: ["sec:0000928265"])
    return seen


def _run(*args):
    parsed = manage._build_parser().parse_args(["prove-persons", *args])
    parsed.func(parsed)


def test_it_joins_and_names_the_filing(calls, capsys):
    from app.scraper.person_proof import MAX_PAIRS
    _run()
    assert calls == [{"apply": True, "max_pairs": MAX_PAIRS, "seed_ids": None}]
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"  Nelson Peltz (sec:0000928265) takes Nelson Peltz: 6-K of 2022-05-31, {PROOF['url']}"
    assert out[1].strip() == PROOF["quote"]
    assert out[2] == ("Joined 1 persons a filing names with both companies (18 pairs asked about, 1 lost to the network, "
                      "2 left for the next run); the duplicate check joined 3 more with them")


def test_a_dry_run_joins_nobody_and_says_so(calls, capsys):
    _run("--dry-run", "--limit", "5", "--scraped-only")
    assert calls == [{"apply": False, "max_pairs": 5, "seed_ids": ["sec:0000928265"]}]
    out = capsys.readouterr().out
    assert "would take" in out and "Would join 1 persons" in out


def test_it_reads_edgar_only_with_the_scraper_on(calls, monkeypatch, capsys):
    from app.config import settings
    monkeypatch.setattr(settings, "SCRAPER_SEC_EDGAR_ENABLED", False)
    with pytest.raises(SystemExit):
        _run()
    assert calls == [] and "SCRAPER_SEC_EDGAR_ENABLED=true" in capsys.readouterr().out


def test_a_graph_too_large_for_the_full_scan_says_how(calls, monkeypatch, capsys):
    from app.routers.persons import ScanTooLarge
    from app.scraper import person_proof

    def refuse(**_kw):
        raise ScanTooLarge("14,010,118 persons: scan scoped")
    monkeypatch.setattr(person_proof, "join_proved_persons", refuse)
    with pytest.raises(SystemExit):
        _run()
    assert "scan scoped" in capsys.readouterr().out
