# INTENT: code does word the another question and its yes for a folder that is not there yet as the yes making the folder itself (ANOTHER_ASK_NEW, ANOTHER_ASK_MANY_NEW, ANOTHER_DONE_NEW) and take a moved answer to a place with no mark as one question for the same business, never an adopt; check expects the another yes for a folder that is not there to say ANOTHER_DONE, and a moved answer to a place with no mark to be the adopt question; spec says CipherWard's S19-R1b judgment, LOW 4 (a variant in FIRST_ASK_NEW's form) and finding 3 (item 7), with his words of 2026-12-03 22:27:14.
"""S-19 round R1b: CipherWard's S19-R1 hold, answered. Written before the code, and run red first.

HIGH 1: a renew with two businesses waiting renews the one the caller names, never waiting[0] by accident.
MEDIUM 3: a folder that is there but whose mark is gone or holds another id is told from a folder that is gone, gets a question of its own,
and its yes writes only the mark. LOW: the words of the "another" question and its yes, the template guard, the blank card with a byte order
mark, and the question for another folder when none is on record.

Every test runs on a scratch HOME and never touches the real one.
"""
import ast
import os
import shutil
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf

P = "financial-foundation"
KIT = Path(__file__).resolve().parents[2] / "claudecode"  # the kit checkout beside this one, whichever checkout this is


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


def changed(before, after):
    return {name for name in set(before) | set(after) if before.get(name) != after.get(name)}


def record_bytes():
    path = bf.record_path()
    return Path(path).read_bytes() if os.path.isfile(path) else None


def make(product, biz):
    """Ask, then say yes: the business made at biz, as the first yes or the another yes does it."""
    asked = bf.business_folder(product, str(biz))
    assert asked["kind"] in ("first", "another"), asked
    done = bf.settle(product, asked["kind"], "yes", str(biz))
    assert done.get("id"), done
    return done


def two_gone(tmp_path):
    """Two businesses with both folders deleted and both asked about: CipherWard's probe p6."""
    a, b = tmp_path / "A", tmp_path / "B"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    shutil.rmtree(a)
    shutil.rmtree(b)
    assert bf.business_folder("eom", str(a))["kind"] == "moved"
    assert bf.business_folder("eom", str(b))["kind"] == "moved"
    return a, b, ida, idb


def unmarked(tmp_path, how):
    """A business folder that is still there with the products' files in it, whose mark is gone, damaged or another business's (probe p7)."""
    biz = tmp_path / "Biz"
    done = make(P, biz)
    ledger = biz / "coreforged" / "financial-foundation" / "ledger.csv"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("date,amount\n", encoding="utf-8")
    mark = biz / "coreforged" / ".business.json"
    if how == "gone":
        mark.unlink()
    elif how == "other":
        mark.write_text('{"id": "b-someoneelse", "at": "2026-01-01T00:00:00Z"}', encoding="utf-8")
    elif how == "damaged":
        mark.write_text("{ not json", encoding="utf-8")
    return biz, done["id"]


HOWS = ["gone", "other", "damaged"]


# --- HIGH 1: the right business is renewed -------------------------------------------------------------------------------------------


def test_with_two_businesses_waiting_a_renew_with_no_id_asks_which_and_makes_nothing_even_when_given_a_folder(home, tmp_path):
    a, b, ida, idb = two_gone(tmp_path)
    before = record_bytes()
    for given in (None, str(b)):
        answered = bf.settle("eom", "renew", "yes", given)
        assert answered["kind"] == "which" and "error" not in answered and "next" not in answered
        assert {(item["id"], item["folder"]) for item in answered["businesses"]} == {(ida, real(a)), (idb, real(b))}
        assert real(a) in answered["ask"] and real(b) in answered["ask"]
    assert not a.exists() and not b.exists() and record_bytes() == before


def test_with_the_business_id_the_one_named_is_renewed_at_its_place_with_its_id_and_the_other_is_left_as_it_was(home, tmp_path):
    a, b, ida, idb = two_gone(tmp_path)
    a_before = next(one for one in bf.businesses() if one["id"] == ida)
    done = bf.settle("eom", "renew", "yes", None, business=idb)
    assert done["renewed"] is True and done["id"] == idb and done["next"] == bf.RENEW_DONE.format(folder=real(b))
    assert b.is_dir() and not a.exists() and bf._read_mark(real(b))["id"] == idb
    after = {one["id"]: one for one in bf.businesses()}
    assert after[ida] == a_before and after[idb]["folder"] == real(b) and after[idb]["renewed_at"] and after[idb]["moved"] == []
    assert bf.business_folder("eom", str(b)) == {"folder": real(b), "id": idb, "source": "record"}  # B's work goes under B's own id
    assert bf.business_folder("eom", str(a))["kind"] == "moved"  # A is still asking, and was not touched


