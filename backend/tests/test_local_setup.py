"""
What a newcomer starts with fits together: compose.yaml, backend/.env.example, the README's
"Getting started", the settings, and the ArcadeDB the tests run against.

CI's job `Start guide` follows the README for real (.github/start-guide.sh). These tests say at
once, and without Docker, which of the pieces no longer agree. Until 2026-12-28 nobody created
the database the guide spoke of, and nothing said so (findings item 447).
"""
import re
import subprocess
from pathlib import Path

import pytest

from app.config import INSECURE_DEFAULT_SECRET_KEY, Settings

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
COMPOSE = (ROOT / "compose.yaml").read_text()
EXAMPLE = (BACKEND / ".env.example").read_text()
README = (ROOT / "README.md").read_text()
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
IT_SCRIPT = (BACKEND / "tests" / "integration" / "arcadedb-it.sh").read_text()
CONFIGURATION = (ROOT / "docs" / "configuration.md").read_text()

#: every line that sets something, and every one that shows how, behind a `#`
EXAMPLE_SETS = dict(re.findall(r"^([A-Z][A-Z0-9_]*)=(.*)$", EXAMPLE, re.M))
EXAMPLE_NAMES = set(re.findall(r"^#?\s?([A-Z][A-Z0-9_]*)=", EXAMPLE, re.M))


def _guide() -> list[str]:
    """The commands of the README's first block under "Getting started", without the remarks."""
    block = README.split("## Getting started", 1)[1].split("```bash\n", 1)[1].split("```", 1)[0]
    return [line.split("  #")[0].strip() for line in block.splitlines() if line.strip()]


