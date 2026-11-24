"""WP04 round C2b3, finding 1: EOM's spend yes is bound to the whole site folder and to the whole plan.

It was bound to the folder's last name and the cost, so two sites in folders both called "website", at one cost, were one ask, and a yes for
one approved the other. The ask is now named by the full folder, the cost and a digest of the plan, and the question shows the folder (under
the home folder shortened to ~/...) and what the plan is. A yes for one site or plan is never a yes for another: not the form's, not the page's,
and the terminal has no way to answer it at all.
"""
from __future__ import annotations

import asyncio
import hashlib
import os

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as page

POST = {"gate": g.SPEND_GATE, "product": "eom", "answer": "yes"}
BAD = (400, {"error": "bad_request"})
ONE = os.path.join(os.sep, "clients", "one", "website")
TWO = os.path.join(os.sep, "clients", "two", "website")


@pytest.fixture(autouse=True)
def _nothing_asked_and_no_yes_said():
    g.clear_spend()
    yield
    g.clear_spend()


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def form_says(monkeypatch, answer):
    """The AI app's own form, answered; it keeps the words it was asked with."""
    asked = []

    async def elicited(ctx, check):
        asked.append(check.buyer_does)
        return answer

    monkeypatch.setattr(g, "_try_elicit", elicited)
    return asked


def ask(site, cost=2.0, plan="questions-a", what="3 questions to ChatGPT for 2026-11"):
    return asyncio.run(g.ask_to_spend(None, site, cost, digest(plan), what=what))


def test_two_folders_with_one_last_name_and_one_cost_are_two_asks(monkeypatch):
    form_says(monkeypatch, None)
    ask(ONE)
    first = g.pending_spend()
    ask(TWO)
    second = g.pending_spend()
    assert first != second and ONE in first and TWO in second, "the whole folder is in the name, not its last part"


def test_a_page_yes_for_one_site_is_not_a_yes_for_the_other(monkeypatch):
    form_says(monkeypatch, None)
    ask(ONE)
    first = g.pending_spend()
    assert page._gate_answer({**POST, "name": first}, owner_screen=True)[1]["verdict"] == "pass", "the owner's yes to site one"
    assert ask(TWO)["verdict"] != "pass", "site two is another ask: nobody has said yes to it"
    assert page._gate_answer({**POST, "name": first}, owner_screen=True) == (200, {"verdict": "already", "assumption": "You already answered this.", "source": None}), "the first ask was answered; nothing again"
    assert list(g._SPEND._yes) == [first]
    assert ask(ONE)["already_given"] is True, "site one still finds its own yes"


def test_the_same_site_and_cost_with_other_questions_is_another_ask(monkeypatch):
    form_says(monkeypatch, None)
    ask(ONE, plan="questions-a")
    a = g.pending_spend()
    assert page._gate_answer({**POST, "name": a}, owner_screen=True)[1]["verdict"] == "pass"
    assert ask(ONE, plan="questions-b")["verdict"] != "pass"
    b = g.pending_spend()
    assert a != b and a.rsplit(" | ", 1)[0] == b.rsplit(" | ", 1)[0], "one site and one cost, told apart by the plan's digest alone"
    assert page._gate_answer({**POST, "name": a}, owner_screen=True) == (200, {"verdict": "already", "assumption": "You already answered this.", "source": None})


def test_the_forms_yes_to_one_plan_is_not_a_yes_to_another_site_or_plan(monkeypatch):
    form_says(monkeypatch, "yes")
    assert ask(ONE, plan="a")["verdict"] == "pass"
    form_says(monkeypatch, None)  # the owner doesn't answer the next
    assert ask(ONE, plan="b")["verdict"] != "pass" and ask(TWO, plan="a")["verdict"] != "pass"
    assert g._SPEND._yes == {}, "a form's yes is not kept for another call to find"


def test_the_terminal_has_no_way_to_answer_it_so_it_records_no_yes_for_any_plan(monkeypatch, tmp_path):
    form_says(monkeypatch, None)
    gate = g._SPEND.gate("Approve?")
    assert "tty" in gate.paths["default"].sources, "the way lists the terminal, but nothing in the engine reads an answer from it"
    result = asyncio.run(g.answer_from_buyer(None, gate, "default", str(tmp_path / "ask.json")))
    assert result["verdict"] != "pass" and g._SPEND._yes == {}
    assert ask(ONE)["verdict"] != "pass" and ask(TWO)["verdict"] != "pass"


def test_the_question_shows_the_folder_under_the_home_folder_and_what_the_plan_is(monkeypatch, tmp_path):
    home = tmp_path / "home"
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    one, two = home / "clients" / "one" / "website", home / "clients" / "two" / "website"
    outside = tmp_path / "elsewhere" / "website"
    asked = form_says(monkeypatch, None)
    for site in (one, two, outside):
        ask(str(site), what="3 questions to ChatGPT for 2026-11")
    shown_one, shown_two, shown_outside = asked
    assert os.path.join("~", "clients", "one", "website") in shown_one and str(home) not in shown_one
    assert os.path.join("~", "clients", "two", "website") in shown_two and shown_one != shown_two, "two sites never read alike"
    assert str(outside) in shown_outside, "outside the home folder the whole folder is shown"
    assert "3 questions to ChatGPT for 2026-11" in shown_one and shown_one.count("$") == 1 and "which the AI providers bill to your own API accounts" in shown_one and shown_one.endswith("Type yes to run it, or skip to go on without it.")


def test_an_ask_with_no_site_or_no_plan_is_refused():
    for site, plan in (("", digest("a")), (ONE, ""), (None, digest("a")), (ONE, None)):
        with pytest.raises(ValueError):
            asyncio.run(g.ask_to_spend(None, site, 2.0, plan))
