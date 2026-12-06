# INTENT: code does put the new reason an AI reads (two or more businesses on record, no folder given) under a comment with no [needs his yes] mark; check expects the mark on the line above it; spec says his yes sheet of 2026-12-05 approved it (Y-560), so the copy expects no mark there
"""S-19 round R2a: on_record (bundle S-06a's one reader) reads the business folder record when no folder is given, and names the one Brand Card
at the top of coreforged/ first. Written before the code, and run red first.

AC-12: with no project_dir and one business on record, on_record reads the recorded folder and asks nothing; with two, every file is not_read
with the new token which_business; with none, as today (no_project_folder). A folder given is used as today. on_record still returns no
values and writes nothing: it never calls business_folder, which notes a question.
Q1 (his choice of 2026-12-03, 23:22:16, "Top of the folder (Recommended)"): FILES names coreforged/brand_card.md first and still reads the two
old places (business-plan/ and eom/); no existing card is moved. AC-9: a card equal to the blank template reads as no card.

Every test runs on a scratch HOME and never touches the real one.
"""
import builtins
import calendar
import hashlib
import inspect
import json
import os
import shutil
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf
from coreforged_mcp import cfmcp_buyer as buyer
from coreforged_mcp import cfmcp_on_record as rec

P = "financial-foundation"
CARD_TEXT = "Quiet Harbor Bakery sells rye loaves to the harbor town. MARKER-CARD-9917"
SITE = "https://quiet-harbor-bakery-4821.example/shop"
FIXED = calendar.timegm((2026, 1, 2, 3, 4, 5))
PLACES = {"top": ("coreforged", "brand_card.md"), "business-plan": ("coreforged", "business-plan", "brand_card.md"),
          "eom": ("coreforged", "eom", "brand_card.md")}


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    return folder


def real(path):
    return os.path.realpath(str(path))


def make(biz):
    asked = bf.business_folder(P, str(biz))
    assert asked["kind"] in ("first", "another"), asked
    done = bf.settle(P, asked["kind"], "yes", str(biz))
    assert done.get("id"), done
    return done


def snapshot(*roots):
    """Every file and folder under the roots: its bytes' hash, size and modified time."""
    seen = {}
    for root in roots:
        seen[("root", root)] = os.path.exists(root)
        for folder, dirs, files in os.walk(root):
            for name in dirs:
                seen[("dir", os.path.join(folder, name))] = True
            for name in files:
                path = os.path.join(folder, name)
                with open(path, "rb") as handle:
                    seen[("file", path)] = (hashlib.sha256(handle.read()).hexdigest(), os.stat(path).st_size, os.stat(path).st_mtime_ns)
    return seen


def link(target, at):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(at))
    else:
        os.symlink(str(target), str(at), target_is_directory=True)


def unlink(path):
    try:
        os.rmdir(path)
    except OSError:
        os.unlink(path)


def watch_for(monkeypatch, forbidden):
    """Record every open and stat of a path inside forbidden, which the reader must never reach."""
    touched, busy = [], []
    root = os.path.normcase(os.path.realpath(str(forbidden)))
    real_open, real_stat = builtins.open, os.stat

    def note(path):
        if busy:
            return
        busy.append(1)
        try:
            text = os.path.normcase(os.path.realpath(os.fspath(path)))
            if text == root or text.startswith(root + os.sep):
                touched.append(text)
        except (TypeError, ValueError, OSError):
            pass
        finally:
            busy.pop()

    def spy_open(file, *args, **kwargs):
        note(file)
        return real_open(file, *args, **kwargs)

    def spy_stat(path, *args, **kwargs):
        note(path)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(os, "stat", spy_stat)
    return touched


def card_at(biz, where, text=CARD_TEXT):
    path = Path(biz).joinpath(*PLACES[where])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def cards(lines):
    return [entry for entry in lines if os.path.basename(entry.get("path", "")) == "brand_card.md"]  # a fact has no path


def written_places():
    return (os.path.join(os.path.expanduser("~"), ".coreforged"),)


# --- AC-12: no folder given, the record is read ------------------------------------------------------------------------------------------


def test_with_one_business_on_record_and_no_folder_given_on_record_reads_the_recorded_folder_and_asks_nothing(home, tmp_path):
    biz = tmp_path / "Biz"
    make(biz)
    card = card_at(biz, "top")
    os.utime(card, (FIXED, FIXED))
    before = snapshot(*written_places(), str(biz))
    reply = rec.on_record("eom")
    assert reply is not None and reply["not_read"] == [], reply["not_read"]
    found = cards(reply["files"])
    assert [entry["path"] for entry in found] == [os.path.join(real(biz), "coreforged", "brand_card.md")]
    assert found[0]["changed"] == "2026-01-02T03:04:05Z" and found[0]["product"] == "business-plan"
    assert "MARKER-CARD" not in json.dumps(reply) and CARD_TEXT not in json.dumps(reply)
    assert snapshot(*written_places(), str(biz)) == before  # nothing asked (no note), nothing written


