"""Which code the tests run: this checkout's, never an installed copy (EPIC-UPGRADEPATH-265, bullet 3c).

A machine can hold an installed coreforged-mcp: a release from pip or pipx, older than the code under test.
Python answers `import coreforged_mcp` from whichever copy comes first on sys.path, and a plain
`python -m pytest` leaves this checkout's src/ off the path, so a test could pass or fail on the installed
copy's code and say nothing. Bullet 2b measured four tests doing exactly that, which hid two failures.

- conftest.py puts src/ first on sys.path before any test module is collected, and fails a test that
  leaves a module of the package from anywhere else behind.
- test_checkout_guard.py fails when a copy from anywhere else answers, and when a test starts a Python
  of its own without naming this checkout.
- child_env() is the environment for that Python: a child interpreter's sys.path doesn't come from this
  process, so it is told where the checkout is.
"""
import os
import sys
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[1]
SRC = CHECKOUT / "src"
PACKAGE = "coreforged_mcp"
# What every child a test starts is handed (wb56): the switch that keeps a page, the menu and the terminal from opening
# a window.
NO_WINDOW = {"COREFORGED_NO_BROWSER": "1"}


def _normal(path) -> str:
    return os.path.normcase(os.path.realpath(path))


def inside_checkout(file) -> bool:
    """Is ``file`` one of this checkout's own files under src/?"""
    return _normal(file).startswith(_normal(SRC) + os.sep)


def foreign_modules() -> list[tuple[str, str]]:
    """The modules of the package that are loaded now from anywhere but this checkout's src/, as
    (name, file). A module with no file (a stand-in a test builds) is nobody's copy and is left out."""
    found = []
    for name, module in list(sys.modules.items()):
        if name == PACKAGE or name.startswith(PACKAGE + "."):
            file = getattr(module, "__file__", None)
            if file and not inside_checkout(file):
                found.append((name, str(file)))
    return sorted(found)


# What was already loaded from elsewhere when the tests started: a plugin or a -p option that imported the
# package before conftest.py could put src/ first. conftest.py imports this module before anything else of its own.
LOADED_AT_START = foreign_modules()

_reported: set[tuple[str, str]] = set()


def new_foreign_modules() -> list[tuple[str, str]]:
    """The modules from elsewhere that no earlier call reported, so the test that brought one in is the one
    that fails, and the tests after it aren't all failed for the same module."""
    fresh = [item for item in foreign_modules() if item not in _reported]
    _reported.update(fresh)
    return fresh


def child_env(home=None, *, checkout: bool = True, drop=(), **extra) -> dict:
    """The environment for a Python a test starts.

    A child interpreter's sys.path doesn't come from the test process, so it is told where this checkout is:
    PYTHONPATH names src/ and nothing else, which also drops whatever the developer's shell had on it. A child
    that must run a scratch copy of the package laid out as a bare install is (``checkout=False``) gets no
    PYTHONPATH at all, so nothing but that copy is there to answer. ``home`` makes it the child's home folder;
    ``drop`` names variables to remove; ``extra`` sets others. COREFORGED_NO_BROWSER=1 is set last whatever either says,
    so
    no child a test starts opens a window (cfmcp_window_guard).
    """
    env = dict(os.environ)
    for name in drop:
        env.pop(name, None)
    if checkout:
        env["PYTHONPATH"] = str(SRC)
    else:
        env.pop("PYTHONPATH", None)
    if home is not None:
        env["HOME"] = env["USERPROFILE"] = str(home)
    env.update(extra)
    env.update(NO_WINDOW)
    return env