@pytest.fixture
def from_the_example(monkeypatch):
    """The settings of a fresh copy of .env.example, and of nothing else in the environment."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name, raising=False)
    return Settings(_env_file=BACKEND / ".env.example")


# ── The settings file ─────────────────────────────────────────────────────────

def test_the_app_starts_with_a_plain_copy_of_the_example(from_the_example):
    s = from_the_example
    assert s.ARCADEDB_URL == "http://localhost:2480"
    assert s.SECRET_KEY == INSECURE_DEFAULT_SECRET_KEY and s.DEBUG     # refused with DEBUG off
    assert "http://localhost:5173" in s.cors_origins_list              # `npm run dev` of the frontend
    assert "http://localhost:4173" in s.cors_origins_list              # `npm run preview`
    assert s.REFRESH_COOKIE_SECURE is False                            # http, not https


def test_nothing_in_the_example_asks_anybody_outside(from_the_example):
    s = from_the_example
    assert not s.SCRAPER_ENABLED and not s.GEOCODING_ENABLED and not s.ANALYTICS_ENABLED
    assert not s.EMAIL_BACKEND and not s.OBJECT_STORE_BUCKET


def test_every_name_in_the_example_is_a_setting():
    assert EXAMPLE_NAMES <= set(Settings.model_fields), EXAMPLE_NAMES - set(Settings.model_fields)


def test_no_secret_stands_in_the_example():
    """The two that go with the local database and DEBUG are known to everybody; any other key,
    password or token is an empty place to fill in."""
    known = {"ARCADEDB_PASSWORD", "SECRET_KEY"}
    secret = {n for n in EXAMPLE_SETS if re.search(r"KEY|SECRET|PASSWORD|TOKEN", n)} - known
    assert len(secret) >= 6
    assert {n for n in secret if EXAMPLE_SETS[n].strip()} == set()


def test_every_setting_has_its_line_in_the_documentation():
    missing = [n for n in Settings.model_fields if f"`{n}`" not in CONFIGURATION]
    assert missing == [], "add a row to docs/configuration.md"


# ── The database ──────────────────────────────────────────────────────────────

def test_the_example_opens_the_database_compose_starts(from_the_example):
    s = from_the_example
    assert f"-Darcadedb.server.rootPassword={s.ARCADEDB_PASSWORD}" in COMPOSE
    assert f"-Darcadedb.server.defaultDatabases={s.ARCADEDB_DATABASE}[{s.ARCADEDB_USERNAME}]" in COMPOSE
    assert s.ARCADEDB_USERNAME == "root"


def test_the_database_is_reachable_from_this_computer_only():
    ports = re.findall(r'^\s+- "?([\d.:]+:\d+)"?$', COMPOSE, re.M)
    assert ports == ["127.0.0.1:2480:2480"]


def test_every_test_runs_against_the_database_the_guide_starts():
    image = re.search(r"image: (arcadedata/arcadedb:\S+)", COMPOSE).group(1)
    assert not image.endswith("latest")
    assert re.findall(r"image: (arcadedata/arcadedb:\S+)", CI) == [image]
    assert re.search(r"ARCADEDB_IT_IMAGE:-(\S+?)\}", IT_SCRIPT).group(1) == image


def test_the_test_script_removes_no_volume_but_its_own():
    """It removed every volume no container used just then: the database of compose.yaml after a
    `docker compose down`, and those of any other project on the computer."""
    code = [line for line in IT_SCRIPT.splitlines() if not line.lstrip().startswith("#")]
    assert not [line for line in code if "volume" in line or "prune" in line]
    assert subprocess.run(["bash", "-n", str(BACKEND / "tests" / "integration" / "arcadedb-it.sh")]).returncode == 0


# ── The guide ─────────────────────────────────────────────────────────────────

def test_the_guide_goes_from_the_database_to_the_running_app():
    assert _guide() == [
        "cd backend",
        "docker compose up -d --wait",
        "python3.13 -m venv venv && source venv/bin/activate",
        "pip install -r requirements-dev.txt",
        "cp .env.example .env",
        "python manage.py sample-data",
        "uvicorn app.main:app --reload",
    ]
    assert (BACKEND / ".python-version").read_text().strip().startswith("3.13")


def test_the_guide_gives_the_password_the_database_has(from_the_example):
    assert f"ARCADEDB_IT_PASSWORD='{from_the_example.ARCADEDB_PASSWORD}'" in README
    assert f"ARCADEDB_IT_URL={from_the_example.ARCADEDB_URL}" in README


def test_the_project_structure_names_only_what_there_is():
    """`location.py` stood in it long after the file had gone."""
    block = README.split("## Project structure", 1)[1].split("```")[1]
    missing, folders = [], []
    for line in block.splitlines():
        entry = re.match(r"^((?:[│ ]   |[├└]── )*)([\w.*/-]+)", line)
        if not entry:
            continue
        depth = len(entry.group(1)) // 4
        folders[depth:] = [entry.group(2)]
        path = "/".join(part.rstrip("/") for part in folders)
        if not list(ROOT.glob(path)):
            missing.append(path)
    assert folders and missing == []


# ── The rules for contributors ────────────────────────────────────────────────

def test_the_notes_for_assistants_go_with_the_guide(from_the_example):
    """AGENTS.md, which CLAUDE.md takes in: its commands are the README's, for one file."""
    notes = (ROOT / "AGENTS.md").read_text()
    block = notes.split("```bash\n", 1)[1].split("```", 1)[0]
    files = re.findall(r"\btests/\S+\.py", block)
    assert len(files) == 2 and [f for f in files if not (BACKEND / f).is_file()] == []
    for command in ("docker compose up -d --wait", "ruff check .", "lint-imports --no-cache",
                    f"ARCADEDB_IT_PASSWORD='{from_the_example.ARCADEDB_PASSWORD}'"):
        assert command in block and command in README, command
    assert (ROOT / "CLAUDE.md").read_text() == "@AGENTS.md\n"


def test_the_licences_a_contributor_reads_are_those_the_check_knows():
    from tests.test_dependency_licences import ALLOWED, FORBIDDEN
    rule = re.search(r"- \*\*Licences\.\*\*(.*?)Its licence", (ROOT / "CONTRIBUTING.md").read_text(), re.S).group(1)
    allowed, never = rule.split("never", 1)
    assert set(ALLOWED.findall(allowed)) == {"MIT", "Apache", "BSD", "ISC", "PSF", "MPL"}
    assert set(FORBIDDEN.findall(never)) == {"GPL", "AGPL", "LGPL", "SSPL", "commercial"}
    assert not FORBIDDEN.search(allowed) and not ALLOWED.search(never)
