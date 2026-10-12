"""The pytest marker descriptions in pyproject.toml name no tracker ID (1.4.1, S-100).

pyproject.toml ships in the sdist, and the live_gads marker's description said "needs S-72 and Q-04", two internal tracker
IDs. test_up265_sdist_scrub.py checks that file's comments and leaves its settings alone, so this checks the one setting
that carries prose: the marker descriptions, with the same pattern.
"""
import re
from pathlib import Path

from test_up265_sdist_scrub import INTERNAL

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _markers(text: str) -> list[str]:
    block = re.search(r"^markers\s*=\s*\[(.*?)^\]", text, re.MULTILINE | re.DOTALL)
    assert block, "pyproject.toml declares no pytest markers"
    return re.findall(r'"((?:[^"\\]|\\.)*)"', block.group(1))


def test_no_marker_description_names_a_story_decision_or_finding():
    hits = [marker for marker in _markers(PYPROJECT.read_text(encoding="utf-8")) if INTERNAL.search(marker)]
    assert hits == [], "tracker IDs in pyproject.toml's marker descriptions:\n  " + "\n  ".join(hits)


def test_the_live_gads_marker_is_still_declared_and_still_says_when_it_runs_and_what_it_needs():
    markers = _markers(PYPROJECT.read_text(encoding="utf-8"))
    live = next(marker for marker in markers if marker.startswith("live_gads:"))
    assert "PMM_LIVE_GADS=1" in live and "docked KeyRing" in live and "Google Cloud project" in live


def test_the_check_reads_the_marker_array_and_flags_an_id_in_it():
    text = '[tool.pytest.ini_options]\nmarkers = [\n    "live: needs S-72 and Q-04",\n    "fine: nothing internal",\n]\n'
    assert [m for m in _markers(text) if INTERNAL.search(m)] == ["live: needs S-72 and Q-04"]
