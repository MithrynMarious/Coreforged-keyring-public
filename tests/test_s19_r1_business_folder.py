# INTENT: code does put each sentence in OWNER_WORDS under a comment that no longer carries the [needs his yes] mark; check expects the mark in that comment until he signs; spec says he signed them on his yes sheet of 2026-12-05 (Y-519 to Y-559), so the copy expects the comment above each with no mark
# The header before this copy: code does (1) tell a recorded folder that is gone from one that is there without its mark, asking the second a question of its own (kind mark, UNMARKED_ASK) where the first is asked MOVED_ASK (kind moved), and (2) answer a moved answer that names a place holding no mark with one question that names both places (kind moved, MOVED_UNMARKED_ASK), never the adopt question; check expects (1) a mark that is gone and a mark that holds another id both to ask kind moved, and (2) a moved answer to a place with no mark to be the adopt question (kind adopt); spec says his words of 2026-12-03 22:27:14, "unless it gets moved in which case the user should provide the new folder location", read by CipherWard's S19-R1b judgment (item 7): a move to an unmarked place moves the same business and is never an adopt, and a folder there without its mark is its own question, not the one for a folder that is gone.
"""S-19 round R1: the business folder record (cfmcp_business_folder), written before the code.

One record of where the business's files live, ~/.coreforged/business/folders.json, read by every kit through business_folder() and
changed only through settle(), only on the owner's yes. R1 owns these of the story's 16 criteria, each with a test below:
AC-1 (the record's home, private, atomic, a file that won't parse is no record), AC-3 (the first folder: ask once, the yes makes
coreforged/, the mark and a blank Brand Card at the top, a no makes and records nothing), AC-4 (adopt), AC-5 (the place rules, yes or
no), AC-6 (another folder), AC-7 (moved), AC-8 (deleted), AC-10 (more than one business), AC-14 (kept local: this module's half),
AC-15 (every owner-facing sentence carries the mark in code), and the module's half of AC-9 (a card that equals the template is no
card yet). AC-2, AC-9's readers, AC-11, AC-12, AC-13 and AC-16 are the kits', the menu's and on_record's rounds (R2a to R5).

Every test runs on a scratch HOME and never touches the real one.
"""
import ast
import glob
import hashlib
import os
import re
import shutil
import sys
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf

SOURCE = Path(bf.__file__)
KIT_BPB = Path("C:/CrystallineCity/worktrees/s19/claudecode/foundryline/work-tools/business-plan/tools/brand_card.py")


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
    """Every file under a folder, as {relative path: sha256 of its bytes}."""
    found = {}
    for here, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(here, name)
            found[os.path.relpath(path, folder)] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return found


def record_bytes():
    path = bf.record_path()
    return Path(path).read_bytes() if os.path.isfile(path) else None


def make(product, biz):
    """Ask, then say yes: the business folder made at biz, as the first yes does it."""
    asked = bf.business_folder(product, str(biz))
    assert asked["kind"] == "first", asked
    return bf.settle(product, "first", "yes", str(biz))


def adopt(product, biz):
    asked = bf.business_folder(product, str(biz))
    assert asked["kind"] == "adopt", asked
    return bf.settle(product, "adopt", "yes", str(biz))


