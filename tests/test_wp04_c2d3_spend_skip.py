"""WP04 round C2d3, items 1 and 3: on the owner's screen only a clear yes runs the plan; skip, or a typed "no", goes on without it.

His round-2 answer offers the owner skip, with no gated experience. A reply that says skip is a skip, and so is a typed "no"; anything else runs
nothing and is asked again. A skip the menu page's route takes is heard by EOM's next call, once, so the owner is not asked again. The terminal
sitting's retry-or-skip choice and the spend question's skip are separate reads: neither can be taken for the other.
"""
from __future__ import annotations

import asyncio
import hashlib

import pytest

from coreforged_mcp import cfmcp_gate as g

SITE = "/clients/one/website"
PLAN = hashlib.sha256(b"plan").hexdigest()


@pytest.fixture(autouse=True)
def _clean():
    g.clear_spend_grants()
    g.clear_spend()
    yield
    g.clear_spend_grants()
    g.clear_spend()


def replies(*given):
    it = iter(given)
    return lambda prompt: next(it, None)


def form_says(monkeypatch, reply):
    async def form(ctx, check):
        return reply

    monkeypatch.setattr(g, "_try_elicit", form)
    return asyncio.run(g.ask_to_spend(None, SITE, 0.36, PLAN, what="3 questions to ChatGPT for 2026-11", requests=3))


@pytest.mark.parametrize("reply", ["skip", "Skip", "skip.", "no", "No!"])
def test_skip_or_a_typed_no_is_a_skip(monkeypatch, reply):
    assert form_says(monkeypatch, reply)["verdict"] == "refuse"


def test_only_a_clear_yes_runs_it_and_anything_else_asks_again(monkeypatch):
    assert form_says(monkeypatch, "yes")["verdict"] == "pass"
    for reply in ("yes, skip", "Skip it", "skip please", "No thanks"):  # clear skips, as round C2d7a reads them
        g.clear_spend()
        assert form_says(monkeypatch, reply)["verdict"] == "refuse", reply
    for reply in ("maybe", "not now", "what does it cost?", "retry", "don't skip"):
        g.clear_spend()
        assert form_says(monkeypatch, reply)["verdict"] not in ("pass", "refuse"), reply


def test_a_skip_on_the_page_is_heard_by_the_next_ask_once(monkeypatch):
    assert form_says(monkeypatch, None)["verdict"] not in ("pass", "refuse")
    name = g.pending_spend()
    taken = asyncio.run(g.take_spend_answer("skip", name))
    assert taken["verdict"] == "refuse" and g.pending_spend() is None
    heard = form_says(monkeypatch, None)
    assert heard["verdict"] == "refuse" and heard["source"] == "page"
    assert form_says(monkeypatch, None)["verdict"] not in ("pass", "refuse")  # heard once; the next call asks afresh


def test_the_sittings_skip_and_the_spend_questions_skip_are_separate_reads(monkeypatch):
    form_says(monkeypatch, None)
    name = g.pending_spend()
    assert g._retry_or_skip(replies("skip")) == "skip"
    assert g.pending_spend() == name and g.spend_grant(SITE, PLAN) is None  # the sitting's skip never answers the spend question
    assert g.read_answer("retry", g._SPEND.expects)[0] not in ("pass", "refuse")  # and the sitting's word is no answer to the spend question
    assert g._retry_or_skip(replies("yes", "no", "run it")) == "skip"  # the sitting reads only its own two words
