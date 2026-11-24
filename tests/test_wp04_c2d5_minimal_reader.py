"""WP04 round C2d5, item 2, as round C2d7a item 1 reads it: the spend question is read leniently, as release 1.5.4 read a yes.

A clear yes runs it ("y", "sure", "ok", "yes please"), and a clear skip skips it ("Skip it", "ok, skip", "yes, skip it", "No thanks"). A
reply that negates skip, holds a yes and a skip that conflict, or says "not yet" records nothing and is asked again with SPEND_READ_UNSURE.
The replies are CipherWard's 26 and its 16 new ones, taken at the page route.
"""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_gate as g

NAME = "C:\\site | $0.42 | " + "d" * 64
REPLIES = ["yes", "Yes", "YES!", "y", "yes please", "sure", "ok", "go ahead", "run it", "yes, run it",
           "skip", "Skip it", "skip for now", "no", "No thanks", "nope", "not now", "later",
           "yes, don't skip", "don't skip it, yes", "yes - no need to skip", "no skip, run it", "yes skip",
           "maybe", "yes\u200b", "\uff59\uff45\uff53",
           "ok, skip", "sure, skip it", "yeah skip", "go ahead and skip", "okay, skip for now", "yes, skip it", "please skip",
           "no, skip it", "nah, skip", "skip? no way", "I wouldn't skip it", "not sure, skip", "skip it, I don't want to spend",
           "let's not skip", "never skip", "skipping is fine"]
RUNS = {"yes", "Yes", "YES!", "  yes  ", "Yes.", "yes?", "y", "yes please", "sure", "ok", "yes, run it"}
SKIPS = {"skip", "no", "Skip.", "NO!", " skip ", "Skip it", "skip for now", "No thanks", "nope", "yes skip", "ok, skip", "sure, skip it",
         "yeah skip", "go ahead and skip", "okay, skip for now", "yes, skip it", "please skip", "no, skip it", "nah, skip",
         "skipping is fine"}


@pytest.fixture(autouse=True)
def _clean():
    g.clear_spend()
    yield
    g.clear_spend()


def at_the_page(monkeypatch, reply):
    real = g.answer_from_buyer

    async def not_yet(ctx, gate, path_name, out, **kw):
        return {"verdict": "not_yet", "waiting": True}

    g.clear_spend()
    monkeypatch.setattr(g, "answer_from_buyer", not_yet)
    try:
        asyncio.run(g._SPEND.ask(None, NAME, "Type yes to run it, or skip to go on without it."))
    finally:
        monkeypatch.setattr(g, "answer_from_buyer", real)
    return asyncio.run(g.take_spend_answer(reply, NAME)) or {}


@pytest.mark.parametrize("reply", sorted(set(REPLIES) | RUNS | SKIPS))
def test_clear_answers_count_and_the_rest_is_asked_again(monkeypatch, reply):
    result = at_the_page(monkeypatch, reply)
    if reply in RUNS:
        assert result["verdict"] == "pass", reply
    elif reply in SKIPS:
        assert result["verdict"] == "refuse", reply
    else:
        assert result["verdict"] not in ("pass", "refuse"), reply
        assert result["assumption"].startswith("I couldn't tell yes from skip in"), reply
