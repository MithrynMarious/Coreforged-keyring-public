# INTENT: code does put the another question for a place with no mark, in its one-business and several-business forms, under comments with no [needs his yes] mark; check expects a mark directly above each; spec says his yes sheet of 2026-12-05 approved them, so the copy expects no mark above either
"""S19-R2g: a takes_moved key in the another answer, and his words (23:16:10) for the another question at a place with no business mark. Written before the code.

INTENT: code does word the another question for a place that holds no business's mark as "Is {folder} where your business moved to, another business, or a mistake?", though settle cannot take moved there, and say nothing of when a move can be taken; check expects (the merged tests stand, but R1c's test of the several-business words pins them for a place with no mark, so it fails and a .proposed copy carries the new words); spec says (his words at 23:16:10 and CipherWard's finding 2 on R5d with R2f): the another answer carries takes_moved, true when the place holds a recorded business's mark or a move to it is pending for a business that is not fine, and where it is false and the folder is there the question reads "Is {folder} another business, or a mistake?" in the one-business and the several-business form, holds_mark staying as it is. Every folder is made up.
"""
import os
import shutil
from pathlib import Path

from coreforged_mcp import cfmcp_business_folder as bf

REAL_EXPANDUSER = os.path.expanduser  # before any fixture changes it
KIT = "business-plan"

NEW_ONE = ("Your business folder is {recorded}, and you gave me {folder}. Is {folder} another business, or a mistake? If it is another business, I "
           "will add it to your record: I will make a coreforged folder in it with a small mark file and a blank Brand Card, or, if it already has a "
           "coreforged folder, change nothing in it but add the mark file. If it is a mistake, I will keep {recorded} and change nothing.")
NEW_MANY = ("Your business folders are {recorded}, and you gave me {folder}. Is {folder} another business, or a mistake? If it is another business, I "
            "will add it to your record: I will make a coreforged folder in it with a small mark file and a blank Brand Card, or, if it already has a "
            "coreforged folder, change nothing in it but add the mark file. If it is a mistake, I will keep your business folders as they are and change "
            "nothing.")


def world(tmp_path, monkeypatch):
    root = tmp_path / "w"
    home, biz = root / "home", root / "biz"
    home.mkdir(parents=True)
    biz.mkdir(parents=True)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else REAL_EXPANDUSER(p))
    return home, biz


def record(biz, name):
    place = biz / name
    kind = "another" if bf.businesses() else "first"
    assert bf.business_folder(KIT, str(place))["kind"] == kind
    done = bf.settle(KIT, kind, "yes", str(place))
    assert "error" not in done, done
    return place, done["id"]


def recorded(biz, *names):
    return bf._listing([os.path.realpath(biz / name) for name in names])


# --- the key ---------------------------------------------------------------------------------------------------------------------------


