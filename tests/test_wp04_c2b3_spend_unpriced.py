"""WP04 round C2b3, finding 2, as C2d settles it: the owner's question never names an assistant whose price isn't known.

C2b3 had the question name those assistants and say EOM won't run that part. The owner now sees no cost or price at all, so the question names
none; the run still sends to no assistant EOM can't price, and its result tells the AI which it left out.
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


def test_an_unpriced_assistant_is_never_named_in_the_question(monkeypatch):
    for more in ({}, {"unpriced": ["Perplexity", "Grok"]}, {"unpriced": "Perplexity"}, {"unpriced": []}, {"unpriced": [None, ""]}):
        said = words_for(monkeypatch, **more)
        assert "Perplexity" not in said and "Grok" not in said and "isn't known" not in said and "price" not in said.lower(), more
        g.clear_spend()


def test_the_question_is_the_same_whatever_is_unpriced(monkeypatch):
    plain = words_for(monkeypatch)
    g.clear_spend()
    assert words_for(monkeypatch, unpriced=["Perplexity", "Grok"]) == plain


def test_the_unpriced_draft_is_gone_and_the_question_has_no_slot_for_it():
    assert not hasattr(g, "SPEND_UNPRICED_DRAFT") and "{unpriced}" not in g.SPEND_QUESTION_DRAFT
