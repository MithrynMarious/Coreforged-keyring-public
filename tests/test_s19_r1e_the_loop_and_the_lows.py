# INTENT: code does put MARK_OTHERS under a comment with no [needs his yes] mark; check expects the mark on the line above it; spec says his yes sheet of 2026-12-05 approved it (Y-546), so the copy expects no mark there and MARK_OTHERS still among the owner's words
"""S19-R1e: the moved-to-an-unmarked-place loop every kit hits (CipherWard's G1 in S19-R4b), and his three R1d LOWs (N1 to N3). Written before the code.

INTENT: code does overwrite the folder's pending moved question with an another question when a kit's own business_folder call comes first (so a yes to a move to a place with no mark loops and the record never changes), do the two-at-one-folder check of a move on a second read of the record that a hold can empty, say in MARK_OTHERS "whose folder was" and "which business {folder} is for", and answer a moved yes that names a business for its own recorded folder with OTHERS_MARK's "tell me that it moved there"; check expects (the merged business folder tests stand, but test_s19_r1d_taken_hold_mark_and_words.py pins MARK_OTHERS's old words, so it fails and a .proposed copy carries the new ones); spec says (CipherWard's G1, N1, N2 and N3): the pending moved question stays open when a kit reads first, so the owner's second yes moves the business once and writes only its mark; the rule holds under a hold because _change_business checks the folder inside the record's own read; MARK_OTHERS is his sentence; and a moved yes naming a business for its own folder is that business's mark question. Every folder is made up.
"""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf

REAL_EXPANDUSER = os.path.expanduser  # before any fixture changes it
KITS = ("eom", "financial-foundation", "business-plan")
TOOK_CHANGE = "The record changed while this was being answered, so nothing was changed. Ask again."


def world(tmp_path, monkeypatch, name="w"):
    root = tmp_path / name
    home, biz = root / "home", root / "biz"
    home.mkdir(parents=True)
    biz.mkdir(parents=True)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else REAL_EXPANDUSER(p))
    return home, biz


def record_one(biz, name):
    place = biz / name
    kind = "another" if bf.businesses() else "first"  # the first business is made by a first yes, the next by an another yes
    assert bf.business_folder("financial-foundation", str(place))["kind"] == kind
    done = bf.settle("financial-foundation", kind, "yes", str(place))
    assert "error" not in done, done
    return place, done["id"]


def record_bytes(home):
    path = home / ".coreforged" / "business" / "folders.json"
    return path.read_bytes() if path.exists() else None


def tree(biz):
    return {os.path.relpath(os.path.join(folder, name), biz).replace("\\", "/"): open(os.path.join(folder, name), "rb").read()
            for folder, _dirs, names in os.walk(biz) for name in names}


def mark_path(place):
    return Path(place) / "coreforged" / bf.MARK


def kit_call(kit, place, kind=None, owner_yes="", business=None):
    """What each kit does on a call: it reads business_folder for the folder it was given first, then, with an answer, settles."""
    asked = bf.business_folder(kit, str(place))
    return asked if kind is None else bf.settle(kit, kind, owner_yes, str(place), business)


def gone_business(biz, kit="financial-foundation"):
    """A business whose folder is gone, its moved question open, and an empty folder the owner says it moved to."""
    old, bid = record_one(biz, "one")
    shutil.rmtree(old)
    new = biz / "moved_here"
    new.mkdir()
    (new / "notes.txt").write_text("the owner's own file", encoding="utf-8")
    assert bf.business_folder(kit, str(old))["kind"] == "moved"
    return old, bid, new


