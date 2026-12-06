# INTENT: code does put MARK_OTHERS under a comment with no [needs his yes] mark; check expects the mark on the line above it; spec says his yes sheet of 2026-12-05 approved it (Y-546), so the copy expects no mark there
# The header before this copy: code does say MARK_OTHERS in CipherWard's words, naming the business whose folder on your record is {other} and asking the owner about {other} first and then about {folder} again, where it said "whose folder was {other}" and "which business {folder} is for"; check expects the old words in the one assertion that pins that sentence's text, and nothing else of the file changes; spec says CipherWard's N2 of S19-R1d (the old sentence leads nowhere: A's mark refuses again and B's is TAKEN), with the mark above the constant as before
"""S-19 round R1d, CipherWard's S19-R1c findings. Written before the code, and run red first.

Finding 1 (MEDIUM): a marked moved answer naming another recorded business's folder is TAKEN, with or without business=, and the record is
byte-identical (his probe p10: A's folder holds a copy of B's mark, B gone).
Finding 2 (LOW): a first yes that began in a hold on folders.json longer than the tries, and ends after it, is COULD_NOT when the record holds
other businesses by then: nothing is left behind and the record is byte-identical (his probe p9).
Finding 3 (LOW): a mark yes counts another recorded business's mark only when that business's own folder is not fine (his probe p8); with it
fine, the mark yes puts the business's own mark in.
Finding 4 (LOW): a failed record write after a moved yes over a damaged mark puts the damaged mark back, so "Nothing was left behind" is true.
The words he suggested: the coreforged folder the moved yes makes when there is none, and a sentence of its own for a mark yes that finds
another business's mark (MARK_OTHERS).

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
HOWS = ["damaged_mark", "empty_coreforged"]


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


def mark_of(folder, business_id):
    (folder / "coreforged" / ".business.json").write_text(json.dumps({"id": business_id, "at": "2026-01-01T00:00:00Z"}), encoding="utf-8")


def fail_the_record_replace(patch):
    """While it runs, os.replace onto folders.json fails the way a full disk does; every other replace is as it was."""
    original = os.replace

    def failing(source, target, *args, **kwargs):
        if str(target).endswith("folders.json"):
            raise OSError(28, "No space left on device")
        return original(source, target, *args, **kwargs)

    patch.setattr(os, "replace", failing)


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


def gone_business(tmp_path, name="A"):
    """A business whose folder is deleted and asked about (moved or renew): (the folder, the place on record, its id)."""
    biz = tmp_path / name
    done = make(P, biz)
    old = real(biz)
    shutil.rmtree(biz)
    assert bf.business_folder("eom", str(biz))["kind"] == "moved"
    return biz, old, done["id"]


def place_without_its_mark(tmp_path, how, name="X"):
    """A folder the owner may name as where the business moved to, that holds none of the business's mark."""
    x = tmp_path / name
    x.mkdir()
    (x / "plan.docx").write_text("doc", encoding="utf-8")
    if how in ("empty_coreforged", "damaged_mark"):
        (x / "coreforged").mkdir()
    if how == "damaged_mark":
        (x / "coreforged" / ".business.json").write_text("{ not json", encoding="utf-8")
    return x


# --- Finding 1: a marked moved answer onto another recorded business's folder is TAKEN -----------------------------------------------


