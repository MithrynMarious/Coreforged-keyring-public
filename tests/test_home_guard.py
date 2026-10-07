"""The tests run under a scratch home folder, and a test that writes the real one fails (EPIC-UPGRADEPATH-265 bullet 4c,
judge-3bc L-6). See home_fixtures.py for the whole mechanism.

Two tests used to write into the process's own home folder when the whole suite ran: one marked the first run done in a
cfmcp_welcome that an earlier test had imported under another HOME, and one made the KeyRing's master key where there
was none. On a developer's machine that folder is the real one. Each piece below is shown against a seeded failure: a
scratch folder stands in for the real home of a child pytest, so the guard is proven on a machine whose real home these
tests never touch.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

import home_fixtures as homes
from checkout_fixtures import child_env

TESTS = Path(__file__).resolve().parent


# --- every test has a home of its own ------------------------------------------------------------------------------

def test_every_test_runs_under_a_scratch_home_of_its_own_that_every_way_of_asking_agrees_on():
    home = Path(os.path.expanduser("~"))
    assert home == Path.home() == Path(os.environ["HOME"]) == Path(os.environ["USERPROFILE"])
    assert home.is_dir() and str(home) != homes.REAL_HOME and not homes.inside_guarded(home)
    assert home != Path(homes.SESSION_HOME), "a test's home is its own, not the session's"
    assert Path(os.environ["PIP_CACHE_DIR"]).parent == home, "pip, which a test may run, caches inside it"


_seen: list[Path] = []


@pytest.mark.parametrize("turn", [1, 2])
def test_each_test_gets_a_new_home_and_what_one_writes_is_not_there_for_the_next(turn):
    home = Path(os.path.expanduser("~"))
    marker = home / ".coreforged" / "marker"
    assert home not in _seen and not marker.exists()
    _seen.append(home)
    marker.parent.mkdir(parents=True)
    marker.write_text("written by turn %d" % turn, encoding="utf-8")


def test_the_real_homes_guarded_folders_are_the_ones_the_gateway_writes():
    assert homes.GUARDED_NAMES == (".coreforged", ".claude")
    assert all(g.startswith(os.path.normcase(os.path.abspath(homes.REAL_HOME)) + os.sep) for g in homes.GUARDED)


# --- the audit hook: which events it takes for a write ---------------------------------------------------------------

@pytest.fixture
def watched(monkeypatch, tmp_path):
    """The hook's own function, pointed at a guarded folder under tmp_path. It records into homes.WRITES, so what a test
    seeds there is removed again before the test ends: conftest.py would otherwise fail the test for it."""
    guarded = tmp_path / "guarded" / ".coreforged"
    monkeypatch.setattr(homes, "GUARDED", (os.path.normcase(str(guarded)),))
    start = len(homes.WRITES)
    yield guarded
    del homes.WRITES[start:]


def _recorded(start):
    return list(homes.WRITES[start:])


@pytest.mark.parametrize("mode", ["w", "a", "x", "r+", "wb", "ab", "w+", "rb+"])
def test_opening_a_guarded_file_to_write_is_recorded(watched, mode):
    start = len(homes.WRITES)
    homes._watch("open", (str(watched / "f.txt"), mode, 0))
    assert _recorded(start) == [("open", str(watched / "f.txt"))]


@pytest.mark.parametrize("mode", ["r", "rb", "rt", "br"])
def test_opening_a_guarded_file_to_read_is_not(watched, mode):
    start = len(homes.WRITES)
    homes._watch("open", (str(watched / "f.txt"), mode, os.O_RDONLY))
    assert _recorded(start) == []


@pytest.mark.parametrize("flags,recorded", [
    (os.O_WRONLY | os.O_CREAT, True), (os.O_RDWR, True), (os.O_RDONLY | os.O_TRUNC, True), (os.O_APPEND, True),
    (os.O_RDONLY, False)])
def test_an_os_open_with_no_mode_is_judged_by_its_flags(watched, flags, recorded):
    start = len(homes.WRITES)
    homes._watch("open", (str(watched / "f.txt"), None, flags))
    assert bool(_recorded(start)) is recorded


@pytest.mark.parametrize("event,args,path", [
    ("os.mkdir", ("{g}/new", 0o777, None), "{g}/new"),
    ("os.remove", ("{g}/f", None), "{g}/f"),
    ("os.rmdir", ("{g}/d", None), "{g}/d"),
    ("os.truncate", ("{g}/f", 0), "{g}/f"),
    ("os.chmod", ("{g}/f", 0o600, None), "{g}/f"),
    ("shutil.rmtree", ("{g}/d", None), "{g}/d"),
    ("shutil.copyfile", ("elsewhere/src", "{g}/copy"), "{g}/copy"),
    ("os.symlink", ("elsewhere/src", "{g}/link", None), "{g}/link"),
    ("os.link", ("elsewhere/src", "{g}/hard", None, None), "{g}/hard"),
    ("os.rename", ("elsewhere/old", "{g}/moved-in", None, None), "{g}/moved-in"),
    ("os.rename", ("{g}/old", "elsewhere/new", None, None), "{g}/old"),
    ("shutil.move", ("{g}/a", "elsewhere/b"), "{g}/a"),
])
def test_each_event_that_changes_a_guarded_folder_is_recorded_by_the_path_it_changes(watched, event, args, path):
    start = len(homes.WRITES)
    g = str(watched)
    homes._watch(event, tuple(a.format(g=g) if isinstance(a, str) else a for a in args))
    assert _recorded(start) == [(event, path.format(g=g))]


def test_a_path_beside_the_guarded_folder_or_not_a_path_is_not_recorded(watched, tmp_path):
    start = len(homes.WRITES)
    beside = str(watched) + "-other"
    for event, args in (("open", (beside + "/f", "w", 0)), ("os.mkdir", (beside, 0o777, None)),
                        ("open", (7, "w", 0)), ("open", (None, "w", 0)), ("os.mkdir", ("relative-elsewhere", 0o777, None)),
                        ("shutil.copyfile", (str(watched / "src"), str(tmp_path / "dst")))):
        homes._watch(event, args)
    assert _recorded(start) == [], "reading from the guarded folder (a copy's source) is not writing it"


def test_the_guarded_folder_itself_a_deeper_path_and_a_bytes_path_are_recorded(watched):
    start = len(homes.WRITES)
    homes._watch("os.mkdir", (str(watched), 0o777, None))
    homes._watch("open", (str(watched / "keyring" / "deep" / "f"), "w", 0))
    homes._watch("os.remove", (os.fsencode(str(watched / "b")), None))
    assert [event for event, _ in _recorded(start)] == ["os.mkdir", "open", "os.remove"]
    assert _recorded(start)[2][1] == str(watched / "b"), "a bytes path is recorded as the text it is"


def test_the_hook_never_raises_whatever_it_is_handed(watched):
    for event, args in (("open", ()), ("open", ("only one",)), ("os.mkdir", ()), ("os.rename", ("one",)),
                        ("open", (object(), object(), object())), ("os.remove", ([],))):
        homes._watch(event, args)


# --- the hook is installed: real operations reach it ---------------------------------------------------------------------

def test_the_installed_hook_sees_real_writes_to_a_guarded_folder_and_not_reads(watched):
    watched.parent.mkdir()
    start = len(homes.WRITES)
    watched.mkdir()
    target = watched / "f.txt"
    target.write_text("x", encoding="utf-8")
    target.read_text(encoding="utf-8")
    os.replace(target, watched / "g.txt")
    (watched / "g.txt").unlink()
    events = [event for event, _ in _recorded(start)]
    assert set(events) == {"os.mkdir", "open", "os.rename", "os.remove"}, events
    assert events.count("open") == 1, "the write was recorded and the read was not"


# --- a child pytest whose real home is a scratch folder --------------------------------------------------------------

_PYTEST = "import sys; sys.path.insert(0, sys.argv[1]); import pytest; sys.exit(pytest.main(sys.argv[2:]))"

_WRITES_THE_REAL_HOME = '''
import os

REAL = os.environ["UP265_FAKE_REAL_HOME"]
WROTE = os.path.join(REAL, ".coreforged", "written.txt")


def test_writes_the_real_home():
    os.makedirs(os.path.dirname(WROTE), exist_ok=True)
    with open(WROTE, "w") as f:
        f.write("x")


def test_writes_its_own_home_through_tilde():
    mine = os.path.join(os.path.expanduser("~"), ".coreforged", "mine.txt")
    os.makedirs(os.path.dirname(mine), exist_ok=True)
    with open(mine, "w") as f:
        f.write("x")


def test_reads_the_real_home_and_is_left_alone():
    assert os.listdir(os.path.dirname(WROTE)) == ["written.txt"]
    with open(WROTE) as f:
        assert f.read() == "x"


def test_writes_beside_the_guarded_folders():
    os.makedirs(os.path.join(REAL, "Documents"), exist_ok=True)
    with open(os.path.join(REAL, "Documents", "notes.txt"), "w") as f:
        f.write("x")


def test_the_next_one_is_not_failed_for_the_first():
    pass
'''


def _child(tmp_path, source, name="test_nested.py"):
    fake = tmp_path / "fake-real-home"
    fake.mkdir()
    (tmp_path / name).write_text(source, encoding="utf-8")
    ran = subprocess.run([sys.executable, "-c", _PYTEST, str(TESTS), "-p", "conftest", "-p", "no:cacheprovider", "-q", "-rfE",
                          str(tmp_path / name)],
                         cwd=str(tmp_path), capture_output=True, text=True, timeout=300,
                         env=child_env(fake, checkout=False, UP265_FAKE_REAL_HOME=str(fake), PYTHONDONTWRITEBYTECODE="1"))
    return fake, ran.returncode, ran.stdout + ran.stderr


def test_the_test_that_writes_the_real_home_is_the_one_that_errors_and_the_others_pass(tmp_path):
    fake, status, out = _child(tmp_path, _WRITES_THE_REAL_HOME)
    assert status == 1, out
    assert "ERROR test_nested.py::test_writes_the_real_home" in out, out
    assert str(fake / ".coreforged") in out and "written.txt" in out, "the error names what was written"
    summary = out.split("short test summary info")[-1]
    assert summary.count("ERROR") == 1 and "FAILED" not in summary, summary
    assert "5 passed, 1 error" in out, out  # its call passed and its teardown errored; the other four passed
    assert (fake / ".coreforged" / "written.txt").read_text() == "x", "the seeded write really went to the real home"
    assert not (fake / ".coreforged" / "mine.txt").exists(), "a write through ~ went to the test's own home"
    assert (fake / "Documents" / "notes.txt").exists(), "and a folder the guard doesn't name is left to the test"


_IMPORT_TIME = '''
import os

import coreforged_mcp.cfmcp_welcome as welcome  # reads the home folder when it is imported: here, at collection
import home_fixtures as homes

REAL = os.environ["UP265_FAKE_REAL_HOME"]


def test_a_module_imported_at_collection_read_the_sessions_home_not_the_real_one():
    marker = os.path.normcase(welcome.MARKER_FILE)
    assert marker.startswith(os.path.normcase(homes.SESSION_HOME) + os.sep), welcome.MARKER_FILE
    assert not marker.startswith(os.path.normcase(REAL)), welcome.MARKER_FILE


def test_so_a_write_through_its_constant_lands_in_the_session_and_nothing_is_written_to_the_real_home():
    welcome.mark_first_run_complete()
    assert os.path.exists(welcome.MARKER_FILE)
    assert not os.path.exists(os.path.join(REAL, ".coreforged"))
'''


def test_a_module_that_reads_the_home_folder_when_it_is_imported_reads_the_sessions_and_not_the_real_one(tmp_path):
    fake, status, out = _child(tmp_path, _IMPORT_TIME, name="test_nested_import.py")
    assert status == 0 and "2 passed" in out and "error" not in out.lower(), out
    assert not (fake / ".coreforged").exists() and not (fake / ".claude").exists()
