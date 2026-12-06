# INTENT: code does put the which card's and the menu row's new sentences under comments with no [needs his yes] mark; check expects the mark on the line above each; spec says his yes sheet of 2026-12-05 approved them, so the copy expects no mark on the line above
# The header before this copy: code does draw the which card with the question's words alone and say in WHICH_PICKED that "a product" will use the pick, and three tests pin that; check expects the product's name and "asks: " before the question and the product's name in the pick's reply, in those three tests, and nothing else of the file changes; spec says his word at 18:39:32 ("Yes, these words") and CipherWard's S19-R2c finding 1: the card names its product and the pick's reply names it too
"""S19-R2c: the which question as a card on Claude's menu (his word, "On the page too"), and R2b's three wordings. Written before the code.

INTENT: code does leave no note when business_folder asks which business a call is for, draw no card for it, and give a call with no folder no way to use the owner's answer from the page; say ROW_UNMARKED "is gone", MISTAKE_KEPT "stays open for a day" and the renew button "Make a new one"; check expects (the merged tests stand, but R2b's test_which_is_no_card_the_row_lists_every_business_and_each_card_names_its_own pins that the page has no card for which, so it fails and a .proposed copy carries the new check); spec says (CipherWard's S19-R2b findings 1 to 4, on his word at 17:30:54): a which question leaves a note with the business ids, the owner's page shows it as a card with one choice for each business, labelled with its folder, the page's pick is stored on the note with no settle call, and a call with no folder uses a live pick for its product once and then asks again, so nothing is ever picked by recency; and the three wordings are CipherWard's. Every folder is made up.
"""
import json
import os
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_on_record as rec
from coreforged_mcp import cfmcp_welcome_page as page
from test_release154_menu_guard import PAGE_PATH, send
from test_wp04_c2a_owner_screen import _no_browser_and_no_page_left_running, ai_session, owner_session  # noqa: F401  (fixtures)

REAL_EXPANDUSER = os.path.expanduser  # before any fixture changes it
KIT, OTHER_KIT = "eom", "financial-foundation"


def world(tmp_path, monkeypatch):
    root = tmp_path / "w"
    home, biz = root / "home", root / "biz"
    home.mkdir(parents=True)
    biz.mkdir(parents=True)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else REAL_EXPANDUSER(p))
    return home, biz


def record_one(biz, name):
    place = biz / name
    kind = "another" if bf.businesses() else "first"
    assert bf.business_folder(OTHER_KIT, str(place))["kind"] == kind
    done = bf.settle(OTHER_KIT, kind, "yes", str(place))
    assert "error" not in done, done
    return place, done["id"]


def two_on_record(biz):
    (a, a_id), (b, b_id) = record_one(biz, "alpha"), record_one(biz, "beta")
    folders = {one["id"]: one["folder"] for one in bf.businesses()}
    return a_id, b_id, folders


def record_bytes(home):
    path = home / ".coreforged" / "business" / "folders.json"
    return path.read_bytes() if path.exists() else None


def tree(biz):
    return {os.path.relpath(os.path.join(folder, name), biz).replace("\\", "/"): open(os.path.join(folder, name), "rb").read()
            for folder, _dirs, names in os.walk(biz) for name in names}


def status(url, cookie):
    reply = send(url, "GET", PAGE_PATH + "/status", cookie=cookie)
    assert reply.status == 200
    return json.loads(reply.body)


def press(url, cookie, card, answer):
    reply = send(url, "POST", PAGE_PATH + "/gate", cookie=cookie, body={"gate": bf.FOLDER_GATE, "answer": answer, "name": card["id"]})
    return reply.status, json.loads(reply.body)


def which_cards(url, cookie):
    return [card for card in status(url, cookie).get("asks", []) if card["gate"] == bf.FOLDER_GATE and card["kind"] == "which"]


def owner_page():
    url, live, ai = ai_session()
    return url, owner_session(live), ai


# --- 1. The card ---------------------------------------------------------------------------------------------------------------------


