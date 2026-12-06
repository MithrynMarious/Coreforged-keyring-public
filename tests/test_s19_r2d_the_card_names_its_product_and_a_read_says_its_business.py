# INTENT: code does put WHICH_CARD_LEAD and the other new words of the which card and the read under comments with no [needs his yes] mark; check expects the mark on the line above each; spec says his yes sheet of 2026-12-05 approved them, so the copy expects no mark on the line above
# The header before this copy: code does say "on the menu" in the sentence an AI reads when a read used the owner's pick, and the one assertion that pins it expects those words; check expects the sentence without them in that one assertion, and nothing else of the file changes; spec says test_ff6b_the_menu_name.py, which lets no reply send the owner to the menu without the command, and the AI needs only the folder to pass
"""S19-R2d: the which card names its product, and a read that used the owner's pick says which business it read (his word at 18:39:32, "Yes, these words"). Written before the code.

INTENT: code does draw the which card with the question's words alone, say in WHICH_PICKED that "a product" will use the pick, and answer an on_record read that used the owner's pick with no word of which business it read, so the write after it asks which again in chat; check expects (R2b's and R2c's merged tests pin the card's text as the question alone and WHICH_PICKED without a product, so they fail and .proposed copies carry the new words); spec says (CipherWard's S19-R2c findings 1 and 2, on his word): the card reads "{product} asks: " before the question, WHICH_PICKED names the product, and when a pick decided the business on_record's reply carries business {id, folder} and a next sentence that tells the AI to pass project_dir set to that folder on the write that follows, the pick staying single use and never serving another product. Every folder is made up.
"""
import json
import os
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_business_folder as bf
from coreforged_mcp import cfmcp_on_record as rec
from test_release154_menu_guard import PAGE_PATH, send
from test_wp04_c2a_owner_screen import _no_browser_and_no_page_left_running, ai_session, owner_session  # noqa: F401  (fixtures)

REAL_EXPANDUSER = os.path.expanduser  # before any fixture changes it
KIT, OTHER_KIT = "eom", "financial-foundation"
NAMES = {"eom": "Engine Optimization Manager", "financial-foundation": "Financial Foundation", "business-plan": "Business Plan Builder",
         "digital-analytics": "Digital Analytics Manager", "paid-media": "Paid Media Manager"}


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
    return a_id, b_id, {one["id"]: one["folder"] for one in bf.businesses()}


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


# --- 1. The card names its product ---------------------------------------------------------------------------------------------------


def test_the_names_are_the_product_tables_and_an_unknown_one_stays_as_typed():
    assert {product: bf.product_name(product) for product in bf.PRODUCTS} == NAMES
    assert bf.product_name("something-else") == "something-else"


