"""The throwaway integration database is published on localhost only.

A mapping without an address (``2480:2480``) publishes the port on every address of the machine, and
Docker's packet rules pass a host firewall: on the dev server the container,
whose password stands in the README, was reachable from the internet whenever
the integration suite ran (found 2026-12-09). The CI workflow is left out on
purpose — its service container lives on a runner nobody can reach.
"""
import re
from pathlib import Path

import pytest

INTEGRATION = Path(__file__).parent / "integration"
FILES = ["arcadedb-it.sh", "README.md", "conftest.py"]

# `-p`, then a mapping to the container's 2480 that names no host address
PUBLISH = re.compile(r"""-p\s+["']?(?P<mapping>[^\s"']*:2480)\b""")


def _mappings(text: str) -> list[str]:
    return [m.group("mapping") for m in PUBLISH.finditer(text)]


@pytest.mark.parametrize("name", FILES)
def test_the_port_is_published_on_localhost_only(name):
    mappings = _mappings((INTEGRATION / name).read_text())
    assert mappings, f"{name} no longer shows how the container is started"
    for mapping in mappings:
        assert mapping.startswith("127.0.0.1:"), f"{name}: -p {mapping} is public"


def test_the_check_sees_a_public_mapping():
    assert _mappings('docker run -p 2480:2480 img') == ["2480:2480"]
    assert _mappings('dk run -p "${PORT}:2480" img') == ["${PORT}:2480"]
    assert _mappings('docker run -p 127.0.0.1:2480:2480 img') == ["127.0.0.1:2480:2480"]
