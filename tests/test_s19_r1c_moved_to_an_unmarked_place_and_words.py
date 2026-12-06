# INTENT: code does put MOVED_UNMARKED_ASK, MOVED_MARKED_DONE and the three ANOTHER words under comments with no [needs his yes] mark; check expects the mark on the line above each; spec says his yes sheet of 2026-12-05 approved them, so the copy expects no mark on the line above
# The header before this copy: code does word the another question for a folder that is there and holds no business's mark with "where one of your businesses moved to", and this test pins that for two businesses; check expects ANOTHER_ASK_MANY_UNMARKED, the words without moved, in that one assertion and the comment beside it, and nothing else of the file changes; spec says his words at 23:16:10 and CipherWard's finding 2 on R5d with R2f: settle cannot take moved at such a place, so the question does not offer it
# The header it landed with: code does say in MOVED_UNMARKED_ASK and MOVED_MARKED_DONE that the yes makes a coreforged folder when there is none, and refuse a mark yes with MARK_OTHERS only when the business whose mark is in the folder has a folder of its own that is not fine; check expects the two moved sentences as they were, without that clause, and a mark yes to refuse with OTHERS_MARK while that business is fine; spec says CipherWard's S19-R1c judgment (finding 3 and the words he suggested), which need his yes.
"""S-19 round R1c, CipherWard's S19-R1b finding 3 and the two LOWs. Written before the code, and run red first.

Finding 3 (his words of 2026-12-03 22:27:14, "unless it gets moved in which case the user should provide the new folder location"): a moved
answer to a place with no mark is one question naming both places (MOVED_UNMARKED_ASK). On the yes the same business moves: its id stays, its
old place is kept in moved, the mark is written (with coreforged/ when there is none, and no card), and the answer is MOVED_MARKED_DONE. It is
never an adopt and never a second business. With two or more gone and no business=, the reply is which, with then: moved.
LOW 4: the another question and its yes for a folder that is not there yet say that the yes makes the folder itself.
LOW 5: a mark yes that finds another recorded business's mark names that business's folder, as OTHERS_MARK does, and replaces nothing.

Every test runs on a scratch HOME and never touches the real one.
"""
import json
import os
import shutil
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf

P = "financial-foundation"
NEW_WORDS = ("MOVED_UNMARKED_ASK", "MOVED_MARKED_DONE", "ANOTHER_ASK_NEW", "ANOTHER_ASK_MANY_NEW", "ANOTHER_DONE_NEW")
HOWS = ["plain", "empty_coreforged", "damaged_mark"]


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


def gone_business(tmp_path, name="A"):
    """A business whose folder is deleted and asked about (moved or renew): (the folder, the place on record, its id)."""
    biz = tmp_path / name
    done = make(P, biz)
    old = real(biz)
    shutil.rmtree(biz)
    assert bf.business_folder("eom", str(biz))["kind"] == "moved"
    return biz, old, done["id"]


def place_without_its_mark(tmp_path, how, name="X"):
    """A folder the owner may name as where the business moved to, that holds none of the business's mark (CipherWard's probe p5)."""
    x = tmp_path / name
    x.mkdir()
    (x / "plan.docx").write_text("doc", encoding="utf-8")
    if how in ("empty_coreforged", "damaged_mark"):
        (x / "coreforged").mkdir()
    if how == "damaged_mark":
        (x / "coreforged" / ".business.json").write_text("{ not json", encoding="utf-8")
    return x


# --- The words --------------------------------------------------------------------------------------------------------------------------


def test_the_two_sentences_for_a_move_to_an_unmarked_place_are_the_judges_words_verbatim():
    assert bf.MOVED_UNMARKED_ASK == ("{folder} doesn't hold the small mark file that lets me recognize your business folder, so I can't tell "
                                     "by myself that it is the one that was at {old}. Is {folder} where your business folder moved to? If "
                                     "you say yes, your products will use {folder} from now on, and I will change nothing in it but add the "
                                     "mark file, in a coreforged folder that I make if there is none.")
    assert bf.MOVED_MARKED_DONE == ("Your business folder is now {folder}. I kept {old} in your record as where it used to be, and I added a "
                                    "small mark file to {folder}, with a coreforged folder to hold it if there was none, so I can recognize "
                                    "it.")


def test_the_new_words_are_listed_as_owner_words_and_carry_the_mark_above_them():
    source = Path(bf.__file__).read_text(encoding="utf-8").splitlines()
    for name in NEW_WORDS:
        assert name in bf.OWNER_WORDS, name
        at = next(i for i, line in enumerate(source) if line.startswith(f"{name} = "))
        assert "[needs his yes]" not in source[at - 1], f"{name} still has the mark above it"