def make_link(link, target):
    """A link to target: a symlink, or on Windows a junction (which needs no special right)."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        except (ImportError, AttributeError, OSError):
            pytest.skip("this account can't make a link or a junction")


# --- AC-1: the record's home ----------------------------------------------------------------------------------------------------------


def test_ac1_the_record_lives_in_the_business_folder_of_the_coreforged_home_with_the_shape_the_design_gives(home, tmp_path):
    make("business-plan", tmp_path / "Biz")
    path = Path(bf.record_path())
    assert path == home / ".coreforged" / "business" / "folders.json"
    data = bf.read_record()
    assert data["version"] == 1 and len(data["businesses"]) == 1
    one = data["businesses"][0]
    assert set(one) == {"id", "folder", "made_by", "source", "at", "moved", "renewed_at"}
    assert one["folder"] == real(tmp_path / "Biz") and one["made_by"] == "business-plan" and one["source"] == "made"
    assert one["moved"] == [] and one["renewed_at"] is None


@pytest.mark.skipif(os.name == "nt", reason="the platform does not give 0o700 and 0o600")
def test_ac1_the_folder_is_private_and_the_file_too(home, tmp_path):
    make("business-plan", tmp_path / "Biz")
    assert (Path(bf.record_path()).stat().st_mode & 0o777) == 0o600
    assert (Path(bf.record_folder()).stat().st_mode & 0o777) == 0o700


def test_ac1_a_write_is_atomic_and_leaves_no_temporary_file_and_runs_under_the_gateways_lock(home, tmp_path, monkeypatch):
    held = []
    real_lock = bf.journey_lock

    def spy(path):
        held.append(path)
        return real_lock(path)

    monkeypatch.setattr(bf, "journey_lock", spy)
    make("business-plan", tmp_path / "Biz")
    assert held and all(path == bf.record_path() for path in held)
    assert [name for name in os.listdir(bf.record_folder()) if name.endswith(".tmp")] == []


def test_ac1_a_file_that_will_not_parse_is_no_record_and_the_owner_is_asked_again_and_a_backup_is_never_used(home, tmp_path):
    biz = tmp_path / "Biz"
    make("business-plan", biz)
    shutil.copyfile(bf.record_path(), bf.record_path() + ".bak")
    Path(bf.record_path()).write_text("{ not json", encoding="utf-8")
    assert bf.read_record() is None
    assert bf.business_folder("financial-foundation")["kind"] == "where"
    assert bf.business_folder("financial-foundation", str(biz))["kind"] == "adopt"  # coreforged/ is there, and no record is
    assert Path(bf.record_path()).read_text(encoding="utf-8") == "{ not json"  # nothing rebuilt it, from the backup or anything else


@pytest.mark.parametrize("text", ['{"version": 2, "businesses": []}', '{"version": 1, "businesses": {}}', '[]',
                                  '{"version": 1, "businesses": [{"id": "x", "folder": "relative/path"}]}',
                                  '{"version": 1, "businesses": [{"folder": "C:/x"}]}'])
def test_ac1_a_record_of_the_wrong_shape_is_no_record(home, text):
    os.makedirs(bf.record_folder())
    Path(bf.record_path()).write_text(text, encoding="utf-8")
    assert bf.read_record() is None and bf.business_folder("business-plan")["kind"] == "where"


# --- AC-3: the first folder ------------------------------------------------------------------------------------------------------------


def test_ac3_with_no_record_and_no_coreforged_the_first_tool_asks_once_and_makes_nothing_before_the_yes(home, tmp_path):
    biz = tmp_path / "NewBiz"
    asked = bf.business_folder("financial-foundation", str(biz))
    assert asked["kind"] == "first" and real(biz) in asked["ask"] and "blank Brand Card" in asked["ask"]
    assert not biz.exists() and record_bytes() is None


def test_ac3_a_reply_that_is_not_a_yes_makes_and_records_nothing_and_the_question_stays_open(home, tmp_path):
    biz = tmp_path / "NewBiz"
    bf.business_folder("business-plan", str(biz))
    for words in ("let me think about it", "no", ""):
        answered = bf.settle("business-plan", "first", words, str(biz))
        assert "ask" in answered and not biz.exists() and record_bytes() is None
    assert bf.settle("business-plan", "first", "yes", str(biz))["folder"] == real(biz)  # the question was still open


def test_ac3_a_yes_with_no_question_open_makes_nothing_and_opens_the_question(home, tmp_path):
    biz = tmp_path / "NewBiz"
    unasked = bf.settle("business-plan", "first", "yes", str(biz))
    assert "ask" in unasked and not biz.exists() and record_bytes() is None
    assert bf.settle("business-plan", "first", "yes", str(biz))["made"] is True


def test_ac3_a_question_lapses_after_24_hours(home, tmp_path, monkeypatch):
    biz = tmp_path / "NewBiz"
    bf.business_folder("business-plan", str(biz))
    later = bf._now() + 25 * 60 * 60 * 10 ** 9
    monkeypatch.setattr(bf, "_now", lambda: later)
    assert "ask" in bf.settle("business-plan", "first", "yes", str(biz)) and not biz.exists()


def test_ac3_the_first_yes_makes_coreforged_the_mark_and_a_blank_card_at_the_top_and_records_the_folder(home, tmp_path):
    biz = tmp_path / "NewBiz"
    done = make("business-plan", biz)
    assert done["made"] is True and done["made_project"] is True and done["next"] == bf.FIRST_DONE.format(folder=real(biz), card=done["card"])
    root = Path(real(biz)) / "coreforged"
    assert done["card"] == str(root / "brand_card.md")
    assert bf.is_blank_card((root / "brand_card.md").read_text(encoding="utf-8"))
    mark = bf._read_mark(real(biz))
    assert mark["id"] == done["id"] == bf.read_record()["businesses"][0]["id"]
    assert sorted(p.name for p in root.iterdir()) == [".business.json", "brand_card.md"]  # no business-plan/ folder for a card's sake


def test_ac3_after_a_yes_in_one_product_another_asks_nothing(home, tmp_path):
    biz = tmp_path / "NewBiz"
    make("financial-foundation", biz)
    for product in ("business-plan", "eom", "financial-foundation"):
        assert bf.business_folder(product) == {"folder": real(biz), "id": bf.read_record()["businesses"][0]["id"], "source": "record"}


def test_ac3_a_project_folder_whose_parent_is_there_is_made_with_it_on_one_yes(home, tmp_path):
    biz = tmp_path / "NewBiz"
    asked = bf.business_folder("business-plan", str(biz))
    assert "May I make" in asked["ask"] and "coreforged" in asked["ask"]
    assert make_after(biz)["made_project"] is True and (biz / "coreforged").is_dir()


def make_after(biz):
    return bf.settle("business-plan", "first", "yes", str(biz))


def test_ac3_a_project_folder_that_is_there_without_coreforged_is_asked_about_too(home, tmp_path):
    biz = tmp_path / "Biz"
    biz.mkdir()
    done = make("business-plan", biz)
    assert done["made_project"] is False and (biz / "coreforged" / "brand_card.md").is_file()


def test_ac3_no_folder_given_and_none_on_record_asks_where(home):
    asked = bf.business_folder("business-plan")
    assert asked["kind"] == "where" and asked["ask"] == bf.WHERE_ASK and record_bytes() is None


# --- AC-4: adopt -----------------------------------------------------------------------------------------------------------------------


def test_ac4_a_coreforged_folder_that_is_not_on_record_gets_one_question_and_the_yes_changes_none_of_its_files(home, tmp_path):
    biz = tmp_path / "Biz"
    (biz / "coreforged" / "business-plan").mkdir(parents=True)
    (biz / "coreforged" / "business-plan" / "ideas.csv").write_bytes(b"a,b\r\n1,2\r\n")
    (biz / "coreforged" / "brand_card.md").write_text("# Brand Card\n\nMy own card.\n", encoding="utf-8", newline="\n")
    (biz / "notes.txt").write_bytes(b"the owner's file\n")
    before = tree(biz)
    asked = bf.business_folder("business-plan", str(biz))
    assert asked["kind"] == "adopt" and real(biz) in asked["ask"] and tree(biz) == before and record_bytes() is None
    done = bf.settle("business-plan", "adopt", "yes", str(biz))
    assert done["made"] is False and done["next"] == bf.ADOPT_DONE.format(folder=real(biz))
    after = tree(biz)
    assert {name: digest for name, digest in after.items() if name != os.path.join("coreforged", ".business.json")} == before
    assert bf.read_record()["businesses"][0]["source"] == "adopted"


def test_ac4_an_adopted_folder_gets_no_blank_card_and_a_no_adopts_nothing(home, tmp_path):
    biz = tmp_path / "Biz"
    (biz / "coreforged").mkdir(parents=True)
    bf.business_folder("eom", str(biz))
    assert "ask" in bf.settle("eom", "adopt", "not now", str(biz)) and record_bytes() is None
    bf.settle("eom", "adopt", "yes", str(biz))
    assert not (biz / "coreforged" / "brand_card.md").exists()


# --- AC-5: the place rules, yes or no ---------------------------------------------------------------------------------------------------


@pytest.fixture
def places(home, tmp_path, monkeypatch):
    found = {"the profile folder": str(home), "a drive root": os.path.abspath(os.sep)}
    volume = tmp_path / "volume"
    volume.mkdir()
    found["the top of a volume"] = str(volume)
    monkeypatch.setattr(os.path, "ismount", lambda path: os.path.normcase(str(path)) == os.path.normcase(str(volume)) or os.path.dirname(str(path)) == str(path))
    install = home / "CoreForged"
    install.mkdir()
    found["a folder named coreforged"] = str(install)
    inside = tmp_path / "Proj" / "coreforged" / "business-plan"
    inside.mkdir(parents=True)
    found["a product's folder inside coreforged"] = str(inside)
    deeper = tmp_path / "Proj" / "coreforged" / "business-plan" / "sub"
    deeper.mkdir()
    found["a folder inside a used coreforged"] = str(deeper)
    return found


@pytest.mark.parametrize("which", ["the profile folder", "a drive root", "the top of a volume", "a folder named coreforged",
                                   "a product's folder inside coreforged", "a folder inside a used coreforged"])
def test_ac5_a_place_that_is_never_a_business_folder_is_refused_for_the_ask_and_for_the_yes(places, which):
    given = places[which]
    assert "error" in bf.business_folder("business-plan", given)
    for kind in ("first", "adopt", "another"):
        for words in ("", "yes"):
            assert "error" in bf.settle("business-plan", kind, words, given), (kind, words)
    assert record_bytes() is None


def test_ac5_a_link_is_refused_as_the_business_folder_and_as_its_coreforged_folder(home, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    link = tmp_path / "linked"
    make_link(link, elsewhere)
    assert "error" in bf.business_folder("business-plan", str(link)) and list(elsewhere.iterdir()) == []
    biz = tmp_path / "Biz"
    biz.mkdir()
    make_link(biz / "coreforged", elsewhere)
    assert "error" in bf.business_folder("business-plan", str(biz)) and list(elsewhere.iterdir()) == []


def test_ac5_given_the_install_folder_in_the_home_the_home_folder_is_never_suggested_and_the_owner_is_asked_where(places, home):
    error = bf.business_folder("business-plan", places["a folder named coreforged"])["error"]
    assert "Pass " not in error and f"Pass {home}" not in error and bf.WHERE_ASK in error


def test_ac5_an_ordinary_parent_is_still_the_one_to_pass(home, tmp_path):
    (tmp_path / "Work" / "CoreForged").mkdir(parents=True)
    error = bf.business_folder("business-plan", str(tmp_path / "Work" / "CoreForged"))["error"]
    assert f"Pass {real(tmp_path / 'Work')} instead" in error


def test_ac5_a_relative_path_a_file_and_a_project_under_a_missing_folder_are_refused_and_nothing_is_made(home, tmp_path):
    afile = tmp_path / "afile"
    afile.write_text("x", encoding="utf-8")
    for given in ("relative/path", str(afile), str(tmp_path / "NoParent" / "Biz")):
        assert "error" in bf.business_folder("business-plan", given)
        assert "error" in bf.settle("business-plan", "first", "yes", given)
    assert not (tmp_path / "NoParent").exists() and afile.read_text(encoding="utf-8") == "x" and record_bytes() is None


# --- AC-6: another folder -------------------------------------------------------------------------------------------------------------


def test_ac6_a_folder_that_is_not_on_record_is_never_written_before_the_yes_and_the_ask_names_both_folders(home, tmp_path):
    first, second = tmp_path / "A", tmp_path / "B"
    make("business-plan", first)
    second.mkdir()
    (second / "keep.txt").write_text("x", encoding="utf-8")
    before_first, before_second, before_record = tree(first), tree(second), record_bytes()
    asked = bf.business_folder("financial-foundation", str(second))
    assert asked["kind"] == "another" and real(first) in asked["ask"] and real(second) in asked["ask"] and asked["holds_mark"] is False
    assert bf.settle("financial-foundation", "another", "maybe", str(second))["files"] == {}
    assert (tree(first), tree(second), record_bytes()) == (before_first, before_second, before_record)


def test_ac6_the_yes_to_another_business_adds_it_and_makes_its_folder(home, tmp_path):
    make("business-plan", tmp_path / "A")
    bf.business_folder("business-plan", str(tmp_path / "B"))
    done = bf.settle("business-plan", "another", "yes", str(tmp_path / "B"))
    assert done["next"] == bf.FIRST_DONE.format(folder=real(tmp_path / "B"), card=done["card"]) or "another" in done["source"]
    folders = [one["folder"] for one in bf.read_record()["businesses"]]
    assert folders == [real(tmp_path / "A"), real(tmp_path / "B")] and (tmp_path / "B" / "coreforged" / "brand_card.md").is_file()


def test_ac6_a_folder_that_is_on_record_given_again_is_the_business_and_asks_nothing(home, tmp_path):
    biz = tmp_path / "A"
    done = make("business-plan", biz)
    assert bf.business_folder("eom", str(biz)) == {"folder": real(biz), "id": done["id"], "source": "record"}


# --- AC-7: moved ------------------------------------------------------------------------------------------------------------------------


def moved_business(tmp_path):
    old = tmp_path / "Old"
    done = make("business-plan", old)
    new = tmp_path / "New"
    os.rename(old, new)
    return done, real(tmp_path / "Old"), real(new)


def test_ac7_a_recorded_folder_that_is_not_there_gets_the_one_question_in_his_words_and_nothing_is_written(home, tmp_path, monkeypatch):
    done, old, new = moved_business(tmp_path)
    before, record = tree(new), record_bytes()

    def forbidden(*args, **kwargs):
        raise AssertionError("the disk was searched")

    with monkeypatch.context() as patch:  # while it runs, a search of the disk would fail the test
        patch.setattr(os, "walk", forbidden)
        patch.setattr(glob, "glob", forbidden)
        patch.setattr(glob, "iglob", forbidden)
        asked = bf.business_folder("financial-foundation")
        assert asked["kind"] == "moved" and asked["ask"] == bf.MOVED_ASK.format(folder=old) and asked["folder"] == old
        assert asked["ask"] == f"Your business folder isn't at {old} any more. If you moved it, tell me where it is now. If it's gone, I can make a new one."
    assert tree(new) == before and record_bytes() == record


def test_ac7_a_new_place_that_holds_the_mark_changes_the_record_on_the_yes_and_keeps_the_old_place(home, tmp_path):
    done, old, new = moved_business(tmp_path)
    bf.business_folder("business-plan")
    before_tree, before_record = tree(new), record_bytes()
    for words in ("not yet", "", "maybe"):
        answered = bf.settle("business-plan", "moved", words, new)
        assert "ask" in answered and record_bytes() == before_record  # no re-pointing without a yes
    fixed = bf.settle("business-plan", "moved", "yes", new)
    one = bf.read_record()["businesses"][0]
    assert fixed["moved"] is True and one["folder"] == new and one["id"] == done["id"]
    assert [item["from"] for item in one["moved"]] == [old] and fixed["next"] == bf.MOVED_DONE.format(folder=new, old=old)
    assert tree(new) == before_tree  # nothing was written in the place given
    assert bf.business_folder("eom") == {"folder": new, "id": done["id"], "source": "record"}


def test_ac7_a_yes_with_no_question_open_does_not_re_point_the_record(home, tmp_path):
    done, old, new = moved_business(tmp_path)
    before = record_bytes()
    answered = bf.settle("business-plan", "moved", "yes", new)
    assert "ask" in answered and record_bytes() == before and bf.read_record()["businesses"][0]["folder"] == old


def test_ac7_a_new_place_with_no_mark_is_the_moved_question_naming_both_places_and_changes_nothing(home, tmp_path):
    done, old, new = moved_business(tmp_path)
    other = tmp_path / "Other"
    (other / "coreforged").mkdir(parents=True)
    bf.business_folder("business-plan")
    before = record_bytes()
    answered = bf.settle("business-plan", "moved", "yes", str(other))
    assert answered["kind"] == "moved" and answered["ask"] == bf.MOVED_UNMARKED_ASK.format(folder=real(other), old=old)
    assert record_bytes() == before and not (other / "coreforged" / ".business.json").exists()


def test_ac7_a_mark_that_holds_another_id_counts_as_missing(home, tmp_path):
    biz = tmp_path / "Biz"
    make("business-plan", biz)
    Path(biz / "coreforged" / ".business.json").write_text('{"id": "b-other", "at": "2026-01-01T00:00:00Z"}', encoding="utf-8")
    assert bf.business_folder("business-plan")["kind"] == "mark"
    (biz / "coreforged" / ".business.json").unlink()
    assert bf.business_folder("business-plan")["kind"] == "mark"


def test_ac7_the_folder_given_that_holds_the_records_mark_is_asked_about_as_moved_too(home, tmp_path):
    done, old, new = moved_business(tmp_path)
    asked = bf.business_folder("business-plan", new)
    assert asked["kind"] == "another" and asked["holds_mark"] is True and bf.ANOTHER_HOLDS in asked["ask"]
    fixed = bf.settle("business-plan", "moved", "yes", new)
    assert fixed["moved"] is True and bf.read_record()["businesses"][0]["folder"] == new


# --- AC-8: deleted ----------------------------------------------------------------------------------------------------------------------


def test_ac8_on_it_is_gone_and_a_yes_a_new_folder_is_made_at_the_same_place_with_the_same_id_and_a_blank_card_and_the_sentence(home, tmp_path):
    biz = tmp_path / "Biz"
    done = make("business-plan", biz)
    shutil.rmtree(biz)
    asked = bf.business_folder("business-plan")
    assert asked["kind"] == "moved"
    assert bf.settle("business-plan", "renew", "not yet")["ask"] and not biz.exists()  # without the yes nothing is made
    answered = bf.settle("business-plan", "renew", "yes")
    assert answered["next"] == bf.RENEW_DONE.format(folder=real(biz))
    assert answered["next"] == f"I made a new business folder at {real(biz)}. What your products had saved in the old one is gone, so some of their sections may need doing again."
    mark = bf._read_mark(real(biz))
    one = bf.read_record()["businesses"][0]
    assert mark["id"] == done["id"] == one["id"] and one["folder"] == real(biz) and one["renewed_at"]
    assert bf.is_blank_card((biz / "coreforged" / "brand_card.md").read_text(encoding="utf-8"))
    assert bf.business_folder("eom")["folder"] == real(biz)


def test_ac8_when_the_folder_above_is_gone_too_the_owner_is_asked_where_and_nothing_is_made_until_they_say(home, tmp_path):
    parent = tmp_path / "Gone"
    parent.mkdir()
    biz = parent / "Biz"
    done = make("business-plan", biz)
    shutil.rmtree(parent)
    bf.business_folder("business-plan")
    asked = bf.settle("business-plan", "renew", "yes")
    assert asked["ask"] == bf.RENEW_WHERE_ASK.format(folder=real(biz)) and not parent.exists()
    place = tmp_path / "NewPlace"
    made = bf.settle("business-plan", "renew", "yes", str(place))
    one = bf.read_record()["businesses"][0]
    assert made["renewed"] is True and one["folder"] == real(place) and one["id"] == done["id"] and [m["from"] for m in one["moved"]] == [real(biz)]
    assert bf._read_mark(real(place))["id"] == done["id"]


def test_ac8_a_renew_without_an_open_question_makes_nothing(home, tmp_path):
    biz = tmp_path / "Biz"
    make("business-plan", biz)
    shutil.rmtree(biz)
    answered = bf.settle("business-plan", "renew", "yes")
    assert "ask" in answered and not biz.exists()


# --- AC-10: more than one business ---------------------------------------------------------------------------------------------------


def test_ac10_with_two_businesses_and_no_folder_the_tool_asks_which_and_never_picks_by_recency(home, tmp_path):
    first, second = tmp_path / "A", tmp_path / "B"
    make("business-plan", first)
    bf.business_folder("business-plan", str(second))
    bf.settle("business-plan", "another", "yes", str(second))
    asked = bf.business_folder("eom")
    assert asked["kind"] == "which" and real(first) in asked["ask"] and real(second) in asked["ask"]
    os.utime(first, None)  # the first is now the newer by touch: still no pick
    (first / "coreforged" / "touch.txt").write_text("x", encoding="utf-8")
    assert bf.business_folder("eom")["kind"] == "which"
    assert bf.business_folder("eom", str(first))["folder"] == real(first)
    assert bf.business_folder("eom", str(second))["folder"] == real(second)


# --- AC-9 (this module's half), AC-14 and AC-15 -----------------------------------------------------------------------------------


def test_ac9_a_card_that_equals_the_template_is_no_card_yet_and_one_with_a_word_filled_in_is():
    assert bf.is_blank_card(bf.BRAND_CARD_TEMPLATE)
    assert bf.is_blank_card(bf.BRAND_CARD_TEMPLATE.replace("\n", "\r\n")) and bf.is_blank_card(bf.BRAND_CARD_TEMPLATE + "\n\n  ")
    assert not bf.is_blank_card(bf.BRAND_CARD_TEMPLATE.replace("## Proof\n", "## Proof\nTen years.\n"))
    assert not bf.is_blank_card(None) and not bf.is_blank_card("")


def test_ac9_the_template_is_the_business_plan_kits_template_word_for_word():
    if not KIT_BPB.is_file():
        pytest.skip("the kit checkout is not beside this one")
    tree_ = ast.parse(KIT_BPB.read_text(encoding="utf-8"))
    kit = next(node.value.value for node in tree_.body if isinstance(node, ast.Assign) and node.targets[0].id == "TEMPLATE")
    assert bf.BRAND_CARD_TEMPLATE == kit


def test_ac9_the_card_places_are_the_top_first_and_then_the_two_old_ones():
    root = os.path.join("X", "coreforged")
    assert bf.card_places("X") == (os.path.join(root, "brand_card.md"), os.path.join(root, "business-plan", "brand_card.md"),
                                   os.path.join(root, "eom", "brand_card.md"))


def test_ac9_a_blank_card_is_never_made_over_a_card_that_is_there_at_an_old_place(home, tmp_path):
    biz = tmp_path / "Biz"
    (biz / "coreforged" / "business-plan").mkdir(parents=True)
    old = biz / "coreforged" / "business-plan" / "brand_card.md"
    old.write_text("# Brand Card\n\nOld card.\n", encoding="utf-8", newline="\n")
    bf._make_folder(real(biz), "b-test")
    assert not (biz / "coreforged" / "brand_card.md").exists() and old.read_text(encoding="utf-8") == "# Brand Card\n\nOld card.\n"


def test_ac14_the_module_logs_and_sends_nothing():
    source = SOURCE.read_text(encoding="utf-8")
    for word in ("logging", "print(", "urllib", "requests", "socket", "webbrowser", "smtplib"):
        assert word not in source, word


def test_ac14_the_keyring_and_a_product_the_module_does_not_know_neither_read_nor_write_it(home, tmp_path):
    for product in ("keyring", "agent-keyring", "somebody-else"):
        assert "error" in bf.business_folder(product) and "error" in bf.business_folder(product, str(tmp_path / "Biz"))
        assert "error" in bf.settle(product, "first", "yes", str(tmp_path / "Biz"))
    assert record_bytes() is None


def test_a_kind_it_does_not_know_is_refused(home, tmp_path):
    assert "error" in bf.settle("business-plan", "forget", "yes", str(tmp_path / "Biz"))


def test_a_second_yes_after_the_folder_is_recorded_changes_nothing(home, tmp_path):
    biz = tmp_path / "Biz"
    done = make("business-plan", biz)
    before = record_bytes()
    again = bf.settle("financial-foundation", "first", "yes", str(biz))
    assert record_bytes() == before and again.get("id") in (None, done["id"])


def test_ac15_every_owner_facing_sentence_carries_the_mark_in_code_until_he_signs_it():
    lines = SOURCE.read_text(encoding="utf-8").split("\n")
    for name in bf.OWNER_WORDS:
        at = next(i for i, line in enumerate(lines) if re.match(rf"{name}\s*=", line))
        above = at - 1
        while above >= 0 and not lines[above].lstrip().startswith("#"):
            above -= 1
        assert above >= 0 and "[needs his yes]" not in lines[above], f"{name} still has the mark above it"


def test_ac15_the_two_sentences_gauge_wrote_are_his_words_verbatim():
    assert bf.MOVED_ASK.format(folder="{folder}") == "Your business folder isn't at {folder} any more. If you moved it, tell me where it is now. If it's gone, I can make a new one."
    assert bf.RENEW_DONE.format(folder="{folder}") == "I made a new business folder at {folder}. What your products had saved in the old one is gone, so some of their sections may need doing again."
