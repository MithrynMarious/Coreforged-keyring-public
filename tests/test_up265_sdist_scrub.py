"""The sdist's own files carry none of the City's internal language (LAUNCHTRAIN-266 S-08, bullet S08e item 2).

test_s31_h3_wheel_scrub.py scans the wheel. The sdist goes to PyPI too, and beside src/ it ships files from the repo root:
pyproject.toml, whose comments named decision and story IDs, MANIFEST.in, README.md and LICENSE, and the PKG-INFO and
setup.cfg the build writes from them. This builds the sdist from a scratch copy, as the wheel scrub builds its wheel, and
scans every file at the sdist's root with the wheel scrub's own patterns. Story and finding IDs (S-15) and judge names
aren't in that list, so pyproject.toml's comments are checked for them here as well. Its settings are not: a setting is
not a comment, and this check changes none.
"""
import importlib.util
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from checkout_fixtures import child_env
from test_s31_h3_wheel_scrub import scan

REPO = Path(__file__).resolve().parents[1]
ROOT_FILES = ("pyproject.toml", "MANIFEST.in", "README.md", "LICENSE")
# A tracker ID (a story, decision, knack, EAM, question or finding number, an EPIC) or a reviewer's name.
INTERNAL = re.compile(r"\b(?:S|DEC|K|E|Q|F|L|M|H|I)-\d{1,4}\b|\bEPIC-|\bjudge\b|\bbullet\b|\b(?:CipherWard|Jester|Gauge|Sofer)\b",
                      re.IGNORECASE)


def _comment_hits(text: str) -> list[str]:
    return [f"{n}: {line.strip()}" for n, line in enumerate(text.splitlines(), 1)
            if line.lstrip().startswith("#") and INTERNAL.search(line)]


@pytest.fixture(scope="module")
def sdist_root(tmp_path_factory) -> dict:
    """{file name: text} for every file at the root of an sdist built from a scratch copy of this tree."""
    if importlib.util.find_spec("setuptools") is None:
        pytest.skip("setuptools is needed to build the sdist offline")
    tmp = tmp_path_factory.mktemp("sdist")
    project = tmp / "project"
    project.mkdir()
    for name in ROOT_FILES:
        shutil.copy2(REPO / name, project / name)
    shutil.copytree(REPO / "src", project / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    out = tmp / "dist"
    out.mkdir()
    build = "import sys, setuptools.build_meta as backend; backend.build_sdist(sys.argv[1])"
    result = subprocess.run([sys.executable, "-c", build, str(out)], cwd=str(project), env=child_env(checkout=False),
                            capture_output=True, timeout=600)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-2000:]
    sdists = list(out.glob("*.tar.gz"))
    assert len(sdists) == 1, sdists
    texts = {}
    with tarfile.open(sdists[0]) as tar:
        for member in tar.getmembers():
            parts = member.name.split("/")
            if member.isfile() and len(parts) == 2:  # <name>-<version>/<file>
                texts[parts[1]] = tar.extractfile(member).read().decode("utf-8")
    return texts


def test_the_scan_reaches_every_file_the_sdist_ships_from_the_root(sdist_root):
    assert {*ROOT_FILES, "PKG-INFO", "setup.cfg"} <= set(sdist_root), sorted(sdist_root)


def test_no_file_at_the_sdists_root_carries_the_citys_internal_language(sdist_root):
    hits = [hit for name, text in sorted(sdist_root.items()) for hit in scan(name, text)]
    assert hits == [], "City-internal language at the sdist's root:\n  " + "\n  ".join(hits)


def test_pyprojects_comments_name_no_story_finding_or_reviewer():
    hits = _comment_hits((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert hits == [], "pyproject.toml's comments:\n  " + "\n  ".join(hits)


@pytest.mark.parametrize("comment", ["# the renamed module (S-15)", "# as of DEC-011", "# judge-4 asked", "# bullet S08e",
                                     "# CipherWard's F-1", "# (EPIC-BIAB-261)"])
def test_the_comment_check_flags_each_kind(comment):
    assert _comment_hits(f"{comment}\n"), comment


@pytest.mark.parametrize("line", ["# The console script names the renamed module.", "# utf-8 text, sha-256 hashes",
                                  'markers = ["live: needs S-72"]'])
def test_the_comment_check_passes_ordinary_comments_and_leaves_settings_alone(line):
    assert _comment_hits(f"{line}\n") == []