@pytest.mark.parametrize("where", ["business-plan", "eom"])
def test_with_one_business_on_record_a_card_at_either_old_place_is_read_too(home, tmp_path, where):
    biz = tmp_path / "Biz"
    make(biz)
    card_at(biz, where)
    found = cards(rec.on_record("eom")["files"])
    assert [(entry["product"], entry["path"]) for entry in found] == [(where, os.path.join(real(biz), *PLACES[where]))]


def test_with_two_businesses_and_no_folder_every_file_is_not_read_with_which_business_and_the_facts_are_still_named(home, tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    make(a)
    make(b)  # the newer: never picked by recency
    card_at(a, "top")
    card_at(b, "top")
    buyer.record("discovery", "site_url", SITE, source="page", product="digital-analytics")
    before = snapshot(*written_places(), str(a), str(b))
    reply = rec.on_record("eom")
    assert [entry["key"] for entry in reply["facts"]] == ["site_url"]
    assert reply["files"] == [] and {entry["reason"] for entry in reply["not_read"]} == {"which_business"}
    assert len(reply["not_read"]) == len(rec.FILES) and not any(entry["kind"] == "file" for entry in reply["not_found"])
    assert real(a) not in json.dumps(reply) and real(b) not in json.dumps(reply)  # no folder is named: the AI asks which
    assert snapshot(*written_places(), str(a), str(b)) == before


def test_with_no_business_on_record_and_no_folder_given_it_is_as_it_was_and_makes_nothing(home):
    reply = rec.on_record("eom")
    assert reply["files"] == [] and {entry["reason"] for entry in reply["not_read"]} == {"no_project_folder"}
    assert len(reply["not_read"]) == len(rec.FILES)
    assert not os.path.exists(bf.record_folder())  # not even the record's folder is made by a read


def test_with_one_business_whose_folder_is_gone_the_files_are_not_looked_for_and_nothing_is_asked_or_made(home, tmp_path, monkeypatch):
    biz = tmp_path / "Biz"
    make(biz)
    shutil.rmtree(biz)
    before = snapshot(*written_places())

    def refuses(*args, **kwargs):
        raise AssertionError("on_record asked or wrote")

    monkeypatch.setattr(bf, "business_folder", refuses)
    monkeypatch.setattr(bf, "_ask_put", refuses)
    reply = rec.on_record("eom")
    assert reply["files"] == [] and {entry["reason"] for entry in reply["not_read"]} == {"no_project_folder"}
    assert not biz.exists() and snapshot(*written_places()) == before  # the folder is not made again, and no question is noted


def test_with_one_business_whose_recorded_place_is_a_link_nothing_behind_it_is_read(home, tmp_path, monkeypatch):
    biz, target = tmp_path / "Biz", tmp_path / "Moved"
    make(biz)
    shutil.copytree(biz, target)
    card_at(target, "top")
    shutil.rmtree(biz)
    link(target, biz)
    try:
        with monkeypatch.context() as patch:
            touched = watch_for(patch, target)
            reply = rec.on_record("eom")
        assert touched == [], "the reader reached the folder behind a link"
        assert reply["files"] == [] and {entry["reason"] for entry in reply["not_read"]} == {"no_project_folder"}
    finally:
        unlink(biz)


def test_a_folder_given_is_used_as_it_was_even_when_a_business_is_on_record_and_one_that_cannot_be_used_is_not_swapped_for_the_record(home, tmp_path):
    biz, other = tmp_path / "Biz", tmp_path / "Other"
    make(biz)
    card_at(biz, "top")
    other.mkdir()
    card_at(other, "business-plan")
    given = rec.on_record("eom", str(other))
    assert [entry["path"] for entry in cards(given["files"])] == [os.path.join(real(other), *PLACES["business-plan"])]
    for bad in ("", "relative/folder", str(tmp_path / "missing"), 42):
        reply = rec.on_record("eom", bad)
        assert reply["files"] == [] and {entry["reason"] for entry in reply["not_read"]} == {"no_project_folder"}, bad


def test_the_signature_the_token_and_who_is_answered(home, tmp_path):
    assert inspect.signature(rec.on_record).parameters["project_dir"].default is None
    assert rec.WHICH_BUSINESS == "which_business"
    source = Path(rec.__file__).read_text(encoding="utf-8").splitlines()
    at = next(i for i, line in enumerate(source) if line.startswith("WHICH_BUSINESS = "))
    assert "[needs his yes]" not in source[at - 1]
    assert rec.on_record("pinax") is None and rec.on_record(None) is None  # only a product the buyer owns is answered, folder or not


# --- Q1: the card at the top first, the old places still read ----------------------------------------------------------------------------


def test_files_names_the_card_at_the_top_first_and_still_names_the_two_old_places():
    relatives = [entry.relative for entry in rec.FILES]
    assert relatives[0] == "coreforged/brand_card.md"
    assert relatives.index("coreforged/brand_card.md") < relatives.index("coreforged/business-plan/brand_card.md") < relatives.index("coreforged/eom/brand_card.md")
    assert len(relatives) == len(set(relatives))
    assert all(entry.card for entry in rec.FILES if entry.name == "brand_card.md") and not any(entry.card for entry in rec.FILES if entry.name != "brand_card.md")


def test_a_card_at_the_top_and_one_at_an_old_place_are_each_reported_at_its_own_place_top_first(home, tmp_path):
    biz = tmp_path / "Biz"
    make(biz)
    card_at(biz, "top")
    card_at(biz, "business-plan")
    found = cards(rec.on_record("eom")["files"])
    assert [os.path.relpath(entry["path"], os.path.join(real(biz), "coreforged")) for entry in found] == ["brand_card.md", os.path.join("business-plan", "brand_card.md")]


# --- AC-9: a card equal to the blank template reads as no card ----------------------------------------------------------------------------


@pytest.mark.parametrize("where", ["top", "business-plan", "eom"])
@pytest.mark.parametrize("style", ["plain", "crlf", "bom"])
def test_a_card_equal_to_the_blank_template_reads_as_no_card_at_each_place(home, tmp_path, where, style):
    biz = tmp_path / "Biz"
    make(biz)
    os.remove(biz.joinpath(*PLACES["top"]))  # the blank one the first yes made, so that the one place under test is the only card
    path = card_at(biz, where, "")
    text = bf.BRAND_CARD_TEMPLATE
    path.write_bytes((b"\xef\xbb\xbf" if style == "bom" else b"") + (text.replace("\n", "\r\n") if style == "crlf" else text).encode("utf-8"))
    reply = rec.on_record("eom")
    assert cards(reply["files"]) == [] and reply["not_read"] == []
    here = [entry for entry in cards(reply["not_found"]) if entry["path"] == os.path.join(real(biz), *PLACES[where])]
    assert len(here) == 1 and here[0]["kind"] == "file" and here[0]["written_today"] is True


def test_the_blank_card_the_first_yes_makes_is_no_card_yet_and_a_card_with_one_line_filled_in_is_a_card(home, tmp_path):
    biz = tmp_path / "Biz"
    make(biz)
    top = biz.joinpath(*PLACES["top"])
    assert bf.is_blank_card(top.read_text(encoding="utf-8"))
    assert cards(rec.on_record("eom")["files"]) == []
    top.write_text(bf.BRAND_CARD_TEMPLATE.replace("## Proof\n", "## Proof\nTen years in business.\n"), encoding="utf-8")
    assert [os.path.basename(entry["path"]) for entry in cards(rec.on_record("eom")["files"])] == ["brand_card.md"]


def test_a_card_that_is_not_text_or_is_very_large_or_cannot_be_read_is_a_card_and_a_large_one_is_not_read_whole(home, tmp_path, monkeypatch):
    biz = tmp_path / "Biz"
    make(biz)
    top = biz.joinpath(*PLACES["top"])
    top.write_bytes(b"\xff\xfe\x00 not utf-8 \xc3\x28")
    assert len(cards(rec.on_record("eom")["files"])) == 1
    top.write_bytes(b"x" * 300_000)
    asked = []
    real_open = builtins.open

    class Counting:
        def __init__(self, handle):
            self.handle = handle

        def read(self, size=-1):
            asked.append(size)
            return self.handle.read(size)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.handle.close()

    def counting(path, *args, **kwargs):
        handle = real_open(path, *args, **kwargs)
        return Counting(handle) if str(path) == str(top) or os.path.normcase(str(path)) == os.path.normcase(real(top)) else handle

    with monkeypatch.context() as patch:
        patch.setattr(rec, "open", counting, raising=False)
        assert len(cards(rec.on_record("eom")["files"])) == 1
    assert asked and all(size is not None and 0 < size <= 1_000_000 for size in asked), asked  # never read to the end of a large file

    def denied(path, *args, **kwargs):
        if os.path.basename(str(path)) == "brand_card.md":
            raise PermissionError(13, "Permission denied")
        return real_open(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(rec, "open", denied, raising=False)
        assert len(cards(rec.on_record("eom")["files"])) == 1  # a card that is there and can't be read is on record, and nothing raises


def test_a_card_place_that_leaves_coreforged_is_reported_and_never_read_at_the_top_as_at_the_old_places(home, tmp_path, monkeypatch):
    biz = tmp_path / "Biz"
    make(biz)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "card.md").write_text(CARD_TEXT, encoding="utf-8")
    top = biz.joinpath(*PLACES["top"])
    top.write_text(CARD_TEXT, encoding="utf-8")
    real_realpath = os.path.realpath
    here = os.path.normcase(real_realpath(str(top)))

    def realpath(path, *args, **kwargs):
        if os.path.normcase(real_realpath(os.fspath(path))) == here:
            return str(outside / "card.md")  # the answer for the top card's path is a path outside, whatever made it
        return real_realpath(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        touched = watch_for(patch, outside)
        patch.setattr(os.path, "realpath", realpath)
        reply = rec.on_record("eom")
    assert touched == [] and cards(reply["files"]) == []
    assert [entry["reason"] for entry in reply["not_read"]] == ["leaves_the_coreforged_folder"]
    assert CARD_TEXT not in json.dumps(reply)
