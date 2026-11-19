"""WP04 round C2e, item 1: a card on the menu page for each open ask the owner answers on their own screen (his call "page").

The page's problem, in its own words: "Today a spend can be approved only in an AI app that can show its own pop-up form." The card shows
the question's own words, as the form and the terminal show them, asked now: the spend card carries the plan, the request count, the
estimate, the billing notice, SPEND_AGAIN and the AI's labelled recommendation, with yes and skip; folder names show as they do in the
question. It never shows the ask's name. Only the owner's own page gets the cards.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import pathlib

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as wp

SITE = "/clients/one/website"
PLAN = hashlib.sha256(b"plan").hexdigest()
HIS_AGAIN = "This plan already ran within the last hour."
PAGE = pathlib.Path(wp.PAGE_FOLDER)


@pytest.fixture
def form(monkeypatch):
    seen = []

    async def no_answer(ctx, check):
        seen.append(check.buyer_does)
        return None

    monkeypatch.setattr(g, "_try_elicit", no_answer)
    for clear in (g.clear_spend_grants, g.clear_spend, g.clear_removal):
        clear()
    yield seen
    for clear in (g.clear_spend_grants, g.clear_spend, g.clear_removal):
        clear()


def ask_spend(site=SITE, **more):
    asyncio.run(g.ask_to_spend(None, site, 0.36, PLAN, what="3 questions to ChatGPT for 2026-11", requests=3, **more))


def test_no_open_ask_no_card(form):
    assert g.owner_ask_cards() == [] and wp._page_asks(True) == []


def test_the_spend_card_shows_the_questions_own_words_and_never_its_name(form):
    ask_spend()
    name = g.pending_spend()
    cards = g.owner_ask_cards()
    assert cards == [{"gate": g.SPEND_GATE, "id": g.ask_id(name), "text": form[-1], "choices": ["yes", "skip"]}]
    text = cards[0]["text"]
    assert "sends 3 requests" in text and "$0.36" in text and "your own API accounts" in text
    assert text.endswith("Type yes to run it, or skip to go on without it.")
    assert name not in json.dumps(cards) and PLAN not in json.dumps(cards)


def test_the_card_shows_the_asks_current_text_with_a_recommendation_given_later(form):
    assert g.grant_spend(SITE, PLAN, 3).charge(1)  # it already ran within the hour
    ask_spend()
    first = g.owner_ask_cards()[0]["text"]
    assert HIS_AGAIN in first and "recommendation" not in first
    ask_spend(advice="Two pages changed since the last run.")
    now = g.owner_ask_cards()[0]["text"]
    assert now == form[-1] and "Your AI's recommendation, in its own words: Two pages changed since the last run." in now
    assert len(g.owner_ask_cards()) == 1  # the same ask, its words brought up to date


def test_folder_names_show_on_the_card_as_in_the_question(form):
    ask_spend(site="/clients/оne/web​site")  # a Cyrillic o, and a zero-width space
    text = g.owner_ask_cards()[0]["text"]
    assert "\\u200b" in text and "​" not in text and "mixes" in text and text == form[-1]


def test_the_removal_card_shows_its_question_with_yes_and_no(form):
    asyncio.run(g.ask_to_remove(None, "OPENAI_KEY"))
    assert g.owner_ask_cards() == [{"gate": g.REMOVE_KEY_GATE, "id": g.ask_id("OPENAI_KEY"),
                                    "text": g.REMOVE_KEY_QUESTION_DRAFT.format(name="OPENAI_KEY"), "choices": ["yes", "no"]}]


def test_only_the_owners_own_page_gets_the_cards(form):
    ask_spend()
    assert wp._page_asks(False) == [] and len(wp._page_asks(True)) == 1


def test_the_page_draws_each_card_as_text_and_posts_its_id():
    html = (PAGE / "index.html").read_text(encoding="utf-8")
    script = (PAGE / "app.js").read_text(encoding="utf-8")
    assert 'id="asks"' in html and 'id="ask-list"' in html and "{{asks_head}}" in html
    body = script[script.index("function renderAsks"):script.index("async function refresh()")]
    assert "renderAsks(status.asks);" in script and "text.textContent = card.text;" in body
    assert "name: card.id" in body and "innerHTML" not in body and "card.name" not in body


def test_the_cards_words_are_drafts():
    assert (wp.WORDS["asks_head"], wp.WORDS["ask_yes"], wp.WORDS["ask_skip"], wp.WORDS["ask_no"], wp.WORDS["ask_sending"]) == (
        wp.ASKS_HEAD_DRAFT, wp.ASK_YES_DRAFT, wp.ASK_SKIP_DRAFT, wp.ASK_NO_DRAFT, wp.ASK_SENDING_DRAFT)