# --- Finding 3: a moved answer to a place that holds no mark ----------------------------------------------------------------------------


@pytest.mark.parametrize("how", HOWS)
def test_a_moved_answer_to_a_place_with_no_mark_is_one_question_naming_both_places_and_is_never_an_adopt(home, tmp_path, how):
    a, old, ida = gone_business(tmp_path)
    x = place_without_its_mark(tmp_path, how)
    kept, record = tree(x), record_bytes()
    asked = bf.settle(P, "moved", "yes", str(x))
    assert asked.get("kind") == "moved" and asked.get("id") == ida and asked.get("folder") == real(x), asked
    assert asked["ask"] == bf.MOVED_UNMARKED_ASK.format(folder=real(x), old=old)
    assert real(x) in asked["ask"] and old in asked["ask"] and "already has a coreforged folder" not in asked["ask"]
    assert tree(x) == kept and record_bytes() == record and (how != "plain" or not (x / "coreforged").exists())
    assert [one["folder"] for one in bf.businesses()] == [old]


@pytest.mark.parametrize("how", HOWS)
def test_the_yes_moves_the_same_business_keeps_its_old_place_puts_in_only_the_mark_and_adds_no_card_and_no_second_business(home, tmp_path, how):
    a, old, ida = gone_business(tmp_path)
    x = place_without_its_mark(tmp_path, how)
    assert bf.settle(P, "moved", "yes", str(x)).get("kind") == "moved"  # the question
    kept = tree(x)
    done = bf.settle(P, "moved", "yes", str(x))
    assert done.get("moved") is True and done.get("marked") is True and done["id"] == ida, done
    assert done["next"] == bf.MOVED_MARKED_DONE.format(folder=real(x), old=old)
    assert changed(kept, tree(x)) == {os.path.join("coreforged", ".business.json")}  # the mark and nothing else
    assert not (x / "coreforged" / "brand_card.md").exists()
    ones = bf.read_record()["businesses"]
    assert len(ones) == 1 and ones[0]["id"] == ida and ones[0]["folder"] == real(x) and [item["from"] for item in ones[0]["moved"]] == [old]
    assert ones[0]["renewed_at"] is None and bf._read_mark(real(x))["id"] == ida
    assert bf.business_folder("eom") == {"folder": real(x), "id": ida, "source": "record"}
    assert bf.business_folder("eom", str(x)) == {"folder": real(x), "id": ida, "source": "record"}


def test_a_reply_that_is_not_a_yes_to_a_move_to_an_unmarked_place_changes_nothing_and_the_question_stays_open(home, tmp_path):
    a, old, ida = gone_business(tmp_path)
    x = place_without_its_mark(tmp_path, "plain")
    kept, record = tree(x), record_bytes()
    for words in ("not now", "", "maybe"):  # before the question about x is put, there is nothing open about it
        answered = bf.settle(P, "moved", words, str(x))
        assert "ask" in answered and answered.get("open") is False and tree(x) == kept and record_bytes() == record
    assert bf.settle(P, "moved", "yes", str(x))["ask"] == bf.MOVED_UNMARKED_ASK.format(folder=real(x), old=old)
    for words in ("not now", "", "maybe"):
        answered = bf.settle(P, "moved", words, str(x))
        assert "ask" in answered and answered.get("open") is True and tree(x) == kept and record_bytes() == record
    assert bf.settle(P, "moved", "yes", str(x))["moved"] is True


def test_no_adopt_and_no_second_business_comes_of_a_moved_answer_to_an_unmarked_place(home, tmp_path):
    a, old, ida = gone_business(tmp_path)
    x = place_without_its_mark(tmp_path, "empty_coreforged")
    assert bf.settle(P, "moved", "yes", str(x)).get("kind") == "moved"
    kept, record = tree(x), record_bytes()
    adopted = bf.settle(P, "adopt", "yes", str(x))  # the question open is the moved one: an adopt yes has no question to answer
    assert "ask" in adopted and "next" not in adopted and tree(x) == kept and record_bytes() == record
    assert [one["id"] for one in bf.businesses()] == [ida]
    assert bf.settle(P, "moved", "yes", str(x))["moved"] is True and [one["id"] for one in bf.businesses()] == [ida]


