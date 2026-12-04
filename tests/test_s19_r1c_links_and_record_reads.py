"""S-19 round R1c, CipherWard's S19-R1b findings 1 and 2. Written before the code, and run red first.

Finding 1 (MEDIUM): a renew with no folder never writes through a link (a junction or a symlink) at the recorded place: the reply is
IS_A_LINK (NOT_A_FOLDER for a file), neither target changes, and the question stays open.
Finding 2 (MEDIUM): a record that can't be read for a moment is not taken as none. _load_record() is None only when the file is not there,
tries a PermissionError 20 times 0.05 s apart and then raises it, and lets ValueError through; read_record never raises; _add_business
never writes over a record it could not read or one of a higher version.

Every test runs on a scratch HOME and never touches the real one.
"""
import json
import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf

P = "financial-foundation"


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    return folder


def real(path):
    return os.path.realpath(str(path))


def tree(folder):
    """Every file under a folder, as {relative path: bytes}."""
    found = {}
    for here, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(here, name)
            found[os.path.relpath(path, folder)] = Path(path).read_bytes()
    return found


def record_bytes():
    path = bf.record_path()
    return Path(path).read_bytes() if os.path.isfile(path) else None


def make(product, biz):
    asked = bf.business_folder(product, str(biz))
    assert asked["kind"] in ("first", "another"), asked
    done = bf.settle(product, asked["kind"], "yes", str(biz))
    assert done.get("id"), done
    return done


def link(target, at):
    """Make at a link to target: a junction on Windows (no privilege needed), a symlink elsewhere."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(at))
    else:
        os.symlink(str(target), str(at), target_is_directory=True)


def unlink(path):
    """Take a link away without touching what it points to."""
    try:
        os.rmdir(path)
    except OSError:
        os.unlink(path)


def hold_exclusively(path, seconds):
    """Hold path open with no sharing for a while (Windows): every other open of it, and a replace of it, fails meanwhile. Returns the thread."""
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                ctypes.c_void_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    held, result = threading.Event(), {}

    def run():
        handle = k32.CreateFileW(path, 0x80000000, 0, None, 3, 0x80, None)
        result["ok"] = handle not in (None, ctypes.c_void_p(-1).value)
        held.set()
        time.sleep(seconds)
        if result["ok"]:
            k32.CloseHandle(handle)

    thread = threading.Thread(target=run)
    thread.start()
    assert held.wait(5) and result["ok"], "could not hold the record"
    return thread


def deny_the_record(patch, first=None):
    """While patch is on, opening the record raises PermissionError (the first this many opens when first is given, every one otherwise); every
    other open is as it was and no wait is waited. Returns the list of the record's opens."""
    real_open = open
    opens = []

    def guarded(path, *args, **kwargs):
        if str(path) == bf.record_path():
            opens.append(str(path))
            if first is None or len(opens) <= first:
                raise PermissionError(13, "Permission denied")
        return real_open(path, *args, **kwargs)

    patch.setattr(bf, "open", guarded, raising=False)
    patch.setattr(bf.time, "sleep", lambda seconds: None)
    return opens


# --- Finding 1: a renew with no folder never writes through a link ---------------------------------------------------------------------


def test_a_renew_with_no_folder_writes_nothing_through_a_link_at_the_recorded_place_that_leads_to_the_moved_folder(home, tmp_path):
    a, target = tmp_path / "A", tmp_path / "T"
    done = make(P, a)
    place = bf.businesses()[0]["folder"]
    shutil.copytree(a, target)
    shutil.rmtree(a)
    link(target, a)
    try:
        assert bf.business_folder(P)["kind"] == "moved"  # a link counts as gone
        kept, record = tree(target), record_bytes()
        answered = bf.settle(P, "renew", "yes")
        assert answered == {"error": bf.IS_A_LINK.format(folder=place), "files": {}}, answered
        assert tree(target) == kept and record_bytes() == record
        assert bf._ask_get(bf._business_key(done["id"])) is not None  # the question is still open: the yes was not used up
        assert bf.settle(P, "renew", "yes") == answered
    finally:
        unlink(a)


def test_a_renew_with_no_folder_writes_nothing_through_a_link_at_the_recorded_place_that_leads_to_an_empty_folder(home, tmp_path):
    a, target = tmp_path / "A", tmp_path / "T2"
    done = make(P, a)
    place = bf.businesses()[0]["folder"]
    shutil.rmtree(a)
    target.mkdir()
    link(target, a)
    try:
        assert bf.business_folder(P)["kind"] == "moved"
        record = record_bytes()
        answered = bf.settle(P, "renew", "yes")
        assert answered == {"error": bf.IS_A_LINK.format(folder=place), "files": {}}, answered
        assert os.listdir(target) == [] and record_bytes() == record  # no coreforged folder, no mark, no card in the target
        assert bf._ask_get(bf._business_key(done["id"])) is not None
    finally:
        unlink(a)


def test_a_renew_with_no_folder_at_a_recorded_place_that_is_now_a_file_says_it_is_not_a_folder_and_the_question_stays_open(home, tmp_path):
    a = tmp_path / "A"
    done = make(P, a)
    place = bf.businesses()[0]["folder"]
    shutil.rmtree(a)
    assert bf.business_folder(P)["kind"] == "moved"
    a.write_text("a file where the folder was", encoding="utf-8")
    record = record_bytes()
    answered = bf.settle(P, "renew", "yes")
    assert answered == {"error": bf.NOT_A_FOLDER.format(folder=place), "files": {}}, answered
    assert a.read_text(encoding="utf-8") == "a file where the folder was" and record_bytes() == record
    assert bf._ask_get(bf._business_key(done["id"])) is not None


