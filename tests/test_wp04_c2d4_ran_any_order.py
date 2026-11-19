"""WP04 round C2d4, item 7: "ran this hour" ignores order (CipherWard's C2d3 note 7).

Reordering the prompts file changes the plan's exact digest, so the question lost SPEND_AGAIN for a plan that had just run. The caller now
gives the plan's order-free key too, and the question asks in his words when the same plan ran in another order. The owner's yes stays bound
to the exact digest.
"""
from __future__ import annotations

import asyncio
import hashlib

import pytest

from coreforged_mcp import cfmcp_gate as g

SITE = "C:\\site"
FIRST, REORDERED = hashlib.sha256(b"plan, one order").hexdigest(), hashlib.sha256(b"plan, another order").hexdigest()
KEY = hashlib.sha256(b"the plan, any order").hexdigest()
HIS_AGAIN = "This plan already ran within the last hour."


@pytest.fixture(autouse=True)
def form(monkeypatch):
    seen = []

    async def no_answer(ctx, check):
        seen.append(check.buyer_does)
        return None

    monkeypatch.setattr(g, "_try_elicit", no_answer)
    g.clear_spend()
    g.clear_spend_grants()
    assert g.grant_spend(SITE, FIRST, 3, again_key=KEY).charge(1)  # the plan ran, in its first order
    yield seen
    g.clear_spend()
    g.clear_spend_grants()


def ask(form, plan, **more):
    g.clear_spend()
    asyncio.run(g.ask_to_spend(None, SITE, 0.42, plan, what="2 questions to Alpha for 2026-11", requests=3, **more))
    return form[-1], g.pending_spend()


def test_the_same_plan_in_another_order_still_asks_in_his_words_and_the_yes_stays_exact(form):
    said, name = ask(form, REORDERED, again_key=KEY)
    assert HIS_AGAIN in said and name.endswith(REORDERED) and g.spend_grant(SITE, REORDERED) is None


def test_another_plan_or_no_key_reads_as_before(form):
    assert HIS_AGAIN not in ask(form, REORDERED, again_key=hashlib.sha256(b"another plan").hexdigest())[0]
    assert HIS_AGAIN not in ask(form, REORDERED)[0]
    assert HIS_AGAIN in ask(form, FIRST)[0]
