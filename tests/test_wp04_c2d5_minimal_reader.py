"""WP04 round C2d5, item 2: the owner's screen reads only the words the question names (CipherWard's C2d4 finding 2; round A's reader).

"yes" runs it, and "skip" or "no" skips it, ignoring case, spaces and end punctuation. Anything else, "I wouldn't skip it", "skip? no way"
and "ok, skip" included, records nothing and is asked again with SPEND_READ_UNSURE. So no reply is ever recorded as an answer the owner
didn't give. The replies are CipherWard's 26 and its 16 new ones, taken at the page route.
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
RUNS = {"yes", "Yes", "YES!", "  yes  ", "Yes.", "yes?"}
SKIPS = {"skip", "no", "Skip.", "NO!", " skip "}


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
def test_only_the_named_words_count(monkeypatch, reply):
    result = at_the_page(monkeypatch, reply)
    if reply in RUNS or reply == "YES!" or reply in ("yes", "Yes"):
        assert result["verdict"] == "pass", reply
    elif reply in SKIPS or reply in ("skip", "no"):
        assert result["verdict"] == "refuse", reply
    else:
        assert result["verdict"] not in ("pass", "refuse"), reply
        assert result["assumption"].startswith("I couldn't tell yes from skip in"), reply