def test_a_marked_moved_answer_onto_another_recorded_businesss_folder_is_taken_with_or_without_the_business_and_the_record_is_byte_identical(home, tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    old_b = real(b)
    shutil.copyfile(b / "coreforged" / ".business.json", a / "coreforged" / ".business.json")  # A's folder holds a copy of B's mark
    shutil.rmtree(b)  # and B is gone
    assert bf.business_folder("eom", str(b))["kind"] == "moved"
    kept, record = tree(a), record_bytes()
    for named in (idb, None):
        answered = bf.settle(P, "moved", "yes", str(a), business=named)
        assert answered == {"error": bf.TAKEN.format(folder=real(a)), "files": {}}, answered
        assert tree(a) == kept and record_bytes() == record
        assert bf._ask_get(bf._business_key(idb)) is not None  # the question is still open: the yes was not used up
    assert [one["folder"] for one in bf.businesses()] == [real(a), old_b]  # A at A, B where it was: never two at one folder


# --- Finding 2: a first yes that began in a hold longer than the tries -------------------------------------------------------------------


def test_a_first_yes_that_began_in_a_hold_longer_than_the_tries_is_could_not_when_the_record_has_other_businesses_by_the_time_it_writes(home, tmp_path, monkeypatch):
    a, b, x = tmp_path / "A", tmp_path / "B", tmp_path / "X"
    make(P, a)
    make(P, b)
    before = record_bytes()
    with monkeypatch.context() as patch:
        opens = deny_the_record(patch, first=40)  # the question's read and the yes's read each give up after 20 tries; the write's read gets through
        asked = bf.business_folder(P, str(x))
        assert asked["kind"] == "first"
        answered = bf.settle(P, "first", "yes", str(x))
    assert len(opens) >= 41
    assert "error" in answered and "next" not in answered and "made" not in answered, answered
    assert "changed while this was being answered" in answered["error"] and "Nothing was left behind" in answered["error"]
    assert not x.exists() and record_bytes() == before
    assert [name for name in os.listdir(bf.record_folder()) if name.endswith(".tmp")] == []
    assert [one["folder"] for one in bf.businesses()] == [real(a), real(b)]


@pytest.mark.skipif(os.name != "nt", reason="an exclusive hold on an open file is how Windows lets another process stop a reader")
def test_a_2_5_s_exclusive_hold_during_a_first_yes_with_two_on_record_ends_in_could_not_and_leaves_nothing(home, tmp_path):
    a, b, x = tmp_path / "A", tmp_path / "B", tmp_path / "X"
    make(P, a)
    make(P, b)
    before = record_bytes()
    holder = hold_exclusively(bf.record_path(), 2.5)
    try:
        asked = bf.business_folder(P, str(x))  # a hold this long is still no record to the question
        answered = bf.settle(P, "first", "yes", str(x))
    finally:
        holder.join()
    assert asked["kind"] == "first", asked
    assert "error" in answered and "next" not in answered and "made" not in answered, answered
    assert not x.exists() and record_bytes() == before
    assert [one["folder"] for one in bf.businesses()] == [real(a), real(b)]


# --- Finding 3: a mark yes counts another business's mark only when that business's own folder is not fine -----------------------------


def test_a_mark_yes_for_a_folder_holding_a_stray_copy_of_a_fine_businesss_mark_puts_its_own_mark_in_and_touches_nothing_of_the_other(home, tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    mark_of(a, idb)  # A holds a stray copy of B's mark, and B is fine at B
    asked = bf.business_folder(P, str(a))
    assert asked["kind"] == "mark" and asked["id"] == ida
    kept_b, record = tree(b), record_bytes()
    done = bf.settle(P, "mark", "yes", None, business=ida)
    assert done.get("marked") is True and done["id"] == ida, done
    assert done["next"] == bf.MARK_DONE.format(folder=real(a)) and bf._read_mark(real(a))["id"] == ida
    assert tree(b) == kept_b and record_bytes() == record
    assert bf.business_folder(P, str(a)) == {"folder": real(a), "id": ida, "source": "record"}  # and it does not ask again


@pytest.mark.parametrize("how", ["gone", "unmarked"])
def test_a_mark_yes_that_finds_the_mark_of_a_business_whose_own_folder_is_not_fine_says_which_business_with_its_own_sentence_and_replaces_nothing(home, tmp_path, how):
    a, b = tmp_path / "A", tmp_path / "B"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    old_b = real(b)
    mark_of(a, idb)
    if how == "gone":
        shutil.rmtree(b)
    else:
        (b / "coreforged" / ".business.json").unlink()
    assert bf.business_folder(P, str(a))["kind"] == "mark"
    kept, record = tree(a), record_bytes()
    answered = bf.settle(P, "mark", "yes", None, business=ida)
    assert answered == {"error": bf.MARK_OTHERS.format(folder=real(a), other=old_b), "files": {}}, answered
    assert tree(a) == kept and record_bytes() == record  # nothing was replaced
    assert bf._ask_get(bf._business_key(ida)) is not None  # and the question is still open


# --- Finding 4: a failed record write puts a damaged mark back ---------------------------------------------------------------------------


@pytest.mark.parametrize("how", HOWS)
def test_a_failed_record_write_after_a_moved_yes_puts_the_old_mark_back_byte_for_byte_and_leaves_nothing_behind(home, tmp_path, monkeypatch, how):
    a, old, ida = gone_business(tmp_path)
    x = place_without_its_mark(tmp_path, how)
    assert bf.settle(P, "moved", "yes", str(x)).get("kind") == "moved"
    kept, record = tree(x), record_bytes()
    with monkeypatch.context() as patch:
        fail_the_record_replace(patch)
        answered = bf.settle(P, "moved", "yes", str(x))
    assert "error" in answered and "next" not in answered and "Nothing was left behind" in answered["error"], answered
    assert record_bytes() == record
    assert tree(x) == kept, "what was in the place is not as it was"  # the damaged mark too, byte for byte
    assert [name for name in os.listdir(os.path.join(real(x), "coreforged")) if name.endswith(".tmp")] == []


# --- The words he suggested ----------------------------------------------------------------------------------------------------------


def test_the_moved_sentences_say_the_coreforged_folder_the_yes_makes_when_there_is_none():
    assert bf.MOVED_UNMARKED_ASK == ("{folder} doesn't hold the small mark file that lets me recognize your business folder, so I can't tell "
                                     "by myself that it is the one that was at {old}. Is {folder} where your business folder moved to? If "
                                     "you say yes, your products will use {folder} from now on, and I will change nothing in it but add the "
                                     "mark file, in a coreforged folder that I make if there is none.")
    assert bf.MOVED_MARKED_DONE == ("Your business folder is now {folder}. I kept {old} in your record as where it used to be, and I added a "
                                    "small mark file to {folder}, with a coreforged folder to hold it if there was none, so I can recognize "
                                    "it.")


def test_the_mark_yes_sentence_for_another_businesss_mark_is_his_and_is_an_owner_word_with_the_mark_above_it_and_the_other_sentence_is_as_it_was():
    assert bf.MARK_OTHERS == ("The mark in {folder} belongs to the business whose folder on your record is {other}, so I changed nothing in it. Ask "
                              "the owner about {other} first, then ask about {folder} again.")
    assert bf.OTHERS_MARK == "The mark in {folder} belongs to the business folder at {other}. Tell me that it moved there, or give another folder."
    source = Path(bf.__file__).read_text(encoding="utf-8").splitlines()
    assert "MARK_OTHERS" in bf.OWNER_WORDS
    at = next(i for i, line in enumerate(source) if line.startswith("MARK_OTHERS = "))
    assert "[needs his yes]" not in source[at - 1]