def test_a_which_question_leaves_a_note_and_the_owners_page_shows_a_card_with_one_choice_for_each_business_and_no_other_page_does(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    asked = bf.business_folder(KIT)
    assert asked["kind"] == "which" and [one["id"] for one in asked["businesses"]] == [a_id, b_id]
    url, owner, ai = owner_page()
    (card,) = which_cards(url, owner)
    assert card["gate"] == bf.FOLDER_GATE and card["text"] == bf.WHICH_CARD_LEAD.format(product=bf.product_name(KIT)) + asked["ask"] and card["choices"] == [a_id, b_id]
    assert card["labels"] == {a_id: folders[a_id], b_id: folders[b_id]}  # the folders are the buttons' words, on the owner's page only
    assert "business" not in card and "folder" not in card and "note" not in card and card["typed"] is False
    assert len(card["id"]) == 32 and all(folder not in card["id"] for folder in folders.values())  # an id, never a path
    reply = send(url, "GET", PAGE_PATH + "/status", cookie=ai)
    body = reply.body.decode("utf-8") if isinstance(reply.body, bytes) else reply.body
    assert "asks" not in json.loads(body) and not any(folder.replace("\\", "/") in body.replace("\\\\", "/").replace("\\", "/") for folder in folders.values())
    assert page._page_asks(False) == [] and [item["kind"] for item in page._page_asks(True) if item["gate"] == bf.FOLDER_GATE] == ["which"]  # only the owner's own page draws it


def test_a_which_card_keeps_its_id_while_the_kit_asks_again_and_nothing_is_ever_picked_by_recency(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)  # B is the newer: it is never picked for that
    first = bf.business_folder(KIT)
    ids = [item["id"] for item in bf.open_questions()]
    for _ in range(3):
        again = bf.business_folder(KIT)
        assert again["kind"] == "which" and "folder" not in again
    assert [item["id"] for item in bf.open_questions()] == ids and len(ids) == 1  # the same question: the same card


# --- 2. The pick, through the page's route -------------------------------------------------------------------------------------------


def test_a_pick_on_the_page_routes_the_next_call_with_no_folder_once_and_the_call_after_that_asks_again(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    bf.business_folder(KIT)
    calls = []
    real = bf.settle
    monkeypatch.setattr(bf, "settle", lambda *args, **kwargs: calls.append((args, kwargs)) or real(*args, **kwargs))
    url, owner, _ai = owner_page()
    (card,) = which_cards(url, owner)
    before_record, before_tree = record_bytes(home), tree(biz)
    code, said = press(url, owner, card, a_id)  # the owner picks the first business, not the newer one
    assert (code, said["verdict"], said["source"]) == (200, "pass", "page") and said["assumption"] == bf.WHICH_PICKED.format(folder=folders[a_id], product=bf.product_name(KIT))
    assert calls == [] and record_bytes(home) == before_record and tree(biz) == before_tree  # no settle call: only the note changed
    assert which_cards(url, owner) == []  # answered: the card goes
    assert bf.business_folder(KIT) == {"folder": folders[a_id], "id": a_id, "source": "record"}  # the next call with no folder is the pick's business
    again = bf.business_folder(KIT)  # the pick was used once
    assert again["kind"] == "which" and len(which_cards(url, owner)) == 1
    assert calls == [] and record_bytes(home) == before_record and tree(biz) == before_tree


def test_a_pick_serves_the_product_that_asked_and_no_other(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    bf.business_folder(KIT)
    bf.business_folder(OTHER_KIT)  # a second product asks too: its own question, its own card
    url, owner, _ai = owner_page()
    first, second = which_cards(url, owner)  # in the order they were asked
    assert first["id"] != second["id"]
    assert press(url, owner, first, b_id)[1]["verdict"] == "pass"
    assert bf.business_folder(OTHER_KIT)["kind"] == "which"  # the other product's question is still open
    assert bf.business_folder(KIT)["id"] == b_id and bf.business_folder(KIT)["kind"] == "which"


def test_on_record_with_no_folder_uses_the_pick_once_too(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    card_file = Path(folders[b_id]) / "coreforged" / "brand_card.md"
    card_file.write_text("Quiet Harbor Bakery sells rye loaves to the harbor town.", encoding="utf-8")
    assert {entry["reason"] for entry in rec.on_record(KIT)["not_read"]} == {"which_business"}  # no pick: not picked between
    bf.business_folder(KIT)
    url, owner, _ai = owner_page()
    (card,) = which_cards(url, owner)
    assert press(url, owner, card, b_id)[1]["verdict"] == "pass"
    reply = rec.on_record(KIT)
    assert reply["not_read"] == [] and [entry["path"] for entry in reply["files"]] == [os.path.join(folders[b_id], "coreforged", "brand_card.md")]
    assert {entry["reason"] for entry in rec.on_record(KIT)["not_read"]} == {"which_business"}  # used once


def test_a_choice_the_which_card_does_not_offer_is_refused_and_stores_nothing_and_a_replay_is_told_so(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    bf.business_folder(KIT)
    url, owner, _ai = owner_page()
    (card,) = which_cards(url, owner)
    for answer in ("yes", "mistake", "moved", folders[a_id], "b-notarealbusiness"):
        code, said = press(url, owner, card, answer)
        assert (code, said["verdict"]) == (200, "unclear") and said["assumption"] == bf.NOT_OFFERED, (answer, said)
    assert [item["id"] for item in which_cards(url, owner)] == [card["id"]] and bf.business_folder(KIT)["kind"] == "which"  # nothing stored
    (card,) = which_cards(url, owner)
    assert press(url, owner, card, b_id)[1]["verdict"] == "pass"
    code, said = press(url, owner, card, b_id)
    assert (code, said["verdict"], said["assumption"]) == (200, "already", g.ALREADY_GIVEN_DRAFT)  # a second press takes nothing again
    assert bf.business_folder(KIT)["id"] == b_id  # and the pick it left is still the one pick


def test_a_pick_that_has_lapsed_is_not_used(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    bf.business_folder(KIT)
    url, owner, _ai = owner_page()
    (card,) = which_cards(url, owner)
    assert press(url, owner, card, a_id)[1]["verdict"] == "pass"
    now = bf._now()
    monkeypatch.setattr(bf, "_now", lambda: now + 25 * 3600 * 10 ** 9)  # more than 24 hours on
    assert bf.business_folder(KIT)["kind"] == "which"


# --- 3. The words ---------------------------------------------------------------------------------------------------------------------


def test_the_three_wordings_are_cipherwards_and_each_new_sentence_carries_the_mark_above_it():
    assert bf.ROW_UNMARKED == "This folder is there, but the small mark file that lets me recognize it is missing, damaged or another business's."
    assert bf.MISTAKE_KEPT == "Nothing was changed. You can answer this question here until a day after it was asked."
    assert bf.LABELS_MOVED == {"moved": "It moved: use the folder I typed", "renew": "Make a new one (where I typed, or where it was)", "mistake": "Leave it for now"}
    assert bf.WHICH_PICKED == "I will use {folder} the next time {product} asks which business this is for. After that I ask again."
    source = Path(bf.__file__).read_text(encoding="utf-8").splitlines()
    for name in ("ROW_UNMARKED", "MISTAKE_KEPT", "LABELS_MOVED", "WHICH_PICKED"):
        at = next(i for i, line in enumerate(source) if line.startswith(name + " = "))
        assert "[needs his yes]" not in source[at - 1], name
    assert "WHICH_PICKED" in bf.OWNER_WORDS
