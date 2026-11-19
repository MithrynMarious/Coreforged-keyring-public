"""WP04 round C2d3, items 1 and 2: the spend question states the usage and the cost and offers skip, and a second run asks in his words.

His round-2 answers (2026-11-19, his_batch/decisions_1118.md, "His round-2 answers"): no API-free way covers the API assistants, so "we should
state the usage and cost and give them the option to skip (no gated experience)". The question names the plan, its request count and EOM's
estimate, which the AI providers bill to the owner's own API accounts, and says CoreForged charges nothing. For a plan that already ran this
hour it asks in his words, with the AI's recommendation after them under a label, and asks only once. The recommendation never changes what
a yes approves.
"""
from __future__ import annotations

import asyncio
import hashlib

import pytest

from coreforged_mcp import cfmcp_gate as g

SITE = "/clients/one/website"
PLAN = hashlib.sha256(b"plan").hexdigest()
WHAT = "12 questions to ChatGPT, Gemini for 2026-11"
HIS_AGAIN = ("This plan already ran within the last hour. If there have been significant changes you could run it again, if not it could be "
             "a waste. Would you like to run it again?")
CHOICE = "Type yes to run it, or skip to go on without it."


@pytest.fixture(autouse=True)
def _clean():
    g.clear_spend_grants()
    g.clear_spend()
    yield
    g.clear_spend_grants()
    g.clear_spend()


def ask(monkeypatch, cost=0.36, **more):
    asked = []

    async def form(ctx, check):
        asked.append(check.buyer_does)
        return None

    monkeypatch.setattr(g, "_try_elicit", form)
    asyncio.run(g.ask_to_spend(None, SITE, cost, PLAN, what=WHAT, **more))
    name = g.pending_spend()
    g.clear_spend()
    return asked[-1], name


def ran_once():
    grant = g.grant_spend(SITE, PLAN, 3)
    assert grant.charge(1)


def test_the_question_states_the_usage_and_the_cost_and_that_coreforged_charges_nothing(monkeypatch):
    said, _ = ask(monkeypatch, requests=24)
    assert WHAT in said and "sends 24 requests to the AI assistants through your own API keys" in said
    assert "EOM estimates their cost at $0.36, which the AI providers bill to your own API accounts." in said
    assert "CoreForged charges nothing for the run." in said and "Your answer goes in the site's change log." in said
    assert said.endswith("Run it? " + CHOICE)


def test_one_request_and_a_cost_under_a_cent_read_true(monkeypatch):
    said, _ = ask(monkeypatch, requests=1, cost=0.0)
    assert "sends 1 request to" in said and "their cost at under $0.01," in said


def test_a_plan_that_already_ran_asks_in_his_words_and_only_once(monkeypatch):
    ran_once()
    said, _ = ask(monkeypatch, requests=3)
    assert g.SPEND_AGAIN_DRAFT == " " + HIS_AGAIN
    assert said.count(HIS_AGAIN) == 1 and "Run it?" not in said and said.endswith(HIS_AGAIN + " " + CHOICE)


def test_the_ais_recommendation_shows_after_his_words_labelled_visible_and_capped(monkeypatch):
    ran_once()
    said, _ = ask(monkeypatch, requests=3, advice="Nothing changed‮ since\nthe last run. " + "x" * 1000)
    label = "Your AI's recommendation, in its own words:"
    assert said.index(HIS_AGAIN) < said.index(label) < said.index(CHOICE)
    assert "\\u202e" in said and "‮" not in said and "\\u000a" in said and "\n" not in said
    assert "x" * (g.SPEND_ADVICE_MAX + 1) not in said and len(said) < 1400


def test_a_first_run_shows_no_recommendation(monkeypatch):
    said, _ = ask(monkeypatch, requests=3, advice="Run it, it is new.")
    assert "Run it, it is new." not in said and "recommendation" not in said


def test_the_recommendation_never_changes_what_a_yes_approves(monkeypatch):
    ran_once()
    _, plain = ask(monkeypatch, requests=3)
    _, advised = ask(monkeypatch, requests=3, advice="Two pages changed since the last run.")
    assert plain == advised and plain.endswith(PLAN)