def test_the_which_card_reads_the_products_name_and_asks_before_the_question_and_each_products_card_names_its_own(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    eom_asked, ff_asked = bf.business_folder(KIT), bf.business_folder(OTHER_KIT)
    url, owner, _ai = owner_page()
    first, second = which_cards(url, owner)  # in the order they were asked
    assert first["text"] == "Engine Optimization Manager asks: " + eom_asked["ask"]
    assert second["text"] == "Financial Foundation asks: " + ff_asked["ask"]
    assert first["text"] != second["text"] and first["choices"] == second["choices"] == [a_id, b_id]
    assert bf.WHICH_CARD_LEAD.format(product="Financial Foundation") == "Financial Foundation asks: "


def test_a_pick_says_which_product_it_is_for(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    bf.business_folder(KIT)
    bf.business_folder(OTHER_KIT)
    url, owner, _ai = owner_page()
    first, second = which_cards(url, owner)
    code, said = press(url, owner, first, b_id)
    assert (code, said["verdict"]) == (200, "pass")
    assert said["assumption"] == "I will use %s the next time Engine Optimization Manager asks which business this is for. After that I ask again." % folders[b_id]
    code, said = press(url, owner, second, a_id)
    assert said["assumption"] == "I will use %s the next time Financial Foundation asks which business this is for. After that I ask again." % folders[a_id]


# --- 2. A read that used the pick says which business it read ---------------------------------------------------------------------------


def test_after_the_owners_pick_that_products_read_and_then_its_write_land_in_the_picked_business_with_no_second_which_question(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    Path(folders[a_id], "coreforged", "brand_card.md").write_text("Quiet Harbor Bakery sells rye loaves to the harbor town.", encoding="utf-8")
    bf.business_folder(KIT)
    url, owner, _ai = owner_page()
    (card,) = which_cards(url, owner)
    assert press(url, owner, card, a_id)[1]["verdict"] == "pass"  # the owner picks A, not the newer B
    read = rec.on_record(KIT)  # the product's read, with no folder: it uses the pick
    assert read["business"] == {"id": a_id, "folder": folders[a_id]} and read["not_read"] == []
    assert [entry["path"] for entry in read["files"]] == [os.path.join(folders[a_id], "coreforged", "brand_card.md")]
    assert read["next"] == rec.PICKED_READ_DRAFT.format(folder=folders[a_id]) and ("project_dir set to " + folders[a_id]) in read["next"]
    write = bf.business_folder(KIT, read["business"]["folder"])  # the write that follows, with project_dir as next says
    assert write == {"folder": folders[a_id], "id": a_id, "source": "record"}  # the same business, and no which question
    assert [item["kind"] for item in bf.open_questions()] == []
    again = rec.on_record(KIT)  # the pick stays single use
    assert {entry["reason"] for entry in again["not_read"]} == {"which_business"} and "business" not in again and "next" not in again


def test_a_pick_is_never_used_for_another_product(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    bf.business_folder(KIT)
    url, owner, _ai = owner_page()
    (card,) = which_cards(url, owner)
    assert press(url, owner, card, b_id)[1]["verdict"] == "pass"
    other = rec.on_record(OTHER_KIT)  # another product's read: not the pick of KIT's card
    assert {entry["reason"] for entry in other["not_read"]} == {"which_business"} and "business" not in other and "next" not in other
    assert bf.business_folder(OTHER_KIT)["kind"] == "which"
    mine = rec.on_record(KIT)
    assert mine["business"]["id"] == b_id  # the pick was still KIT's


def test_a_read_that_no_pick_decided_carries_no_business_and_no_next(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    place, bid = record_one(biz, "only")  # one business: the read is that one, and no pick decided it
    alone = rec.on_record(KIT)
    assert "business" not in alone and "next" not in alone
    other, other_id = record_one(biz, "second")
    given = rec.on_record(KIT, str(place))  # a folder given: the call says what it read
    assert "business" not in given and "next" not in given
    none = rec.on_record(KIT)  # two, no pick
    assert "business" not in none and "next" not in none


def test_the_folder_is_named_only_in_the_reply_about_the_businesss_files_and_never_in_the_notes_or_the_log(tmp_path, monkeypatch):
    home, biz = world(tmp_path, monkeypatch)
    a_id, b_id, folders = two_on_record(biz)
    bf.business_folder(KIT)
    url, owner, _ai = owner_page()
    (card,) = which_cards(url, owner)
    press(url, owner, card, b_id)
    read = rec.on_record(KIT)
    assert read["business"]["folder"] == folders[b_id]
    seen = []
    for folder, _dirs, names in os.walk(home):
        for name in names:
            text = open(os.path.join(folder, name), encoding="utf-8", errors="replace").read()
            if any(path.replace("\\", "/") in text.replace("\\\\", "/").replace("\\", "/") for path in folders.values()):
                seen.append(os.path.relpath(os.path.join(folder, name), home).replace("\\", "/"))
    assert seen == [".coreforged/business/folders.json"], seen  # the record, and nothing else: no note, no log


# --- 3. The words ------------------------------------------------------------------------------------------------------------------------


def test_the_new_words_are_his_with_the_mark_above_each():
    assert bf.WHICH_CARD_LEAD == "{product} asks: "
    assert bf.WHICH_PICKED == "I will use {folder} the next time {product} asks which business this is for. After that I ask again."
    assert rec.PICKED_READ_DRAFT == ("This read used the business folder the owner picked: {folder}. For the write that follows, call the tool with "
                                     "project_dir set to {folder}, so the write goes to the same business.")
    for module, names in ((bf, ("WHICH_CARD_LEAD", "WHICH_PICKED")), (rec, ("PICKED_READ_DRAFT",))):
        source = Path(module.__file__).read_text(encoding="utf-8").splitlines()
        for name in names:
            at = next(i for i, line in enumerate(source) if line.startswith(name + " = "))
            assert "[needs his yes]" not in source[at - 1], name
    assert "WHICH_CARD_LEAD" in bf.OWNER_WORDS