# --- G1: the loop -------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("business", ["named", "none"])
@pytest.mark.parametrize("kit", KITS)
def test_a_move_to_a_place_without_the_mark_completes_on_the_owners_second_yes_with_each_kits_read_first(kit, business, tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    old, bid, new = gone_business(biz, kit)
    named = bid if business == "named" else None
    old_real, new_real = bf.businesses()[0]["folder"], os.path.realpath(new)
    assert kit_call(kit, new)["kind"] == "another"  # the kit's own first read of the folder the owner named
    asked = kit_call(kit, new, "moved", "yes", named)  # the first yes opens the one question that names both places
    assert asked["kind"] == "moved" and asked["ask"] == bf.MOVED_UNMARKED_ASK.format(folder=new_real, old=old_real) and "error" not in asked
    before, record = tree(biz), json.loads(record_bytes(home))
    done = kit_call(kit, new, "moved", "yes", named)  # the owner's yes to that question, with the kit's read first again
    assert "error" not in done and done.get("moved") is True and done["folder"] == new_real and done["marked"] is True, done
    after = tree(biz)
    assert set(after) - set(before) == {"moved_here/coreforged/.business.json"} and all(after[name] == data for name, data in before.items())
    assert json.loads(after["moved_here/coreforged/.business.json"])["id"] == bid and not old.exists()
    now = json.loads(record_bytes(home))
    one = now["businesses"][0]
    assert len(now["businesses"]) == 1 and one["folder"] == new_real and [move["from"] for move in one["moved"]] == [old_real]
    assert {key for key in one if one[key] != record["businesses"][0].get(key)} == {"folder", "moved"}  # the record changed once, and in nothing else
    assert bf.open_questions() == []  # both questions are used up


def test_the_kits_read_keeps_a_pending_moved_question_and_otherwise_writes_the_another_note_as_before(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    old, bid, new = gone_business(biz)
    other = biz / "other"
    bf.business_folder("eom", str(other))  # no moved question is pending there: the note is as it was
    note = bf._ask_get(bf._folder_key(os.path.realpath(other)))
    assert tuple(note["kinds"]) == ("another",) and "id" not in note
    assert bf.settle("eom", "moved", "yes", str(new), bid)["kind"] == "moved"  # opens the question about the folder with no mark
    asked = bf.business_folder("eom", str(new))  # the kit's own read
    assert asked["kind"] == "another"  # the kit still sees the another question
    note = bf._ask_get(bf._folder_key(os.path.realpath(new)))
    assert set(note["kinds"]) == {"another", "moved"} and note["id"] == bid and note["folder"] == os.path.realpath(new)


def test_a_pending_moved_question_that_has_lapsed_is_not_kept(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    old, bid, new = gone_business(biz)
    assert bf.settle("eom", "moved", "yes", str(new), bid)["kind"] == "moved"
    now = bf._now()
    monkeypatch.setattr(bf, "_now", lambda: now + 25 * 3600 * 10 ** 9)  # more than 24 hours on
    bf.business_folder("eom", str(new))
    note = bf._ask_get(bf._folder_key(os.path.realpath(new)))
    assert tuple(note["kinds"]) == ("another",) and "id" not in note


def test_the_menu_shows_the_pending_move_as_its_own_question_and_its_yes_moves_the_business(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    old, bid, new = gone_business(biz)
    old_real, new_real = bf.businesses()[0]["folder"], os.path.realpath(new)
    kit_call("eom", new)
    kit_call("eom", new, "moved", "yes", bid)
    kit_call("eom", new)  # the kit reads again before the owner answers
    cards = bf.open_questions()
    assert sorted(card["kind"] for card in cards) == ["moved", "moved_unmarked"], cards  # the business's own moved card stays until the move is done; no another card for the folder
    card = next(card for card in cards if card["kind"] == "moved_unmarked")
    assert card["text"] == bf.MOVED_UNMARKED_ASK.format(folder=new_real, old=old_real) and card["choices"] == ["moved", "mistake"]
    said = bf.page_answer(card["id"], "moved")
    assert said["verdict"] == "pass" and bf.businesses()[0]["folder"] == new_real and mark_path(new).is_file()
    assert bf.open_questions() == []  # the move is done: both of its cards are gone


# --- N1: two businesses never at one folder, whatever a hold does to the second read ---------------------------------------------------


def empty_second_read(monkeypatch, allowed):
    """businesses() as a hold longer than its tries leaves it: empty for the callers named, after the number of reads each is allowed."""
    real = bf.businesses
    seen = {}

    def read():
        caller = sys._getframe(1).f_code.co_name
        if caller in allowed:
            seen[caller] = seen.get(caller, 0) + 1
            if seen[caller] > allowed[caller]:
                return []
        return real()

    monkeypatch.setattr(bf, "businesses", read)


def two_with_the_second_gone(biz):
    """A at FA, fine, holding a copy of B's mark in place of its own; B at FB, gone, its moved question open."""
    (a, a_id), (b, b_id) = record_one(biz, "a"), record_one(biz, "b")
    b_mark = mark_path(b).read_bytes()
    shutil.rmtree(b)
    mark_path(a).write_bytes(b_mark)
    assert bf.business_folder("eom", str(b))["kind"] == "moved"
    return a, a_id, b, b_id


def test_a_marked_move_onto_another_businesss_folder_is_refused_when_the_second_read_comes_back_empty(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a, a_id, b, b_id = two_with_the_second_gone(biz)
    before_record, before_tree = record_bytes(home), tree(biz)
    empty_second_read(monkeypatch, {"_settle_moved": 1})
    said = bf.settle("eom", "moved", "yes", str(a), b_id)
    assert said == {"error": TOOK_CHANGE, "files": {}}, said
    assert record_bytes(home) == before_record and tree(biz) == before_tree
    folders = [one["folder"] for one in json.loads(record_bytes(home))["businesses"]]
    assert len(set(os.path.normcase(folder) for folder in folders)) == len(folders) == 2  # never two at one folder


def test_an_unmarked_move_onto_another_businesss_folder_is_refused_when_the_read_comes_back_empty_and_the_mark_is_taken_out_again(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    (a, a_id), (b, b_id) = record_one(biz, "a"), record_one(biz, "b")
    os.remove(mark_path(a))  # A's folder is there, with no mark in it
    shutil.rmtree(b)
    assert bf.business_folder("eom", str(b))["kind"] == "moved"
    empty_second_read(monkeypatch, {"_settle_moved_unmarked": 0})
    assert bf.settle("eom", "moved", "yes", str(a), b_id)["kind"] == "moved"  # the first yes opens the question
    before_record, before_tree = record_bytes(home), tree(biz)
    said = bf.settle("eom", "moved", "yes", str(a), b_id)  # the second yes would put B's mark in A's folder and B at A
    assert said == {"error": TOOK_CHANGE, "files": {}}, said
    assert record_bytes(home) == before_record and tree(biz) == before_tree and not mark_path(a).exists()  # the mark the yes made is taken out


def test_change_business_checks_the_folder_inside_its_own_read_of_the_record(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    (a, a_id), (b, b_id) = record_one(biz, "a"), record_one(biz, "b")
    before = record_bytes(home)
    with bf._locked():
        taken = bf._change_business(b_id, lambda item: item.update(folder=os.path.realpath(a)), folder=os.path.realpath(a))
    assert taken is None and record_bytes(home) == before  # another business is at that folder: nothing is written
    elsewhere = os.path.realpath(biz / "elsewhere")
    with bf._locked():
        done = bf._change_business(b_id, lambda item: item.update(folder=elsewhere), folder=elsewhere)
    assert done["folder"] == elsewhere and record_bytes(home) != before


# --- N2 and N3: the words ------------------------------------------------------------------------------------------------------------------


def test_mark_others_is_his_sentence_with_the_mark_above_it_and_names_the_way_out(tmp_path, monkeypatch):
    assert bf.MARK_OTHERS == ("The mark in {folder} belongs to the business whose folder on your record is {other}, so I changed nothing in it. Ask "
                              "the owner about {other} first, then ask about {folder} again.")
    source = Path(bf.__file__).read_text(encoding="utf-8").splitlines()
    at = next(i for i, line in enumerate(source) if line.startswith("MARK_OTHERS = "))
    assert "[needs his yes]" not in source[at - 1] and "MARK_OTHERS" in bf.OWNER_WORDS
    home, biz = world(tmp_path, monkeypatch)
    a, a_id, b, b_id = two_with_the_second_gone(biz)
    assert bf.business_folder("eom", str(a))["kind"] == "mark"
    said = bf.settle("eom", "mark", "yes", None, a_id)
    assert said == {"error": bf.MARK_OTHERS.format(folder=os.path.realpath(a), other=bf.businesses()[1]["folder"]), "files": {}}, said
    assert "on your record is" in said["error"] and "about" in said["error"] and "first" in said["error"]
    assert json.loads(mark_path(a).read_bytes())["id"] == b_id  # replaced nothing


def test_a_moved_yes_naming_a_business_for_its_own_folder_is_that_businesss_mark_question_not_a_move_to_another_business(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    (a, a_id), (b, b_id) = record_one(biz, "a"), record_one(biz, "b")
    mark_path(a).write_bytes(mark_path(b).read_bytes())  # A's folder holds B's mark, and B is fine
    before_record, before_tree = record_bytes(home), tree(biz)
    said = bf.settle("eom", "moved", "yes", str(a), a_id)
    place = os.path.realpath(a)
    assert said == {"ask": bf.UNMARKED_ASK.format(folder=place), "kind": "mark", "folder": place, "id": a_id, "files": {}}, said
    assert "Tell me that it moved there" not in json.dumps(said)
    assert record_bytes(home) == before_record and tree(biz) == before_tree  # only the question's note was written
    assert [card["kind"] for card in bf.open_questions()] == ["mark"]
