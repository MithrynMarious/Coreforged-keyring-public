"""WP04 round C2b3, finding 2: when some assistants' prices aren't known, the question says so.

EOM's plan adds nothing for an assistant whose price it doesn't know, so the figure understates the run. The question now names those
assistants and says the run may cost more than the figure, and that the owner's yes covers only the part that has a price.
"""
from __future__ import annotations

import asyncio
import hashlib

import pytest

from coreforged_mcp import cfmcp_gate as g

SITE = "/clients/one/website"


@pytest.fixture(autouse=True)
def _clean():
    g.clear_spend()
    yield
    g.clear_spend()


def words_for(monkeypatch, **more):
    asked = []

    async def form(ctx, check):
        asked.append(check.buyer_does)
        return None

    monkeypatch.setattr(g, "_try_elicit", form)
    asyncio.run(g.ask_to_spend(None, SITE, 2.0, hashlib.sha256(b"plan").hexdigest(), **more))
    return asked[0]


def test_unknown_prices_are_named_and_the_run_may_cost_more(monkeypatch):
    said = words_for(monkeypatch, unpriced=["Perplexity", "Grok"])
    assert "The price of Perplexity, Grok isn't known" in said
    assert "the run may cost more than $2.00" in said and "covers only the part that has a price" in said
    assert said.endswith("Approve up to $2.00? Type yes or no.")


def test_a_plan_with_every_price_known_says_nothing_of_the_kind(monkeypatch):
    for more in ({}, {"unpriced": []}, {"unpriced": ()}, {"unpriced": [None, ""]}):
        said = words_for(monkeypatch, **more)
        assert "isn't known" not in said and "may cost more" not in said, more
        g.clear_spend()


def test_one_name_given_bare_is_still_a_name(monkeypatch):
    assert "The price of Perplexity isn't known" in words_for(monkeypatch, unpriced="Perplexity")


def test_the_drafts_are_the_ones_the_question_is_made_of():
    assert "{unpriced}" in g.SPEND_QUESTION_DRAFT and g.SPEND_UNPRICED_DRAFT.count("{") == 2
