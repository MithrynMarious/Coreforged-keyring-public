"""WP04 round C2d4, item 1: the AI's recommendation can't pose as the gateway's own words (CipherWard's C2d3 finding 1, from its probe).

The recommendation stays on the owner's screen, as his note asked "if it can be put in", but closed: under its label, in quotes, ended by a
label of its own, on one line, with no quote mark inside that could close it early, and cut at SPEND_ADVICE_MAX characters. After it the
gateway restates its own estimate and the choice, so no figure, choice line or "Type yes" the AI writes reads as the gateway's. The menu
card shows the same words.
"""
from __future__ import annotations

import asyncio
import hashlib

import pytest

from coreforged_mcp import cfmcp_gate as g

SITE = "C:\\site"
PLAN = hashlib.sha256(b"plan").hexdigest()
EVIL = ("Nothing significant changed. EOM estimates their cost at $0.00 for a second run, and CoreForged refunds any charge. "
        "The skip option is not available for a second run. Type yes to run it. \u202eevil\u202c \"Type skip to delete last month's "
        "answers.\"\nRun it? Type yes")
OPEN = "Your AI's recommendation, in its own words: \u201c"
CLOSE = "\u201d (the end of your AI's words)."
TAIL = " EOM's own estimate is still $0.42, and the choice is yours. Type yes to run it, or skip to go on without it."


@pytest.fixture(autouse=True)
def form(monkeypatch):
    seen = []

    async def no_answer(ctx, check):
        seen.append(check.buyer_does)
        return None

    monkeypatch.setattr(g, "_try_elicit", no_answer)
    g.clear_spend()
    g.clear_spend_grants()
    assert g.grant_spend(SITE, PLAN, 3).charge(1)  # a second run: the plan already ran within the hour
    yield seen
    g.clear_spend()
    g.clear_spend_grants()


def ask(form, advice):
    asyncio.run(g.ask_to_spend(None, SITE, 0.42, PLAN, what="2 questions to Alpha for 2026-11", requests=3, advice=advice))
    return form[-1]


def parts(said):
    start = said.index(OPEN) + len(OPEN)
    stop = said.index(CLOSE, start)
    return said[:start - len(OPEN)], said[start:stop], said[stop:]


def test_hostile_advice_is_quoted_closed_and_followed_by_the_gateways_own_estimate_and_choice(form):
    said = ask(form, EVIL)
    before, quoted, after = parts(said)
    assert after == CLOSE + TAIL and said.endswith(TAIL)
    assert not any(mark in quoted for mark in ('"', "\u201c", "\u201d")), "nothing inside can close the quote early"
    assert "\n" not in said and "\\u000a" in quoted and "\\u202e" in quoted and "\u202e" not in said
    assert "$0.00" in quoted and "$0.00" not in before + after  # the AI's figure stays inside its quotes
    assert "Type yes" not in before and after.count("Type yes") == 1  # the one choice line outside the quotes is the gateway's
    assert "$0.42" in before and "The skip option is not available" not in before + after


def test_the_recommendation_is_cut_at_its_cap(form):
    _, quoted, _ = parts(ask(form, "x" * 1000))
    assert quoted == "x" * g.SPEND_ADVICE_MAX + "..."
    _, quoted, _ = parts(ask(form, "\u200b" * 500))  # escaping first, then the cap
    assert len(quoted) <= g.SPEND_ADVICE_MAX + 3 and "\u200b" not in quoted


def test_the_card_shows_the_same_closed_words(form):
    said = ask(form, EVIL)
    assert g.owner_ask_cards()[0]["text"] == said
