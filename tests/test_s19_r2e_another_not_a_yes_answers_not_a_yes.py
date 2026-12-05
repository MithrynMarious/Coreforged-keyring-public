"""S19-R2e: the another question's not-a-yes answers with NOT_A_YES, as every other kind's does (CipherWard's finding 4 on the R5 words round). Written before any code.

INTENT: code does answer settle's another question, when the owner's words are not a yes (even "yes, it is another business"), with NOT_A_YES, keep the question open, and change nothing, as it does for first, adopt, moved, mark and renew; check expects (the merged business folder tests stand, and none pins the kits' own yes check, which stops such words before settle is called); spec says (the lead's brief and CipherWard's finding 4): a not-a-yes to the another question comes back in NOT_A_YES's words with no record, no folder, no mark and no note used up, and a real yes still settles; the rule that reads a yes (read_yes_strict, every word a yes word or filler) is not changed. Every folder is made up.
"""
import json
import os
import shutil
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf

REAL_EXPANDUSER = os.path.expanduser  # before any fixture changes it
KIT = "business-plan"
NOT_YES = ["yes, it is another business", "yes it is another business", "it is another business", "another", "no", "", "yes?", "yes tomorrow", "yes, but only for now"]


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


def record_bytes(home):
    return (home / ".coreforged" / "business" / "folders.json").read_bytes()


def tree(biz):
    return {os.path.relpath(os.path.join(folder, name), biz).replace("\\", "/"): open(os.path.join(folder, name), "rb").read()
            for folder, _dirs, names in os.walk(biz) for name in names}


def notes(home):
    folder = home / ".coreforged" / "business" / "asks"
    return sorted(path.name for path in folder.glob("*.json")) if folder.exists() else []


def not_a_yes(kind, place):
    return {"ask": bf.NOT_A_YES.format(folder=place), "kind": kind, "folder": place, "files": {}, "open": True}


# --- the another question ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("words", NOT_YES)
@pytest.mark.parametrize("place_there", [False, True])
def test_a_reply_that_is_not_a_yes_to_the_another_question_is_answered_with_not_a_yes_keeps_it_open_and_changes_nothing(words, place_there, tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    record_first(biz)
    other = biz / "another_place"
    if place_there:
        other.mkdir()
    assert bf.business_folder(KIT, str(other))["kind"] == "another"  # the kit reads the folder first, as every kit call does
    before_record, before_tree, before_notes = record_bytes(home), tree(biz), notes(home)
    place = os.path.realpath(other)
    said = bf.settle(KIT, "another", words, str(other))
    assert said == not_a_yes("another", place), said  # NOT_A_YES's words, not the question in its own words
    assert record_bytes(home) == before_record and tree(biz) == before_tree  # no record, no folder, no mark
    assert os.path.isdir(other) is place_there and not os.path.exists(os.path.join(place, "coreforged"))
    assert notes(home) == before_notes and bf._ask_get(bf._folder_key(place))["kinds"] == ["another"]  # the question is still open, as it was
    done = bf.settle(KIT, "another", "yes", str(other))  # a real yes still settles
    assert "error" not in done and done["folder"] == place and len(bf.businesses()) == 2 and os.path.isfile(os.path.join(place, "coreforged", bf.MARK))


def test_a_not_a_yes_after_the_kits_read_that_keeps_a_pending_move_leaves_that_move_open_too(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    old, bid = record_first(biz)
    shutil.rmtree(old)
    new = biz / "moved_here"
    new.mkdir()
    assert bf.business_folder(KIT, str(old))["kind"] == "moved"
    assert bf.settle(KIT, "moved", "yes", str(new), bid)["kind"] == "moved"  # the first yes opens the question that names both places
    bf.business_folder(KIT, str(new))  # the kit's own read keeps it
    before_record, before_tree = record_bytes(home), tree(biz)
    said = bf.settle(KIT, "moved", "yes, it moved here", str(new), bid)
    assert said["kind"] == "moved" and said["ask"] == bf.NOT_A_YES.format(folder=os.path.realpath(new)) and said["open"] is True, said
    assert record_bytes(home) == before_record and tree(biz) == before_tree
    done = bf.settle(KIT, "moved", "yes", str(new), bid)  # the owner then says a plain yes
    assert done.get("moved") is True and done["folder"] == os.path.realpath(new)


# --- every other kind answers the same way (what the another question is held to) ----------------------------------------------------


def make_first(biz, monkeypatch):
    return "first", str(biz / "alpha"), None, {}


def make_adopt(biz, monkeypatch):
    place = biz / "beta"
    (place / "coreforged").mkdir(parents=True)
    return "adopt", str(place), None, {}


def make_mark(biz, monkeypatch):
    one, bid = record_first(biz)
    os.remove(one / "coreforged" / bf.MARK)
    return "mark", None, bid, {}


def make_renew(biz, monkeypatch):
    one, bid = record_first(biz)
    shutil.rmtree(one)
    return "renew", None, bid, {}


KINDS = {"first": make_first, "adopt": make_adopt, "mark": make_mark, "renew": make_renew}


@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("words", ["yes, it is a new business", "no"])
def test_every_other_kind_answers_a_not_a_yes_with_not_a_yes_too(kind, words, tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    _, place, bid, _more = KINDS[kind](biz, monkeypatch)
    asked = bf.business_folder(KIT, place) if place else bf.business_folder(KIT)
    assert asked["kind"] in (kind, "moved"), asked
    before_tree, before_notes = tree(biz), notes(home)
    before_record = record_bytes(home) if (home / ".coreforged" / "business" / "folders.json").exists() else None
    said = bf.settle(KIT, kind, words, place, bid) if place else bf.settle(KIT, kind, words, None, bid)
    assert said["ask"].startswith(bf.NOT_A_YES.split("{folder}")[0]) and said["kind"] == kind and said["open"] is True, said
    assert tree(biz) == before_tree and notes(home) == before_notes
    assert (record_bytes(home) if before_record is not None else None) == before_record


# --- the rule that reads a yes is the one it was ---------------------------------------------------------------------------------------


def test_the_rule_that_reads_a_yes_is_not_changed_by_this_round():
    assert bf._is_yes("yes") is True
    assert bf._is_yes("yes, it is another business") is False  # every word must be a yes word or filler: his rule, quoted in the SH entry
    assert bf._is_yes("yes tomorrow") is False and bf._is_yes("") is False and bf._is_yes("yes?") is False
    source = Path(bf.__file__).read_text(encoding="utf-8")
    assert "read_yes_strict(str(words))[0] == \"pass\"" in source