def test_takes_moved_is_false_for_a_place_with_no_mark_and_holds_mark_stays_false_with_it(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    record(biz, "one")
    other = biz / "elsewhere"
    other.mkdir()
    asked = bf.business_folder(KIT, str(other))
    assert asked["kind"] == "another" and asked["takes_moved"] is False and asked["holds_mark"] is False
    assert bf._ask_get(bf._folder_key(os.path.realpath(other)))["kinds"] == ["another"]


def test_takes_moved_is_true_where_the_place_holds_a_recorded_businesss_mark(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    one, _ = record(biz, "one")
    other = biz / "marked"
    (other / "coreforged").mkdir(parents=True)
    shutil.copy(one / "coreforged" / bf.MARK, other / "coreforged" / bf.MARK)
    asked = bf.business_folder(KIT, str(other))
    assert asked["takes_moved"] is True and asked["holds_mark"] is True
    assert asked["ask"] == bf.ANOTHER_ASK.format(recorded=recorded(biz, "one"), folder=os.path.realpath(other)) + bf.ANOTHER_HOLDS  # the words as today
    assert sorted(bf._ask_get(bf._folder_key(os.path.realpath(other)))["kinds"]) == ["another", "moved"]


def test_takes_moved_is_true_while_a_move_to_the_place_is_pending_for_a_business_that_is_not_fine(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    old, bid = record(biz, "one")
    shutil.rmtree(old)
    new = biz / "moved_here"
    new.mkdir()
    assert bf.business_folder(KIT, str(old))["kind"] == "moved"
    assert bf.business_folder(KIT, str(new))["takes_moved"] is False  # nothing is pending yet: a place with no mark
    assert bf.settle(KIT, "moved", "yes", str(new), bid)["kind"] == "moved"  # the first yes opens the question that names both places
    pending = bf.business_folder(KIT, str(new))  # the kit's own read keeps it
    assert pending["takes_moved"] is True and pending["holds_mark"] is False
    assert pending["ask"] == bf.ANOTHER_ASK.format(recorded=bf.businesses()[0]["folder"], folder=os.path.realpath(new))  # the words as today
    done = bf.settle(KIT, "moved", "yes", str(new), bid)  # and a moved yes there is taken
    assert done.get("moved") is True


def test_takes_moved_goes_false_once_the_pending_moves_business_is_fine_again(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    old, bid = record(biz, "one")
    shutil.rmtree(old)
    new = biz / "moved_here"
    new.mkdir()
    assert bf.business_folder(KIT, str(old))["kind"] == "moved"
    bf.business_folder(KIT, str(new))
    assert bf.settle(KIT, "moved", "yes", str(new), bid)["kind"] == "moved"
    assert bf.settle(KIT, "renew", "yes", None, bid).get("id") == bid  # the business is made again where it was: no move left to take
    later = bf.business_folder(KIT, str(new))
    assert later["takes_moved"] is False and later["ask"] == NEW_ONE.format(recorded=bf.businesses()[0]["folder"], folder=os.path.realpath(new))
    assert bf._ask_get(bf._folder_key(os.path.realpath(new)))["kinds"] == ["another"]  # the stale moved question is not kept


def test_takes_moved_is_false_for_a_place_that_is_not_there_yet_and_its_words_stay_what_they_were(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    record(biz, "one")
    other = biz / "not_there"
    asked = bf.business_folder(KIT, str(other))
    assert asked["takes_moved"] is False and asked["ask"] == bf.ANOTHER_ASK_NEW.format(recorded=recorded(biz, "one"), folder=os.path.realpath(other))


# --- his words -------------------------------------------------------------------------------------------------------------------------


def test_the_another_question_for_a_place_with_no_mark_is_his_words_in_the_one_and_the_several_business_forms(tmp_path, monkeypatch):
    assert bf.ANOTHER_ASK_UNMARKED == NEW_ONE and bf.ANOTHER_ASK_MANY_UNMARKED == NEW_MANY
    for text in (bf.ANOTHER_ASK_UNMARKED, bf.ANOTHER_ASK_MANY_UNMARKED):
        assert "moved" not in text.replace("{", "").split("another business")[0]  # no "where your business moved to" before the choices
        assert "Is {folder} another business, or a mistake?" in text
    home, biz = world(tmp_path, monkeypatch)
    record(biz, "one")
    other = biz / "elsewhere"
    other.mkdir()
    assert bf.business_folder(KIT, str(other))["ask"] == NEW_ONE.format(recorded=recorded(biz, "one"), folder=os.path.realpath(other))
    record(biz, "two")
    assert bf.business_folder(KIT, str(other))["ask"] == NEW_MANY.format(recorded=recorded(biz, "one", "two"), folder=os.path.realpath(other))
    source = Path(bf.__file__).read_text(encoding="utf-8").splitlines()
    for name in ("ANOTHER_ASK_UNMARKED", "ANOTHER_ASK_MANY_UNMARKED"):
        at = next(i for i, line in enumerate(source) if line.startswith(name + " = "))
        assert "[needs his yes]" not in source[at - 1], name  # his yes of 2026-12-05 took the mark off each
        assert name in bf.OWNER_WORDS


def test_the_menus_another_card_reads_the_same_words_and_offers_no_moved_for_a_place_with_no_mark(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    record(biz, "one")
    other = biz / "elsewhere"
    other.mkdir()
    asked = bf.business_folder(KIT, str(other))
    (card,) = [item for item in bf.open_questions() if item["kind"] == "another"]
    assert card["text"] == asked["ask"] == NEW_ONE.format(recorded=recorded(biz, "one"), folder=os.path.realpath(other))
    assert card["choices"] == ["another", "mistake"]  # moved is not an answer settle can take here