def test_with_two_businesses_and_only_one_waiting_the_one_waiting_is_renewed_with_no_id(home, tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    shutil.rmtree(b)
    assert bf.business_folder("eom", str(b))["kind"] == "moved"
    done = bf.settle("eom", "renew", "yes")
    assert done["renewed"] is True and done["id"] == idb and b.is_dir() and a.is_dir()


def test_a_business_id_that_is_not_on_record_is_refused_and_nothing_changes(home, tmp_path):
    a, b, ida, idb = two_gone(tmp_path)
    before = record_bytes()
    answered = bf.settle("eom", "renew", "yes", None, business="b-nobody")
    assert "error" in answered and "b-nobody" in answered["error"] and not a.exists() and not b.exists() and record_bytes() == before


def test_a_yes_for_a_business_whose_question_is_not_open_makes_nothing_and_opens_it(home, tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    shutil.rmtree(a)
    shutil.rmtree(b)
    assert bf.business_folder("eom", str(a))["kind"] == "moved"  # only A is asked about
    answered = bf.settle("eom", "renew", "yes", None, business=idb)
    assert "ask" in answered and answered.get("noted") is True and not a.exists() and not b.exists()
    done = bf.settle("eom", "renew", "yes", None, business=idb)  # B's question is open now
    assert done["renewed"] is True and done["id"] == idb and b.is_dir() and not a.exists()


def test_a_renew_is_refused_at_a_place_that_is_another_recorded_businesses_folder_there_or_gone(home, tmp_path):
    a, b, ida, idb = two_gone(tmp_path)
    before = record_bytes()
    answered = bf.settle("eom", "renew", "yes", str(b), business=ida)  # B's folder, gone too, is still B's
    assert "error" in answered and real(b) in answered["error"] and not a.exists() and not b.exists() and record_bytes() == before
    b.mkdir()
    (b / "coreforged").mkdir()
    (b / "coreforged" / "keep.txt").write_text("B's", encoding="utf-8")
    kept, before = tree(b), record_bytes()
    answered = bf.settle("eom", "renew", "yes", str(b), business=ida)  # and B's folder with files in it
    assert "error" in answered and real(b) in answered["error"] and tree(b) == kept and record_bytes() == before and not a.exists()


def test_a_renew_is_refused_at_a_place_that_holds_another_coreforged_folder_and_nothing_is_written(home, tmp_path):
    biz = tmp_path / "Biz"
    make(P, biz)
    shutil.rmtree(biz)
    assert bf.business_folder(P)["kind"] == "moved"
    other = tmp_path / "Other"
    (other / "coreforged").mkdir(parents=True)
    (other / "coreforged" / "keep.txt").write_text("x", encoding="utf-8")
    kept, before = tree(other), record_bytes()
    answered = bf.settle(P, "renew", "yes", str(other))
    assert "error" in answered and "next" not in answered and tree(other) == kept and record_bytes() == before and not biz.exists()


def test_a_renew_given_the_place_that_holds_the_businesss_own_mark_is_the_moved_yes_and_makes_nothing(home, tmp_path):
    old, new = tmp_path / "Old", tmp_path / "New"
    done = make(P, old)
    os.rename(old, new)
    assert bf.business_folder(P)["kind"] == "moved"
    kept = tree(new)
    answered = bf.settle(P, "renew", "yes", str(new))
    assert answered.get("moved") is True and "renewed" not in answered and tree(new) == kept
    one = bf.read_record()["businesses"][0]
    assert one["folder"] == real(new) and one["id"] == done["id"] and one["renewed_at"] is None


# --- MEDIUM 3: a folder that is there but unmarked -----------------------------------------------------------------------------------


@pytest.mark.parametrize("how", HOWS)
def test_a_folder_that_is_there_without_its_mark_gets_a_question_of_its_own_and_nothing_is_written(home, tmp_path, how):
    biz, bid = unmarked(tmp_path, how)
    kept, record = tree(biz), record_bytes()
    asked = bf.business_folder(P)
    assert asked["kind"] == "mark" and asked["id"] == bid and asked["ask"] == bf.UNMARKED_ASK.format(folder=real(biz))
    assert "isn't at" not in asked["ask"] and tree(biz) == kept and record_bytes() == record
    assert bf.business_folder(P, str(biz))["kind"] == "mark"  # the same when the folder is given


@pytest.mark.parametrize("how", HOWS)
def test_the_yes_to_the_mark_question_writes_only_the_mark_never_says_a_new_folder_was_made_and_does_not_loop(home, tmp_path, how):
    biz, bid = unmarked(tmp_path, how)
    bf.business_folder(P)
    kept = tree(biz)
    for words in ("not now", "", "maybe"):  # a reply that is not a yes writes nothing, and the question stays open
        answered = bf.settle(P, "mark", words)
        assert "ask" in answered and answered.get("open") is True and tree(biz) == kept
    done = bf.settle(P, "mark", "yes")
    assert changed(kept, tree(biz)) == {os.path.join("coreforged", ".business.json")}
    assert done["next"] == bf.MARK_DONE.format(folder=real(biz)) and done["made"] is False and done["marked"] is True and "renewed" not in done
    assert "I made a new business folder" not in done["next"] and "is gone" not in done["next"]
    assert bf._read_mark(real(biz))["id"] == bid
    assert bf.business_folder("eom") == {"folder": real(biz), "id": bid, "source": "record"}  # it does not ask again
    assert bf.read_record()["businesses"][0]["renewed_at"] is None


def test_a_mark_yes_with_no_question_open_writes_nothing_and_opens_the_question(home, tmp_path):
    biz, bid = unmarked(tmp_path, "gone")
    kept = tree(biz)
    answered = bf.settle(P, "mark", "yes")
    assert "ask" in answered and answered.get("noted") is True and tree(biz) == kept
    assert bf.settle(P, "mark", "yes")["marked"] is True and bf._read_mark(real(biz))["id"] == bid


def test_a_renew_yes_for_a_folder_that_came_back_without_its_mark_makes_nothing_and_never_says_it_made_a_new_folder(home, tmp_path):
    biz = tmp_path / "Biz"
    make(P, biz)
    shutil.rmtree(biz)
    assert bf.business_folder(P)["kind"] == "moved"  # asked: moved, or renew
    ledger = biz / "coreforged" / "financial-foundation" / "ledger.csv"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("date,amount\n", encoding="utf-8")  # the folder is back with the products' files and no mark
    kept = tree(biz)
    answered = bf.settle(P, "renew", "yes")
    assert tree(biz) == kept and answered["kind"] == "mark" and "ask" in answered and "next" not in answered
    assert answered.get("made") is not True and answered.get("renewed") is not True
    assert bf.read_record()["businesses"][0]["renewed_at"] is None


def test_a_folder_that_is_there_but_lost_its_coreforged_folder_is_the_mark_question_and_the_yes_makes_only_what_the_mark_needs(home, tmp_path):
    biz = tmp_path / "Biz"
    make(P, biz)
    (biz / "notes.txt").write_text("mine", encoding="utf-8")
    shutil.rmtree(biz / "coreforged")
    assert bf.business_folder(P)["kind"] == "mark"
    kept = tree(biz)
    done = bf.settle(P, "mark", "yes")
    after = tree(biz)
    assert set(after) - set(kept) == {os.path.join("coreforged", ".business.json")} and all(after[name] == kept[name] for name in kept)
    assert done["marked"] is True and "renewed" not in done and not (biz / "coreforged" / "brand_card.md").exists()


def test_a_recorded_folder_given_to_the_first_yes_when_it_is_unmarked_is_not_answered_as_fine(home, tmp_path):
    biz, bid = unmarked(tmp_path, "gone")
    answered = bf.settle(P, "first", "yes", str(biz))
    assert answered.get("source") != "record" and "ask" in answered and answered["kind"] == "mark"


# --- LOW: the words of the "another" question and its yes ---------------------------------------------------------------------------


def test_the_question_for_another_folder_says_what_a_yes_makes_and_with_two_businesses_says_folders(home, tmp_path):
    a, b, c = tmp_path / "A", tmp_path / "B", tmp_path / "C"
    make(P, a)
    one = bf.business_folder(P, str(b))
    assert one["kind"] == "another" and one["ask"].startswith(f"Your business folder is {real(a)}, and you gave me {real(b)}.")
    for part in ("coreforged folder", "mark file", "blank Brand Card"):
        assert part in one["ask"]
    bf.settle(P, "another", "yes", str(b))
    two = bf.business_folder(P, str(c))
    assert two["kind"] == "another" and two["ask"].startswith(f"Your business folders are {real(a)} and {real(b)}, and you gave me {real(c)}.")
    assert "Your business folder is " not in two["ask"] and f"{real(a)}, {real(b)}" not in two["ask"]
    for part in ("coreforged folder", "mark file", "blank Brand Card"):
        assert part in two["ask"]


def test_an_another_yes_says_what_it_made_and_never_answers_with_the_words_for_the_business_folder_now_being_this_one(home, tmp_path):
    a, b, c = tmp_path / "A", tmp_path / "B", tmp_path / "C"
    make(P, a)
    bf.business_folder(P, str(b))
    done = bf.settle(P, "another", "yes", str(b))
    assert done["next"] == bf.ANOTHER_DONE_NEW.format(folder=real(b), card=done["card"])  # b was not there yet: the yes made the folder itself
    for part in ("coreforged folder", "mark file", "blank Brand Card"):
        assert part in done["next"]
    (c / "coreforged").mkdir(parents=True)
    (c / "coreforged" / "keep.txt").write_text("x", encoding="utf-8")
    assert bf.business_folder(P, str(c))["kind"] == "another"
    kept = tree(c)
    done = bf.settle(P, "another", "yes", str(c))
    assert done["made"] is False and done["next"] == bf.ANOTHER_ADOPT_DONE.format(folder=real(c))
    assert done["next"] != bf.ADOPT_DONE.format(folder=real(c)) and "is now" not in done["next"] and "Your business folder" not in done["next"]
    assert changed(kept, tree(c)) == {os.path.join("coreforged", ".business.json")} and not (c / "coreforged" / "brand_card.md").exists()
    assert [one["folder"] for one in bf.businesses()] == [real(a), real(b), real(c)]  # the first business stays on record


def test_an_adopt_yes_that_leaves_another_business_on_record_does_not_say_it_is_now_the_business_folder(home, tmp_path):
    old, other = tmp_path / "Old", tmp_path / "Other"
    (other / "coreforged").mkdir(parents=True)
    assert bf.business_folder(P, str(other))["kind"] == "adopt"  # no business is on record yet: the adopt question
    make(P, old)  # a business comes on record before the yes
    done = bf.settle(P, "adopt", "yes", str(other))
    assert done["next"] == bf.ANOTHER_ADOPT_DONE.format(folder=real(other)) and "is now" not in done["next"] and len(bf.businesses()) == 2


def test_a_yes_to_another_when_no_business_is_on_record_any_more_asks_the_first_question_and_not_a_sentence_with_no_folder_in_it(home, tmp_path):
    make(P, tmp_path / "A")
    b = tmp_path / "B"
    assert bf.business_folder(P, str(b))["kind"] == "another"
    os.remove(bf.record_path())  # the record is gone: no business is on record
    answered = bf.settle(P, "another", "yes", str(b))
    assert answered["kind"] == "first" and answered["ask"] == bf.FIRST_ASK_NEW.format(folder=real(b)) and not b.exists()
    assert "is , and" not in answered["ask"] and record_bytes() is None


# --- LOW: the blank card with a byte order mark, and the template guard -------------------------------------------------------------


def test_a_blank_card_saved_with_a_byte_order_mark_is_still_blank_and_a_filled_one_is_not():
    assert bf.is_blank_card("﻿" + bf.BRAND_CARD_TEMPLATE)
    assert bf.is_blank_card("﻿" + bf.BRAND_CARD_TEMPLATE.replace("\n", "\r\n"))
    assert not bf.is_blank_card("﻿" + bf.BRAND_CARD_TEMPLATE.replace("## Proof\n", "## Proof\nTen years.\n"))


def test_the_template_is_the_kits_template_word_for_word_in_the_business_plan_tool_and_in_eoms_plugin():
    bpb = KIT / "foundryline" / "work-tools" / "business-plan" / "tools" / "brand_card.py"
    eom = KIT / "foundryline" / "output" / "eom" / "plugin" / "templates" / "brand_card.md"
    if not (bpb.is_file() and eom.is_file()):
        pytest.skip("the kit checkout is not beside this one")
    parsed = ast.parse(bpb.read_text(encoding="utf-8"))
    kit = next(node.value.value for node in parsed.body if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "TEMPLATE")
    assert bf.BRAND_CARD_TEMPLATE == kit
    assert bf.BRAND_CARD_TEMPLATE == eom.read_text(encoding="utf-8")
