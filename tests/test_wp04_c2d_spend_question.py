"""WP04 round C2d, item 1: the owner's spend question names no cost.

His note on the question: the budget is for the AI agent to prevent overrun, not for the human to see; to people on subscription models there
is no visible cost, and a figure makes them wonder whether CoreForged charges them. So the question asks to run the tracker for the site's
folder, says what the plan is, says once that the run uses the owner's own API keys so their AI providers may bill the usage, and names no
dollar figure, price or cost. An assistant with no known price is not in it. A plan that already ran this hour says so, without a figure.
"""
from __future__ import annotations

import asyncio
import hashlib
import re

import pytest

from coreforged_mcp import cfmcp_gate as g

SITE = "/clients/one/website"
PLAN = hashlib.sha256(b"plan").hexdigest()
WHAT = "12 questions to ChatGPT, Gemini for 2026-11"
MONEY = re.compile(r"\$|\bcosts?\b|\bpric\w*|\bdollars?\b|\bestimate\w*|\bamount\b|\bcheap\w*|\d+\.\d\d", re.I)


@pytest.fixture(autouse=True)
def _clean():
    g.clear_spend_grants()
    g.clear_spend()
    yield
    g.clear_spend_grants()
    g.clear_spend()


def question(monkeypatch, plan=PLAN, **more):
    asked = []

    async def form(ctx, check):
        asked.append(check.buyer_does)
        return None

    monkeypatch.setattr(g, "_try_elicit", form)
    asyncio.run(g.ask_to_spend(None, SITE, 2.0, plan, what=WHAT, **more))
    g.clear_spend()
    return asked[-1]


def test_the_question_names_a_figure_only_as_the_api_estimate(monkeypatch):
    said = question(monkeypatch)
    estimate = "EOM estimates their cost at $2.00, which the AI providers bill to your own API accounts."
    assert said.count(estimate) == 1 and MONEY.search(said.replace(estimate, "")) is None, said
    assert "/clients/one/website" in said and WHAT in said and said.endswith("Run it? Type yes to run it, or skip to go on without it.")


def test_it_says_once_that_the_owners_own_keys_are_used_and_their_providers_may_bill(monkeypatch):
    said = question(monkeypatch)
    assert said.count("your own API keys") == 1 and "which the AI providers bill to your own API accounts" in said


def test_an_assistant_with_no_known_price_is_not_in_the_question(monkeypatch):
    said = question(monkeypatch, unpriced=["Perplexity"])
    assert "Perplexity" not in said and said == question(monkeypatch)
    assert not hasattr(g, "SPEND_UNPRICED_DRAFT")


def test_a_second_yes_for_a_plan_that_already_ran_this_hour_says_so_without_a_figure(monkeypatch):
    assert g.SPEND_AGAIN_DRAFT.strip() not in question(monkeypatch)
    grant = g.grant_spend(SITE, PLAN, 3)
    assert g.SPEND_AGAIN_DRAFT.strip() not in question(monkeypatch), "a yes with no request sent is not a run"
    assert grant.charge(1)
    again = question(monkeypatch)
    assert "This plan already ran within the last hour. If there have been significant changes you could run it again, if not it could be a waste. Would you like to run it again?" in again and MONEY.search(g.SPEND_AGAIN_DRAFT) is None, again
    assert g.SPEND_AGAIN_DRAFT.strip() not in question(monkeypatch, plan=hashlib.sha256(b"another plan").hexdigest())


def test_the_ai_is_never_told_to_put_a_cost_to_the_owner():
    said = g.SPEND_SIDE_DOOR_DRAFT.lower()
    assert "cost" not in said and "ask the owner to approve it with eom_tracker_approve" in said
