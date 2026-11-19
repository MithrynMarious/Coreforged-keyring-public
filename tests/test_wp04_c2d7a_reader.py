"""WP04 round C2d7a, item 1: the spend question is read leniently again, as release 1.5.4 read a yes (round A8's "1) a").

A clear yes runs it and a clear skip skips it: "y", "sure", "ok", "Skip it", "ok, skip", "yes, skip it" and "no" are taken as given. A reply
that negates skip, holds a yes and a skip that conflict, or says "not yet" in any spelling is asked again, and records nothing. The replies
are CipherWard's 42 from its C2d4 probe, taken at the page route: each reads as given, or is asked again.
"""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_gate as g

NAME = "C:\\site | $0.42 | " + "d" * 64
RUNS = ["yes", "Yes", "YES!", "y", "yes please", "sure", "ok", "yes, run it"]
SKIPS = ["skip", "Skip it", "skip for now", "no", "No thanks", "nope", "yes skip", "ok, skip", "sure, skip it", "yeah skip",
         "go ahead and skip", "okay, skip for now", "yes, skip it", "please skip", "no, skip it", "nah, skip", "skipping is fine"]
AGAIN = ["go ahead", "run it", "not now", "later", "yes, don't skip", "don't skip it, yes", "yes - no need to skip", "no skip, run it",
         "maybe", "yes\u200b", "\uff59\uff45\uff53", "skip? no way", "I wouldn't skip it", "not sure, skip",
         "skip it, I don't want to spend", "let's not skip", "never skip"]
# Beyond the 42: "not yet" in its spellings, conflicts, a question, and n't forms with a curly apostrophe or none.
MORE_AGAIN = ["not yet", "NOT YET!", "not-yet", "not_yet", "notyet", "ok, not yet", "skip, not yet", "yes, no", "no, yes",
              "skip it, yes", "skip or run it", "yes or skip", "skip?", "I wouldn\u2019t skip it", "dont skip", "yes, run it, skip"]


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


def test_the_42_replies_are_cipherwards():
    assert len(RUNS) + len(SKIPS) + len(AGAIN) == 42 and len(set(RUNS + SKIPS + AGAIN)) == 42


@pytest.mark.parametrize("reply", RUNS + SKIPS + AGAIN + MORE_AGAIN)
def test_each_reply_reads_as_given_or_is_asked_again(monkeypatch, reply):
    result = at_the_page(monkeypatch, reply)
    want = "pass" if reply in RUNS else "refuse" if reply in SKIPS else "not_yet"
    assert result.get("verdict") == want, (reply, result)
    if want == "not_yet":
        assert result["assumption"].startswith("I couldn't tell yes from skip in"), reply