def test_with_two_businesses_gone_a_moved_answer_to_an_unmarked_place_with_no_business_asks_which_and_the_business_named_is_the_one_moved(home, tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    old_a, old_b = real(a), real(b)
    shutil.rmtree(a)
    shutil.rmtree(b)
    assert bf.business_folder("eom", str(a))["kind"] == "moved" and bf.business_folder("eom", str(b))["kind"] == "moved"
    x = place_without_its_mark(tmp_path, "plain")
    kept, record = tree(x), record_bytes()
    answered = bf.settle(P, "moved", "yes", str(x))
    assert answered.get("kind") == "which" and answered.get("then") == "moved" and "next" not in answered and "error" not in answered, answered
    assert {(item["id"], item["folder"]) for item in answered["businesses"]} == {(ida, old_a), (idb, old_b)}
    assert tree(x) == kept and record_bytes() == record
    asked = bf.settle(P, "moved", "yes", str(x), business=idb)
    assert asked["kind"] == "moved" and asked["id"] == idb and asked["ask"] == bf.MOVED_UNMARKED_ASK.format(folder=real(x), old=old_b)
    done = bf.settle(P, "moved", "yes", str(x), business=idb)
    assert done["moved"] is True and done["id"] == idb
    after = {one["id"]: one for one in bf.businesses()}
    assert len(after) == 2 and after[idb]["folder"] == real(x) and after[ida]["folder"] == old_a and after[ida]["moved"] == []


def test_a_moved_answer_to_the_folder_of_another_recorded_business_that_lost_its_mark_is_taken_and_nothing_is_written(home, tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    shutil.rmtree(a)
    (b / "coreforged" / ".business.json").unlink()
    assert bf.business_folder("eom", str(a))["kind"] == "moved"
    kept, record = tree(b), record_bytes()
    answered = bf.settle(P, "moved", "yes", str(b), business=ida)
    assert answered == {"error": bf.TAKEN.format(folder=real(b)), "files": {}}, answered
    assert tree(b) == kept and record_bytes() == record


def test_a_moved_answer_naming_a_business_when_the_place_holds_another_businesss_mark_is_refused_and_nothing_is_written(home, tmp_path):
    a, b, new = tmp_path / "A", tmp_path / "B", tmp_path / "NewB"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    old_b = real(b)
    os.rename(b, new)  # B moved, and the owner names A
    kept, record = tree(new), record_bytes()
    answered = bf.settle(P, "moved", "yes", str(new), business=ida)
    assert answered == {"error": bf.OTHERS_MARK.format(folder=real(new), other=old_b), "files": {}}, answered
    assert tree(new) == kept and record_bytes() == record


def test_a_moved_yes_for_a_business_whose_question_is_not_open_changes_nothing_and_opens_it(home, tmp_path):
    biz = tmp_path / "A"
    make(P, biz)
    old = real(biz)
    shutil.rmtree(biz)  # nobody has asked about it
    x = place_without_its_mark(tmp_path, "plain")
    kept, record = tree(x), record_bytes()
    answered = bf.settle(P, "moved", "yes", str(x))
    assert answered.get("kind") == "moved" and "ask" in answered and answered.get("noted") is True and answered.get("open") is False, answered
    assert tree(x) == kept and record_bytes() == record
    assert bf.settle(P, "moved", "yes", str(x))["ask"] == bf.MOVED_UNMARKED_ASK.format(folder=real(x), old=old)


def test_a_moved_answer_to_a_place_that_is_not_there_is_not_a_folder_and_nothing_is_made(home, tmp_path):
    gone_business(tmp_path)
    nope = tmp_path / "Nope"
    record = record_bytes()
    answered = bf.settle(P, "moved", "yes", str(nope))
    assert answered == {"error": bf.NOT_A_FOLDER.format(folder=real(nope)), "files": {}}, answered
    assert not nope.exists() and record_bytes() == record


def test_a_record_that_can_not_be_written_undoes_the_mark_the_move_put_in_and_the_yes_is_used_up(home, tmp_path, monkeypatch):
    a, old, ida = gone_business(tmp_path)
    x = place_without_its_mark(tmp_path, "plain")
    assert bf.settle(P, "moved", "yes", str(x)).get("kind") == "moved"
    kept, record = tree(x), record_bytes()
    with monkeypatch.context() as patch:
        fail_the_record_replace(patch)
        answered = bf.settle(P, "moved", "yes", str(x))
    assert "error" in answered and "next" not in answered and record_bytes() == record, answered
    assert tree(x) == kept and not (x / "coreforged").exists()  # the mark, and the coreforged folder made for it, are taken away again
    again = bf.settle(P, "moved", "yes", str(x))  # the yes was used up: a new question, and nothing is changed
    assert again.get("ask") == bf.MOVED_UNMARKED_ASK.format(folder=real(x), old=old) and record_bytes() == record


def test_a_recorded_folder_that_is_there_without_its_mark_can_be_moved_by_an_answer_naming_an_unmarked_place(home, tmp_path):
    biz = tmp_path / "Biz"
    ida = make(P, biz)["id"]
    old = real(biz)
    (biz / "coreforged" / ".business.json").unlink()
    assert bf.business_folder(P)["kind"] == "mark"
    x = place_without_its_mark(tmp_path, "plain")
    assert bf.settle(P, "moved", "yes", str(x))["ask"] == bf.MOVED_UNMARKED_ASK.format(folder=real(x), old=old)
    done = bf.settle(P, "moved", "yes", str(x))
    assert done.get("moved") is True and done["id"] == ida and bf.read_record()["businesses"][0]["folder"] == real(x)


def test_a_moved_answer_naming_the_recorded_folder_that_is_there_without_its_mark_is_the_mark_question(home, tmp_path):
    biz = tmp_path / "Biz"
    ida = make(P, biz)["id"]
    (biz / "coreforged" / ".business.json").unlink()
    assert bf.business_folder(P)["kind"] == "mark"
    kept, record = tree(biz), record_bytes()
    answered = bf.settle(P, "moved", "yes", str(biz))
    assert answered.get("kind") == "mark" and answered.get("id") == ida and "next" not in answered, answered
    assert tree(biz) == kept and record_bytes() == record


# --- LOW 4: the another question and its yes for a folder that is not there yet -------------------------------------------------------


def test_the_another_question_for_a_folder_that_is_not_there_yet_says_the_yes_makes_the_folder_itself(home, tmp_path):
    a, x, y, z = tmp_path / "A", tmp_path / "New", tmp_path / "New2", tmp_path / "There"
    make(P, a)
    one = bf.business_folder(P, str(x))
    assert one["kind"] == "another" and not x.exists()
    assert one["ask"] == bf.ANOTHER_ASK_NEW.format(recorded=real(a), folder=real(x))
    for part in (f"I will make {real(x)}", "coreforged folder", "mark file", "blank Brand Card", "It is not there yet"):
        assert part in one["ask"], part
    done = bf.settle(P, "another", "yes", str(x))
    assert done["made_project"] is True and done["next"] == bf.ANOTHER_DONE_NEW.format(folder=real(x), card=done["card"])
    assert f"I made {real(x)}" in done["next"] and "blank Brand Card" in done["next"]
    two = bf.business_folder(P, str(y))
    assert two["ask"] == bf.ANOTHER_ASK_MANY_NEW.format(recorded=f"{real(a)} and {real(x)}", folder=real(y))
    assert "It is not there yet" in two["ask"] and f"I will make {real(y)}" in two["ask"]
    z.mkdir()  # a folder that is there, with no mark: another business or a mistake, and no moved (S19-R2g)
    assert bf.business_folder(P, str(z))["ask"] == bf.ANOTHER_ASK_MANY_UNMARKED.format(recorded=f"{real(a)} and {real(x)}", folder=real(z))
    assert bf.settle(P, "another", "yes", str(z))["next"] == bf.ANOTHER_DONE.format(folder=real(z), card=bf.card_places(real(z))[0])


# --- LOW 5: a mark yes that finds another recorded business's mark --------------------------------------------------------------------


def test_a_mark_yes_that_finds_another_recorded_businesss_mark_names_that_businesss_folder_and_replaces_nothing(home, tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    ida, idb = make(P, a)["id"], make(P, b)["id"]
    (a / "coreforged" / ".business.json").write_text(json.dumps({"id": idb, "at": "2026-01-01T00:00:00Z"}), encoding="utf-8")
    shutil.rmtree(b)  # B's own folder is gone, so the mark in A may be B's, moved there: the one case a mark yes still refuses
    asked = bf.business_folder(P, str(a))
    assert asked["kind"] == "mark" and asked["id"] == ida
    kept, record = tree(a), record_bytes()
    answered = bf.settle(P, "mark", "yes", None, business=ida)
    assert answered == {"error": bf.MARK_OTHERS.format(folder=real(a), other=real(b)), "files": {}}, answered
    assert tree(a) == kept and record_bytes() == record  # nothing was replaced
    assert bf._ask_get(bf._business_key(ida)) is not None  # and the question is still open
