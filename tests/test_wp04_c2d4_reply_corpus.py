"""WP04 round C2d4, item 3: the spend question never records an answer the owner didn't give (CipherWard's C2d3 finding 3, its corpus).

The rulebook's reply rule stands: a reply recorded as an answer the owner didn't give is blocking. So a reply that negates skip ("yes, don't
skip"), or holds both a yes and a skip ("yes skip"), is asked again. A clear skip, or a typed no, is a skip; a clear yes runs it; every
reply with no skip in it reads exactly as read_yes reads it. The replies are CipherWard's 26, taken at the page route.
"""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_gate as g

NAME = "C:\\site | $0.42 | " + "d" * 64
REPLIES = ["yes", "Yes", "YES!", "y", "yes please", "sure", "ok", "go ahead", "run it", "yes, run it",
           "skip", "Skip it", "skip for now", "no", "No thanks", "nope", "not now", "later",
           "yes, don't skip", "don't skip it, yes", "yes - no need to skip", "no skip, run it", "yes skip",
           "maybe", "yes\u200b", "\uff59\uff45\uff53"]
SKIPS = {"skip", "Skip it", "skip for now"}
ASKED_AGAIN = {"yes, don't skip", "don't skip it, yes", "yes - no need to skip", "no skip, run it", "yes skip"}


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
    return (asyncio.run(g.take_spend_answer(reply, NAME)) or {}).get("verdict")


def test_the_corpus_at_the_page(monkeypatch):
    for reply in REPLIES:
        verdict = at_the_page(monkeypatch, reply)
        if reply in SKIPS:
            assert verdict == "refuse", reply
        elif reply in ASKED_AGAIN:
            assert verdict not in ("pass", "refuse"), reply
        else:  # no skip in it: read as read_yes reads it, so a yes runs it, a no is a skip, and anything else is asked again
            expected = g.read_yes(reply)[0]
            assert (verdict == expected) if expected in ("pass", "refuse") else verdict not in ("pass", "refuse"), reply


def test_the_counts(monkeypatch):
    verdicts = [at_the_page(monkeypatch, reply) for reply in REPLIES]
    assert verdicts.count("refuse") == len(SKIPS) + sum(g.read_yes(r)[0] == "refuse" for r in REPLIES if "skip" not in r.lower())
    assert not any(v in ("pass", "refuse") for r, v in zip(REPLIES, verdicts) if r in ASKED_AGAIN)
