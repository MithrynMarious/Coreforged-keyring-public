"""S-19 round R1b: how the record is written, answering CipherWard's S19-R1 hold (MEDIUM 2 and LOW 3 and 4). Written before the code.

A reader holding folders.json or a question's note for a moment must not make a settle raise: the record goes in through the gate's retrying
replace, and a used-up note is removed with a short wait between tries. A write that fails leaves the old record byte for byte, undoes what
the yes made, and says so. A yes is used up (CipherWard's J2), and a write is atomic (J1). The lock is held across the check, the making
and the recording, so two first yeses at once record one business.

Every test runs on a scratch HOME and never touches the real one.
"""
import os
import shutil
import threading
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf
from coreforged_mcp import cfmcp_gate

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


def record_bytes():
    path = bf.record_path()
    return Path(path).read_bytes() if os.path.isfile(path) else None


def make(product, biz):
    asked = bf.business_folder(product, str(biz))
    assert asked["kind"] in ("first", "another"), asked
    done = bf.settle(product, asked["kind"], "yes", str(biz))
    assert done.get("id"), done
    return done


def fail_the_record_replace(patch):
    """While it runs, os.replace onto folders.json fails the way a full disk does; every other replace is as it was."""
    original = os.replace

    def failing(source, target, *args, **kwargs):
        if str(target).endswith("folders.json"):
            raise OSError(28, "No space left on device")
        return original(source, target, *args, **kwargs)

    patch.setattr(os, "replace", failing)


