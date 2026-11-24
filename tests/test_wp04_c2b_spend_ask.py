"""WP04 round C2b, item 1, the gateway's side: EOM's yes to a tracker plan's cost is a gate, not a tool argument.

It spends, so it is asked on the owner's own screen (the AI app's own form, or the page's route from the owner's own page) and
kept in this process's memory only, for REMOVAL_FRESH_S, used once. The owner sees the plan's estimated cost, and the name they
answer for names the site and that cost, so a yes to one plan is never read as a yes to another.
"""
from __future__ import annotations

import asyncio
import time

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as page

POST = {"gate": g.SPEND_GATE, "product": "eom", "answer": "yes"}
BAD = (400, {"error": "bad_request"})


@pytest.fixture(autouse=True)
def _nothing_asked_and_no_yes_said():
    g.clear_spend()
    yield
    g.clear_spend()


def form_says(monkeypatch, answer):
    """The AI app's own form, answered; it keeps the words it was asked with."""
    asked = []

    async def elicited(ctx, check):
        asked.append(check.buyer_does)
        return answer

    monkeypatch.setattr(g, "_try_elicit", elicited)
    return asked


def ask(cost=12.5, site="shop"):
    return asyncio.run(g.ask_to_spend(None, site, cost, f"plan-{cost}"))


def test_the_question_names_the_site_and_the_estimate(monkeypatch):
    asked = form_says(monkeypatch, None)
    ask(12.5, "shop")
    assert len(asked) == 1 and "shop" in asked[0] and asked[0].endswith("Type yes to run it, or skip to go on without it.")
    assert asked[0].count("$12.50") == 1 and "CoreForged charges nothing for the run" in asked[0], "the API estimate only (C2d3)"
    assert "{cost}" in g.SPEND_QUESTION_DRAFT


def test_the_apps_form_says_yes_or_no(monkeypatch):
    form_says(monkeypatch, "yes")
    assert ask()["verdict"] == "pass"
    form_says(monkeypatch, "no")
    assert ask(13.0)["verdict"] == "refuse"


def test_no_form_means_the_answer_is_waited_for_under_the_plans_name(monkeypatch):
    form_says(monkeypatch, None)
    assert ask(12.5, "shop")["verdict"] != "pass" and g.pending_spend() == "shop | $12.50 | plan-12.5"


def test_a_yes_from_the_owners_own_page_that_names_the_plan_counts_once(monkeypatch):
    form_says(monkeypatch, None)
    ask(12.5, "shop")
    name = g.pending_spend()
    elsewhere = page._gate_answer({**POST, "name": name}, owner_screen=False)
    assert elsewhere[0] == 200 and elsewhere[1]["elsewhere"] is True and g._SPEND._yes == {}
    code, body = page._gate_answer({**POST, "name": name}, owner_screen=True)
    assert code == 200 and body["verdict"] == "pass" and body["source"] == "page"
    assert ask(12.5, "shop")["already_given"] is True, "the tool's next call finds the yes"
    g.clear_spend()  # the tool used it
    assert ask(12.5, "shop").get("already_given") is not True and g._SPEND._yes == {}


def test_a_yes_to_one_plan_is_not_a_yes_to_another(monkeypatch):
    form_says(monkeypatch, None)
    ask(12.5, "shop")
    stale = g.pending_spend()
    ask(40.0, "shop")  # the plan changed since the page showed the first
    assert page._gate_answer({**POST, "name": stale}, owner_screen=True) == BAD
    assert page._gate_answer(dict(POST), owner_screen=True) == BAD, "no name is no answer"
    assert g._SPEND._yes == {} and ask(40.0, "shop")["verdict"] != "pass"


def test_nothing_asked_means_the_page_has_nothing_to_take():
    assert page._gate_answer({**POST, "name": "shop | $12.50 | plan-12.5"}, owner_screen=True) == BAD


def test_an_ask_and_a_yes_go_stale_in_memory(monkeypatch):
    form_says(monkeypatch, None)
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    ask()
    assert page._gate_answer({**POST, "name": g.pending_spend()}, owner_screen=True)[1]["verdict"] == "pass"
    now[0] += g.REMOVAL_FRESH_S + 1
    assert g.pending_spend() is None and g._SPEND._yes == {}
    assert ask()["verdict"] != "pass"


def test_the_removal_and_the_spend_are_asked_apart(monkeypatch):
    form_says(monkeypatch, None)
    asyncio.run(g.ask_to_remove(None, "alpha"))
    ask(12.5, "shop")
    assert g.pending_removal() == "alpha" and g.pending_spend() == "shop | $12.50 | plan-12.5"
    assert page._gate_answer({"gate": g.REMOVE_KEY_GATE, "product": "k", "answer": "yes", "name": "shop | $12.50 | plan-12.5"},
                             owner_screen=True) == BAD
    g.clear_removal()
