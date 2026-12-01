"""The repository's README, held to what goes stale between releases.

`release_check.py` holds a line that claims a version ("Status: 0.5") to the
version the packages declare. A console sample is no claim, so nothing held
it: the boot lines of `emet-talk` in `README.md` printed `from
emet-providers 0.5.7` and were stale the day 0.5.8 began (0.5.7's I3-3,
0.5.8's L41). The sample now writes the version as `X.Y.Z`, and this test
keeps it so.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: A first-party package named with a version number, as the boot lines
#: name the package a plugin came from.
VERSIONED = re.compile(r"\bemet-(?:sdk|hal|providers|engine) \d+\.\d+\.\d+\b")


def stale(text: str) -> list[str]:
    """Each line that names a first-party package with a version number."""
    return [line.strip() for line in text.splitlines() if VERSIONED.search(line)]


def test_the_readme_names_no_package_at_a_version():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert stale(readme) == []
    assert readme.count("from emet-providers X.Y.Z") == 3, "the sample's three provider lines"


def test_the_engine_readmes_boot_lines_name_no_providers_version():
    """emet-engine's README prints the same three boot lines; its tree line names versions on purpose."""
    readme = (REPO / "emet-engine" / "README.md").read_text(encoding="utf-8")
    assert [line for line in stale(readme) if "from emet-" in line] == []
    assert readme.count("from emet-providers X.Y.Z") == 3, "the sample's three provider lines"


def test_a_package_at_a_version_is_caught():
    line = "  words    deepgram, nova-3, at api.deepgram.com, key EMET_DEEPGRAM_KEY, from emet-providers 0.5.7"
    assert stale(line) == [line.strip()]
    assert stale("from emet-hal 1.0.0\nfrom emet-providers X.Y.Z\nStatus: 0.5 (early)\n") == ["from emet-hal 1.0.0"]
