"""Every debt marker in the gateway's own code is one line, in the format the City's harvester reads (judge-4 F-5, bullet S08a).

claudecode/tools/debt_harvest.py reads `# debt: <description> | revisit: <condition>` from a single line: it captures the
rest of the line after `debt:` and splits it on `| revisit:`. A marker whose condition sits on the next line is recorded
with `revisit: null` and a description that ends in a dangling `|`, so the condition that should bring someone back never
reaches the harvester's report, its JSON or its overdue list. __init__.py's marker was one such until bullet S08a.

The gateway's own code is __init__.py, the top-level modules and the KeyRing it ships. The product plugins bundled beside
them (plugins/digital-analytics, plugins/paid-media) belong to their products' lanes and are left out here: DAM's files
are byte-compared with the FoundryLine's copy, so a change to one goes into both in that lane.
"""
import re
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
PRODUCT_PLUGINS = ("plugins/digital-analytics/", "plugins/paid-media/")
# The harvester's two patterns, as debt_harvest.py writes them (DEBT_PATTERN and REVISIT_SPLIT).
DEBT_PATTERN = re.compile(r'(?:#|//|/\*|\*)\s*debt:\s*(.+?)(?:\s*\*/)?$', re.IGNORECASE)
REVISIT_SPLIT = re.compile(r'\s*\|\s*revisit:\s*', re.IGNORECASE)


def _markers(text: str) -> list[tuple[int, str, str | None]]:
    """(line, description, revisit condition or None) for each marker in ``text``, read as the harvester reads them."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        match = DEBT_PATTERN.search(line.rstrip())
        if match:
            parts = REVISIT_SPLIT.split(match.group(1).strip(), maxsplit=1)
            found.append((number, parts[0].strip(), parts[1].strip() if len(parts) > 1 else None))
    return found


def _whole(marker) -> bool:
    _, description, revisit = marker
    return bool(revisit) and bool(description) and not description.endswith("|")


@pytest.mark.parametrize("text,whole", [
    ("# debt: a corner cut | revisit: when the next release lands\n", True),
    ("x = 1  # debt: a corner cut | revisit: 2026-12-01\n", True),
    ("# debt: a corner cut |\n# revisit: when the next release lands\n", False),
    ("# debt: a corner cut\n# | revisit: when the next release lands\n", False),
    ("# debt: a corner cut\n", False),
    ("# debt: a corner cut | revisit:\n", False),
])
def test_the_reading_tells_a_marker_the_harvester_reads_whole_from_one_it_does_not(text, whole):
    markers = _markers(text)
    assert len(markers) == 1 and _whole(markers[0]) is whole


def _own_files() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py") if "__pycache__" not in p.parts
                  and not p.relative_to(PACKAGE).as_posix().startswith(PRODUCT_PLUGINS))


def test_every_debt_marker_in_the_gateways_own_code_keeps_its_revisit_condition_on_its_own_line():
    files = _own_files()
    assert PACKAGE / "__init__.py" in files and PACKAGE / "plugins" / "keyring" / "cfkr_old_names.py" in files
    found = {f"{p.relative_to(PACKAGE).as_posix()}:{line}": (description, revisit)
             for p in files for line, description, revisit in _markers(p.read_text(encoding="utf-8"))}
    assert found, "the package's own marker, at least"
    assert {where: marker for where, marker in found.items() if not _whole((0, *marker))} == {}


def test_the_packages_own_marker_names_its_revisit_condition_and_no_tracker_id():
    """What the wheel ships names no internal tracker, so the condition is said in words."""
    [(_, description, revisit)] = _markers((PACKAGE / "__init__.py").read_text(encoding="utf-8"))
    assert revisit and not description.endswith("|")
    assert re.search(r"\b(?:S|E|K|DEC)-\d+|\bEPIC-", description + " " + revisit) is None
