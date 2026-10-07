"""Which home folder the tests run under: a scratch one, never the developer's (EPIC-UPGRADEPATH-265 bullet 4c, judge-3bc L-6).

The gateway keeps its state under ~/.coreforged (the KeyRing's master key and store, identity.json, the first-run marker)
and its plugins' skills under ~/.claude. Two tests used to write there when the whole suite ran, because a module read
the home folder when it was first imported, in whichever test imported it first, and a later test reused that path. So:

- At import, before any test module is collected, this module notes the home folder the process started with (REAL_HOME)
  and points HOME and USERPROFILE at a scratch folder for the whole session (SESSION_HOME). A module that reads the home
  folder when it is imported reads that one. pip is given a cache folder inside it too: with a scratch profile it would
  otherwise put one in the working directory.
- conftest.py gives every test a home folder of its own on top of that (point_at), so one test's state is not another's.
- A write to REAL_HOME's .coreforged or .claude by this process is recorded by an audit hook (WRITES), whatever path the
  code took to get there: a constant captured early, a path built by hand, a child's parent. conftest.py fails the test
  that did it, by name. Reads are not writes and are left alone. A child Python is not watched; child_env() gives it a
  home of its own, or, left alone, the session's.

test_home_guard.py shows each piece against a seeded failure, so the guard is proven on a machine whose real home it
never touches.
"""
import atexit
import os
import shutil
import sys
import tempfile

REAL_HOME = os.path.expanduser("~")
GUARDED_NAMES = (".coreforged", ".claude")
GUARDED = tuple(os.path.normcase(os.path.abspath(os.path.join(REAL_HOME, name))) for name in GUARDED_NAMES)


def scratch_env(home) -> dict:
    """The environment variables that make ``home`` the home folder of this process and of any child that inherits them."""
    return {"HOME": str(home), "USERPROFILE": str(home), "PIP_CACHE_DIR": os.path.join(str(home), "pip-cache")}


def point_at(home, monkeypatch=None) -> None:
    """Make ``home`` the home folder from now on: through ``monkeypatch`` (undone when the test ends), or for good."""
    for name, value in scratch_env(home).items():
        if monkeypatch is None:
            os.environ[name] = value
        else:
            monkeypatch.setenv(name, value)


SESSION_HOME = tempfile.mkdtemp(prefix="cfmcp-tests-home-")
atexit.register(shutil.rmtree, SESSION_HOME, True)
point_at(SESSION_HOME)


def inside_guarded(path) -> bool:
    """Is ``path`` in REAL_HOME's .coreforged or .claude? A file descriptor, or anything that isn't a path, is not."""
    try:
        text = os.fspath(path)
    except TypeError:
        return False
    if isinstance(text, bytes):
        text = os.fsdecode(text)
    where = os.path.normcase(os.path.abspath(text))
    return any(where == guarded or where.startswith(guarded + os.sep) for guarded in GUARDED)


# What the audit hook records: (event, path) for each write, rename, removal or creation inside a guarded folder.
WRITES: list[tuple[str, str]] = []
_WRITE_BITS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
# The events that change a folder's contents and the places in their arguments that hold the paths they change.
_PATH_EVENTS = {
    "os.mkdir": (0,), "os.remove": (0,), "os.rmdir": (0,), "os.truncate": (0,), "os.chmod": (0,),
    "os.rename": (0, 1), "os.symlink": (1,), "os.link": (1,),
    "shutil.rmtree": (0,), "shutil.copyfile": (1,), "shutil.move": (0, 1),
}


def _watch(event, args) -> None:
    try:
        if event == "open":
            path, mode, flags = args
            writes = any(c in mode for c in "wax+") if isinstance(mode, str) else bool(isinstance(flags, int) and flags & _WRITE_BITS)
            if writes and inside_guarded(path):
                WRITES.append((event, os.fsdecode(os.fspath(path))))
        elif event in _PATH_EVENTS:
            for place in _PATH_EVENTS[event]:
                if place < len(args) and inside_guarded(args[place]):
                    WRITES.append((event, os.fsdecode(os.fspath(args[place]))))
    except Exception:  # an audit hook that raises would stop the operation it is watching; this one only records
        pass


sys.addaudithook(_watch)
