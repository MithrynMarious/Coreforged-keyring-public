"""WP04 round C2e, item 2: one answer, once, everywhere.

An answer the owner gives on the menu page's card closes the ask everywhere: the card goes, the AI app's form and the terminal then hear
"You already answered this.", and a second click, a reload or a replayed request takes nothing again. The card posts the ask's card id,
never its name, and a yes binds the same ask (the same site and plan digest) as the form and the terminal. The key's removal follows the
same rules.
"""
from __future__ import annotations

import asyncio
import hashlib

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as wp

SITE = "/clients/one/website"
PLAN = hashlib.sha256(b"plan").hexdigest()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    async def no_form(ctx, check):
        return None

    monkeypatch.setattr(g, "_try_elicit", no_form)
    for clear in (g.clear_spend_grants, g.clear_spend, g.clear_removal):
        clear()
    yield
    for clear in (g.clear_spend_grants, g.clear_spend, g.clear_removal):
        clear()


def ask_spend():
    return asyncio.run(g.ask_to_spend(None, SITE, 0.36, PLAN, what="3 questions to ChatGPT for 2026-11", requests=3))


def card_says(gate, answer, card):
    return wp._gate_answer({"gate": gate, "answer": answer, "name": card}, owner_screen=True)


def test_a_yes_on_the_card_closes_the_spend_ask_everywhere_and_counts_once():
    assert ask_spend()["verdict"] not in ("pass", "refuse")
    card = g.ask_id(g.pending_spend())
    assert card and card != g.pending_spend() and PLAN not in card
    code, said = card_says(g.SPEND_GATE, "yes", card)
    assert code == 200 and said["verdict"] == "pass" and g.pending_spend() is None
    again = ask_spend()  # the AI app's form, or the terminal, behind the same ask
    assert again["verdict"] == "pass" and again["assumption"] == "You already answered this." and again["already_given"] is True
    for _ in range(2):  # a second click, a reload's resend, a replayed request
        code, said = card_says(g.SPEND_GATE, "yes", card)
        assert (code, said["verdict"], said["assumption"]) == (200, "already", "You already answered this.")


def test_a_skip_on_the_card_closes_it_and_the_form_hears_it_once_as_already_answered():
    ask_spend()
    card = g.ask_id(g.pending_spend())
    assert card_says(g.SPEND_GATE, "skip", card)[1]["verdict"] == "refuse"
    heard = ask_spend()
    assert heard["verdict"] == "refuse" and heard["assumption"] == "You already answered this."
    assert ask_spend()["verdict"] not in ("pass", "refuse")  # heard once; a new ask after that is asked afresh


def test_an_id_for_no_open_ask_records_nothing():
    ask_spend()
    assert card_says(g.SPEND_GATE, "yes", g.ask_id("another site | $0.36 | " + PLAN))[0] == 400
    assert card_says(g.SPEND_GATE, "yes", "")[0] == 400 and g.pending_spend() is not None


def test_the_asks_own_name_is_still_taken():
    ask_spend()
    assert card_says(g.SPEND_GATE, "yes", g.pending_spend())[1]["verdict"] == "pass"


def test_the_removal_card_follows_the_same_rules():
    assert asyncio.run(g.ask_to_remove(None, "OPENAI_KEY"))["verdict"] not in ("pass", "refuse")
    card = g.ask_id(g.pending_removal())
    code, said = card_says(g.REMOVE_KEY_GATE, "yes", card)
    assert code == 200 and said["verdict"] == "pass" and g.pending_removal() is None
    again = asyncio.run(g.ask_to_remove(None, "OPENAI_KEY"))
    assert again["verdict"] == "pass" and again["assumption"] == "You already answered this."
    assert card_says(g.REMOVE_KEY_GATE, "yes", card)[1]["verdict"] == "already"
    g.clear_removal()
    asyncio.run(g.ask_to_remove(None, "OPENAI_KEY"))
    card = g.ask_id(g.pending_removal())
    assert card_says(g.REMOVE_KEY_GATE, "no", card)[1]["verdict"] == "refuse"
    heard = asyncio.run(g.ask_to_remove(None, "OPENAI_KEY"))
    assert heard["verdict"] == "refuse" and heard["assumption"] == "You already answered this."
