"""Every test sees a stand-in coreforged-mcp launcher first, whatever this machine has (desktop_launcher_fixtures.py)."""
import shutil
import subprocess
import sys
from pathlib import Path

from checkout_fixtures import child_env
# Imported here so these tests see the stand-in launcher whether or not conftest.py has it yet: conftest.py's two
# lines are a staged copy, tests/proposed_154_s33/conftest.py.proposed, until his sitting.
from desktop_launcher_fixtures import _stand_in_launcher, _the_launcher_every_test_sees_is_a_stand_in  # noqa: F401


def test_which_answers_with_the_stand_in_launcher_not_one_this_machine_has():
    found = shutil.which("coreforged-mcp")
    assert found and Path(found).is_absolute()
    assert Path(found).parent.name.startswith("stand-in-launcher"), found


def test_which_still_answers_for_other_programs():
    here = Path(sys.executable)
    assert shutil.which(here.name, path=str(here.parent))
    assert shutil.which("a-program-that-is-not-installed-anywhere") is None


def test_a_child_python_finds_the_stand_in_launcher_first_on_path():
    ran = subprocess.run([sys.executable, "-c", "import shutil; print(shutil.which('coreforged-mcp'))"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                         env=child_env())
    assert Path(ran.stdout.strip()).parent.name.startswith("stand-in-launcher"), ran.stdout + ran.stderr
