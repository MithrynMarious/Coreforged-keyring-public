# INTENT: code does put NOT_A_YES and NO_QUESTION under comments with no [needs his yes] mark; check expects a mark directly above each; spec says his yes sheet of 2026-12-05 approved both (Y-534, Y-535), so the copy expects no mark above either
"""S19-R2f: NOT_A_YES and NO_QUESTION in his new words (his yes at 21:10:52, "Yes, these words" and "Yes, 'That reply came'"). Written before the code.

INTENT: code does end NOT_A_YES with "ask the owner again, and call again with owner_yes set to what they say." and begin NO_QUESTION with "That yes came when", with one mark above the pair; check expects (no merged test pins either sentence beyond NOT_A_YES's first, which stays); spec says (his yes at 21:10:52, from CipherWard's S19-R5b, R5c and R2e check, findings 2 and 4): NOT_A_YES keeps its first sentence and from "is still open:" reads "ask the owner again for a plain yes or no, and call again with owner_yes set to what they say.", NO_QUESTION begins "That reply came when" with the rest unchanged, and each carries its own [needs his yes] mark. Every folder is made up.
"""
import os
from pathlib import Path

from coreforged_mcp import cfmcp_business_folder as bf

REAL_EXPANDUSER = os.path.expanduser  # before any fixture changes it
KIT = "business-plan"

NEW_NOT_A_YES = ("That reply was not taken as a yes, so nothing was changed. The question about {folder} is still open: ask the owner "
                 "again for a plain yes or no, and call again with owner_yes set to what they say.")
NEW_NO_QUESTION = ("That reply came when no question about {folder} was open (it may have been more than 24 hours ago), so nothing was "
                   "changed. The question is open now: ask the owner, and call again with owner_yes set to what they say.")


def world(tmp_path, monkeypatch):
    root = tmp_path / "w"
    home, biz = root / "home", root / "biz"
    home.mkdir(parents=True)
    biz.mkdir(parents=True)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else REAL_EXPANDUSER(p))
    return home, biz


def record_first(biz, name="one"):
    place = biz / name
    assert bf.business_folder(KIT, str(place))["kind"] == "first"
    done = bf.settle(KIT, "first", "yes", str(place))
    assert "error" not in done, done
    return place, done["id"]


def test_the_two_sentences_are_his_words_and_each_carries_its_own_mark_above_it():
    assert bf.NOT_A_YES == NEW_NOT_A_YES
    assert bf.NO_QUESTION == NEW_NO_QUESTION
    assert bf.NOT_A_YES.startswith("That reply was not taken as a yes, so nothing was changed. The question about {folder} is still open:")  # the first sentence stays
    assert bf.NO_QUESTION.startswith("That reply came when no question about {folder} was open") and "That yes came" not in bf.NO_QUESTION
    source = Path(bf.__file__).read_text(encoding="utf-8").splitlines()
    for name in ("NOT_A_YES", "NO_QUESTION"):
        at = next(i for i, line in enumerate(source) if line.startswith(name + " = "))
        assert "[needs his yes]" not in source[at - 1], name  # his yes of 2026-12-05 took the mark off each
    assert "NOT_A_YES" in bf.OWNER_WORDS and "NO_QUESTION" in bf.OWNER_WORDS


def test_a_reply_that_is_not_a_yes_comes_back_with_the_new_clause_that_asks_for_a_plain_yes_or_no(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    record_first(biz)
    other = biz / "another_place"
    assert bf.business_folder(KIT, str(other))["kind"] == "another"
    said = bf.settle(KIT, "another", "yes, it is another business", str(other))
    place = os.path.realpath(other)
    assert said["ask"] == NEW_NOT_A_YES.format(folder=place) and said["kind"] == "another" and said["open"] is True, said
    assert said["ask"].endswith("ask the owner again for a plain yes or no, and call again with owner_yes set to what they say.")
    assert not os.path.exists(place) and len(bf.businesses()) == 1  # nothing was changed


def test_a_yes_with_no_question_open_comes_back_beginning_that_reply_came(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    record_first(biz)
    other = biz / "another_place"
    said = bf.settle(KIT, "another", "yes", str(other))  # no question about this folder was asked
    place = os.path.realpath(other)
    assert said["ask"] == NEW_NO_QUESTION.format(folder=place) and said["noted"] is True and said["open"] is False, said
    assert said["ask"].startswith("That reply came when no question about ") and "That yes came" not in said["ask"]
    assert not os.path.exists(place) and len(bf.businesses()) == 1  # nothing was made, and the question is open for the next yes
    assert bf.settle(KIT, "another", "yes", str(other)).get("folder") == place  # the next yes settles