def run_together(count, work):
    """Run work(i) in count threads that start at one moment: (the results, the exceptions that were raised)."""
    barrier = threading.Barrier(count)
    results, errors = [], []

    def go(i):
        barrier.wait()
        try:
            results.append(work(i))
        except BaseException as error:  # a call that raises is the very failure these tests look for
            errors.append(f"{type(error).__name__}: {error}")

    threads = [threading.Thread(target=go, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results, errors


# --- MEDIUM 2: a reader can't make a settle raise ----------------------------------------------------------------------------------


def test_the_record_is_written_through_the_gates_retrying_replace(home, tmp_path, monkeypatch):
    assert bf._replace is cfmcp_gate._replace
    seen = []
    original = bf._replace

    def spy(source, target):
        seen.append(str(target))
        return original(source, target)

    monkeypatch.setattr(bf, "_replace", spy)
    make(P, tmp_path / "A")
    assert bf.record_path() in seen


def test_a_reader_holding_the_record_for_a_moment_does_not_make_the_yes_raise_and_the_yes_still_makes_and_records(home, tmp_path):
    make(P, tmp_path / "A")
    b = tmp_path / "B"
    assert bf.business_folder(P, str(b))["kind"] == "another"
    held = open(bf.record_path(), encoding="utf-8")  # another kit's business_folder reading the record at that moment
    timer = threading.Timer(0.05, held.close)
    timer.start()
    try:
        done = bf.settle(P, "another", "yes", str(b))
    finally:
        timer.join()
        held.close()
    assert done.get("made") is True and real(b) in [one["folder"] for one in bf.businesses()]
    assert [name for name in os.listdir(bf.record_folder()) if name.endswith(".tmp")] == []


def test_a_reader_holding_the_question_for_a_moment_does_not_make_the_yes_raise(home, tmp_path):
    biz = tmp_path / "Biz"
    assert bf.business_folder(P, str(biz))["kind"] == "first"
    held = open(bf._note_file(bf._folder_key(real(biz))), encoding="utf-8")  # another call reading the note at that moment
    timer = threading.Timer(0.05, held.close)
    timer.start()
    try:
        done = bf.settle(P, "first", "yes", str(biz))
    finally:
        timer.join()
        held.close()
    assert done.get("made") is True and real(biz) in [one["folder"] for one in bf.businesses()]


def test_four_threads_settling_one_yes_never_raise_and_exactly_one_makes_and_records(home, tmp_path):
    make(P, tmp_path / "A")
    for number in range(12):
        b = tmp_path / f"B{number}"
        assert bf.business_folder(P, str(b))["kind"] == "another"
        results, errors = run_together(4, lambda i: bf.settle(("business-plan", "eom", P, "paid-media")[i], "another", "yes", str(b)))
        assert errors == [], errors
        assert len(results) == 4 and sum(1 for one in results if one.get("made") is True) == 1
        assert [one["folder"] for one in bf.businesses()].count(real(b)) == 1


# --- MEDIUM 2: a write that fails (J1), and a yes that is used up (J2) ---------------------------------------------------------------


def test_a_failed_replace_leaves_the_old_record_byte_for_byte_undoes_what_the_yes_made_and_uses_the_yes_up(home, tmp_path, monkeypatch):
    make(P, tmp_path / "A")
    b = tmp_path / "B"
    assert bf.business_folder(P, str(b))["kind"] == "another"
    before = record_bytes()
    with monkeypatch.context() as patch:
        fail_the_record_replace(patch)
        answered = bf.settle(P, "another", "yes", str(b))
    assert "error" in answered and "could not be made" in answered["error"] and "No space left" in answered["error"]
    assert record_bytes() == before  # J1: the old record is as it was, not half written
    assert [name for name in os.listdir(bf.record_folder()) if name.endswith(".tmp")] == []
    assert not b.exists()  # what the yes made is taken away again
    again = bf.settle(P, "another", "yes", str(b))  # J2: the yes was used up, so a second one needs a new question
    assert "ask" in again and not b.exists() and record_bytes() == before


def test_a_failed_replace_in_a_renew_undoes_the_folder_it_made_and_the_record_is_as_it_was(home, tmp_path, monkeypatch):
    biz = tmp_path / "Biz"
    make(P, biz)
    shutil.rmtree(biz)
    assert bf.business_folder(P)["kind"] == "moved"
    before = record_bytes()
    with monkeypatch.context() as patch:
        fail_the_record_replace(patch)
        answered = bf.settle(P, "renew", "yes")
    assert "error" in answered and "next" not in answered and not biz.exists() and record_bytes() == before


def test_a_failed_replace_in_a_first_yes_undoes_the_folder_and_the_card(home, tmp_path, monkeypatch):
    biz = tmp_path / "Biz"
    assert bf.business_folder(P, str(biz))["kind"] == "first"
    with monkeypatch.context() as patch:
        fail_the_record_replace(patch)
        answered = bf.settle(P, "first", "yes", str(biz))
    assert "error" in answered and not biz.exists() and record_bytes() is None


def test_a_moved_yes_is_used_up_so_a_second_yes_for_a_second_move_needs_a_new_question(home, tmp_path):
    old, first, second = tmp_path / "Old", tmp_path / "First", tmp_path / "Second"
    make(P, old)
    os.rename(old, first)
    assert bf.business_folder(P)["kind"] == "moved"
    assert bf.settle(P, "moved", "yes", str(first))["moved"] is True
    os.rename(first, second)  # it moves again, and nobody has asked
    before = record_bytes()
    answered = bf.settle(P, "moved", "yes", str(second))
    assert "ask" in answered and record_bytes() == before and bf.read_record()["businesses"][0]["folder"] == real(first)


def test_a_renew_yes_is_used_up_so_a_second_yes_after_a_second_deletion_needs_a_new_question(home, tmp_path):
    biz = tmp_path / "Biz"
    make(P, biz)
    shutil.rmtree(biz)
    assert bf.business_folder(P)["kind"] == "moved"
    assert bf.settle(P, "renew", "yes")["renewed"] is True
    shutil.rmtree(biz)  # deleted again, and nobody has asked
    answered = bf.settle(P, "renew", "yes")
    assert "ask" in answered and "next" not in answered and not biz.exists()


# --- LOW: the lock is held across the check, the making and the recording --------------------------------------------------------


def test_two_first_yeses_at_once_for_different_folders_record_one_business_and_ask_the_other_as_another(home, tmp_path, monkeypatch):
    f1, f2 = tmp_path / "F1", tmp_path / "F2"
    assert bf.business_folder(P, str(f1))["kind"] == "first" and bf.business_folder("business-plan", str(f2))["kind"] == "first"
    meeting = threading.Barrier(2, timeout=1.0)
    seen = threading.local()
    original = bf.businesses

    def businesses_after_meeting():
        if not getattr(seen, "met", False):  # each call reads the record once before it decides, and here both are about to
            seen.met = True
            try:
                meeting.wait()
            except threading.BrokenBarrierError:
                pass
        return original()

    monkeypatch.setattr(bf, "businesses", businesses_after_meeting)
    folders = (f1, f2)
    results, errors = run_together(2, lambda i: bf.settle((P, "business-plan")[i], "first", "yes", str(folders[i])))
    monkeypatch.setattr(bf, "businesses", original)
    assert errors == [], errors
    assert len(bf.businesses()) == 1 and sum(1 for one in results if one.get("made") is True) == 1
    assert sorted(one.get("kind") for one in results if "ask" in one) == ["another"]
    assert sum(1 for folder in folders if (folder / "coreforged").exists()) == 1  # the one that asked made nothing
