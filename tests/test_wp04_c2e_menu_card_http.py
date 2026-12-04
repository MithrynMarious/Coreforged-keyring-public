# INTENT: code does list every question the owner can answer now beside the spend card (FF6n); check expects the menu's asks to hold the spend card alone, and none once it is answered; spec says his answer of 2026-12-03, by 20:40:26, "Yes, in 1.5.5", to a card for every waiting question
"""WP04 round C2e: the menu card through the page's own server, as the owner's browser meets it.

The page the gateway opened in the owner's own browser gets the open ask's card in GET /status, draws it from app.js, and takes its answer at
POST /gate by the card's id: a yes closes the ask, the next status has no card, and a second press is told "You already answered this.". A
page whose address went to the AI gets no card.
"""
from __future__ import annotations

import asyncio
import hashlib
import json

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as page
from test_release154_menu_guard import PAGE_PATH, send
from test_wp04_c2a_owner_screen import _no_browser_and_no_page_left_running, ai_session, owner_session  # noqa: F401

SITE = "/clients/one/website"
PLAN = hashlib.sha256(b"plan").hexdigest()


@pytest.fixture(autouse=True)
def _no_form(monkeypatch):
    async def no_answer(ctx, check):
        return None

    monkeypatch.setattr(g, "_try_elicit", no_answer)
    for clear in (g.clear_spend, g.clear_spend_grants, g.clear_removal):  # no ask another test left open
        clear()
    yield
    for clear in (g.clear_spend, g.clear_spend_grants, g.clear_removal):
        clear()


def status(url, cookie):
    reply = send(url, "GET", PAGE_PATH + "/status", cookie=cookie)
    assert reply.status == 200
    return json.loads(reply.body)


def press(url, cookie, card, answer):
    reply = send(url, "POST", PAGE_PATH + "/gate", cookie=cookie, body={"gate": card["gate"], "answer": answer, "name": card["id"]})
    return reply.status, json.loads(reply.body)


def test_the_owners_page_shows_the_card_takes_its_yes_once_and_drops_it():
    url, live, _ = ai_session()
    cookie = owner_session(live)
    asyncio.run(g.ask_to_spend(None, SITE, 0.36, PLAN, what="3 questions to ChatGPT for 2026-11", requests=3))
    cards = [card for card in status(url, cookie)["asks"] if card["gate"] == g.SPEND_GATE]  # the menu lists every waiting question too now (FF6n)
    assert len(cards) == 1 and "sends 3 requests" in cards[0]["text"]
    assert g.pending_spend() not in json.dumps(cards)
    code, said = press(url, cookie, cards[0], "yes")
    assert code == 200 and said["verdict"] == "pass" and g.pending_spend() is None
    assert [card for card in status(url, cookie).get("asks", []) if card["gate"] == g.SPEND_GATE] == []
    code, said = press(url, cookie, cards[0], "yes")
    assert (code, said["verdict"], said["assumption"]) == (200, "already", "You already answered this.")


def test_a_page_whose_address_went_to_the_ai_gets_no_card():
    url, live, cookie = ai_session()
    asyncio.run(g.ask_to_spend(None, SITE, 0.36, PLAN, what="3 questions to ChatGPT for 2026-11", requests=3))
    assert "asks" not in status(url, cookie)


def test_the_page_it_serves_draws_the_cards():
    url, live, _ = ai_session()
    cookie = owner_session(live)
    script = send(url, "GET", PAGE_PATH + "/app.js", cookie=cookie).body.decode("utf-8")
    html = send(url, "GET", PAGE_PATH + "/", cookie=cookie).body.decode("utf-8")
    assert "function renderAsks" in script and '"ask_skip": "Skip"' in script
    assert 'id="asks"' in html and "Waiting for your answer" in html
