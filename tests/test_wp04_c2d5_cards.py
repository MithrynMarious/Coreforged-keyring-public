"""WP04 round C2d5, items 3 to 6: the menu cards, from CipherWard's C2e and C2d4 notes.

Item 3, cards can't move under the cursor: the page updates the list in place, holds a card's buttons after it appears or moves, and puts No
first on a key's removal. Item 4, each ask gets its own id: a post made for an earlier ask of the same plan is never taken on a later one.
Item 5, key names draw safely: the removal card shows the name with controls and bidi characters made visible. Item 6, the owner-screen
check comes first: "already" is said only to the owner's own page.
"""
from __future__ import annotations

import asyncio
import pathlib

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as wp

NAME = "C:\\two | $9.99 | " + "b" * 64
PAGE = pathlib.Path(wp.PAGE_FOLDER)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    async def no_form(ctx, check):
        return None

    monkeypatch.setattr(g, "_try_elicit", no_form)
    for clear in (g.clear_spend, g.clear_removal):
        clear()
    yield
    for clear in (g.clear_spend, g.clear_removal):
        clear()


def open_ask(monkeypatch, name=NAME):
    real = g.answer_from_buyer

    async def not_yet(ctx, gate, path_name, out, **kw):
        return {"verdict": "not_yet", "waiting": True}

    monkeypatch.setattr(g, "answer_from_buyer", not_yet)
    try:
        return asyncio.run(g._SPEND.ask(None, name, "Type yes to run it, or skip to go on without it."))
    finally:
        monkeypatch.setattr(g, "answer_from_buyer", real)


def test_item4_a_post_for_an_earlier_ask_of_the_same_plan_is_never_taken_on_a_later_one(monkeypatch):
    open_ask(monkeypatch)
    first = g.owner_ask_cards()[0]["id"]
    assert wp._spend_answer("yes", True, first)[1]["verdict"] == "pass"
    open_ask(monkeypatch)  # the asker hears the yes, once
    g.clear_spend()  # EOM uses it
    open_ask(monkeypatch)  # a later ask of the same plan, say a second run this hour
    later = g.owner_ask_cards()[0]["id"]
    assert later != first
    code, said = wp._spend_answer("yes", True, first)
    assert said.get("verdict") not in ("pass", "refuse") and g.pending_spend() == NAME  # nothing was taken on the later ask


def test_item5_the_removal_card_draws_the_keys_name_safely():
    asyncio.run(g.ask_to_remove(None, "OPENAI\u202eKEY\u200b"))
    text = g.owner_ask_cards()[0]["text"]
    assert "\\u202e" in text and "\\u200b" in text and "\u202e" not in text and "\u200b" not in text


def test_item6_already_is_said_only_to_the_owners_own_page(monkeypatch):
    open_ask(monkeypatch)
    card = g.owner_ask_cards()[0]["id"]
    assert wp._spend_answer("yes", True, card)[1]["verdict"] == "pass"
    code, said = wp._spend_answer("yes", False, card)
    assert said.get("elsewhere") is True and said["verdict"] == "not_yet"
    assert wp._spend_answer("yes", True, card)[1]["verdict"] == "already"


def test_item3_no_comes_first_on_a_keys_removal():
    asyncio.run(g.ask_to_remove(None, "OPENAI_KEY"))
    assert g.owner_ask_cards()[0]["choices"] == ["no", "yes"]


def test_item3_the_page_updates_the_cards_in_place_and_holds_their_buttons():
    script = (PAGE / "app.js").read_text(encoding="utf-8")
    body = script[script.index("function renderAsks"):script.index("function askCard")]
    assert "replaceChildren" not in body and "insertBefore" in body and "hold(item)" in body
    assert "const ASK_HOLD_MS = 1500;" in script and "button.disabled = true" in script[script.index("function hold"):]