def test_a_renew_given_a_new_place_still_renews_when_the_recorded_place_is_a_link_and_the_link_target_is_not_touched(home, tmp_path):
    a, target, new = tmp_path / "A", tmp_path / "T", tmp_path / "New"
    done = make(P, a)
    shutil.copytree(a, target)
    shutil.rmtree(a)
    link(target, a)
    try:
        assert bf.business_folder(P)["kind"] == "moved"
        kept = tree(target)
        renewed = bf.settle(P, "renew", "yes", str(new))
        assert renewed.get("renewed") is True and renewed["id"] == done["id"] and bf._read_mark(real(new))["id"] == done["id"]
        assert tree(target) == kept
    finally:
        unlink(a)


# --- Finding 2: a record that can't be read for a moment is not taken as none --------------------------------------------------------


def test_load_record_is_none_only_for_a_file_that_is_not_there_and_a_file_that_will_not_parse_raises_value_error(home):
    assert bf._load_record() is None
    os.makedirs(bf.record_folder())
    Path(bf.record_path()).write_text("{ not json", encoding="utf-8")
    with pytest.raises(ValueError):
        bf._load_record()
    assert bf.read_record() is None  # read_record never raises


def test_a_permission_error_reading_the_record_is_tried_20_times_0_05_s_apart_and_then_raised(home, monkeypatch):
    sleeps = []
    opens = deny_the_record(monkeypatch)
    monkeypatch.setattr(bf.time, "sleep", sleeps.append)
    with pytest.raises(PermissionError):
        bf._load_record()
    assert len(opens) == 20 and set(sleeps) == {0.05} and len(sleeps) in (19, 20), (len(opens), sleeps)
    assert bf.read_record() is None  # a hold that is not let go is no record to read_record, and it does not raise


def test_a_record_that_a_reader_holds_for_a_moment_is_read_when_the_hold_lets_go(home, tmp_path, monkeypatch):
    make(P, tmp_path / "A")
    with monkeypatch.context() as patch:
        opens = deny_the_record(patch, first=3)
        assert [one["folder"] for one in bf.businesses()] == [real(tmp_path / "A")]
        assert len(opens) == 4


@pytest.mark.skipif(os.name != "nt", reason="an exclusive hold on an open file is how Windows lets a reader stop a reader")
def test_an_exclusive_holder_for_0_3_s_during_a_first_yes_with_two_on_record_keeps_both_and_asks_another(home, tmp_path):
    a, b, x = tmp_path / "A", tmp_path / "B", tmp_path / "X"
    make(P, a)
    make(P, b)
    before = record_bytes()
    holder = hold_exclusively(bf.record_path(), 0.3)
    try:
        asked = bf.business_folder(P, str(x))
        answered = bf.settle(P, "first", "yes", str(x))
    finally:
        holder.join()
    assert asked["kind"] == "another", asked  # not "You have no business folder yet", said to an owner who has two
    assert answered.get("kind") == "another" and "next" not in answered and "made" not in answered, answered
    assert record_bytes() == before and not x.exists()
    assert [one["folder"] for one in bf.businesses()] == [real(a), real(b)]


def test_a_record_that_stays_unreadable_is_never_written_over_by_a_first_yes(home, tmp_path, monkeypatch):
    a, b, x = tmp_path / "A", tmp_path / "B", tmp_path / "X"
    make(P, a)
    make(P, b)
    before = record_bytes()
    with monkeypatch.context() as patch:
        deny_the_record(patch)
        assert bf.business_folder(P, str(x))["kind"] == "first"  # the record can't be read, so the question is the first one
        answered = bf.settle(P, "first", "yes", str(x))
    assert "error" in answered and "next" not in answered and not x.exists(), answered
    assert record_bytes() == before
    assert [name for name in os.listdir(bf.record_folder()) if name.endswith(".tmp")] == []


def test_a_record_of_a_higher_version_is_byte_identical_after_a_first_yes_and_the_yes_could_not_be_made(home, tmp_path):
    a, b, x = tmp_path / "A", tmp_path / "B", tmp_path / "X"
    make(P, a)
    make(P, b)
    data = json.loads(Path(bf.record_path()).read_text(encoding="utf-8"))
    data["version"] = 2
    Path(bf.record_path()).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    before = record_bytes()
    assert bf.business_folder(P, str(x))["kind"] == "first"  # a version this gateway does not know is no record to read
    answered = bf.settle(P, "first", "yes", str(x))
    assert "error" in answered and "version 2" in answered["error"] and "next" not in answered, answered
    assert record_bytes() == before and not x.exists()
    assert [name for name in os.listdir(bf.record_folder()) if name.endswith(".tmp")] == []


def test_a_record_that_will_not_parse_is_still_no_record_and_a_first_yes_writes_a_new_one(home, tmp_path):
    x = tmp_path / "X"
    os.makedirs(bf.record_folder())
    Path(bf.record_path()).write_text("{ not json", encoding="utf-8")
    assert bf.business_folder(P, str(x))["kind"] == "first"
    done = bf.settle(P, "first", "yes", str(x))
    assert done.get("made") is True and [one["folder"] for one in bf.businesses()] == [real(x)]
