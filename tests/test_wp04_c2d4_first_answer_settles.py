"""WP04 round C2d4, item 4: the first answer on the page settles the ask (CipherWard's C2d3 note 4, its test_yes_then_skip_on_the_page).

After a yes, a later skip on the page records nothing, and the asker's next call still hears the yes ("You already answered this."); the
other way round, after a skip a later yes records nothing, and the asker hears the skip. No skip stays recorded beside a live yes. The
card's route says "You already answered this." to the second answer.
"""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as wp

NAME = "C:\\site | $0.42 | " + "d" * 64


@pytest.fixture(autouse=True)
def _clean():
    g.clear_spend()
    yield
    g.clear_spend()


def open_ask(monkeypatch):
    real = g.answer_from_buyer

    async def not_yet(ctx, gate, path_name, out, **kw):
        return {"verdict": "not_yet", "waiting": True}

    monkeypatch.setattr(g, "answer_from_buyer", not_yet)
    try:
        return asyncio.run(g._SPEND.ask(None, NAME, "Type yes to run it, or skip to go on without it."))
    finally:
        monkeypatch.setattr(g, "answer_from_buyer", real)


@pytest.mark.parametrize("first, second, heard", [("yes", "skip", "pass"), ("skip", "yes", "refuse")])
def test_the_first_answer_on_the_page_settles_the_ask(monkeypatch, first, second, heard):
    open_ask(monkeypatch)
    assert asyncio.run(g.take_spend_answer(first, NAME))["verdict"] == heard
    assert asyncio.run(g.take_spend_answer(second, NAME)) is None  # the second answer is taken nowhere
    code, said = wp._gate_answer({"gate": g.SPEND_GATE, "answer": second, "name": g.ask_id(NAME)}, owner_screen=True)
    assert (code, said["verdict"], said["assumption"]) == (200, "already", "You already answered this.")
    nxt = open_ask(monkeypatch)
    assert nxt["verdict"] == heard and nxt["already_given"] is True and nxt["assumption"] == "You already answered this."
