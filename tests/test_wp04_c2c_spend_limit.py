"""WP04 round C2c, item 2: the owner's yes is the ceiling on what EOM's tracker may spend with the assistants' keys.

The yes is held here, in memory, as a grant for exactly one site folder and one plan digest. A run charges each request against it before the request
is sent, and stops before the one that would pass the ceiling. The question the owner is asked says so: EOM stops the run at the amount, and
sends to no assistant whose price isn't known.
"""
from __future__ import annotations

import asyncio
import hashlib
import math

import pytest

from coreforged_mcp import cfmcp_gate as g

SITE = "/clients/one/website"
PLAN = hashlib.sha256(b"plan").hexdigest()


@pytest.fixture(autouse=True)
def _clean():
    g.clear_spend_grants()
    g.clear_spend()
    yield
    g.clear_spend_grants()
    g.clear_spend()


def test_a_request_that_would_pass_the_ceiling_is_refused_and_charges_nothing():
    grant = g.grant_spend(SITE, PLAN, 0.30)
    assert [grant.charge(0.10), grant.charge(0.10), grant.charge(0.10)] == [True, True, True]  # the ceiling itself is allowed
    assert grant.charge(0.01) is False and abs(grant.spent - 0.30) < 1e-9
    other = g.grant_spend(SITE, "b" * 64, 0.25)
    assert other.charge(0.20) is True and other.charge(0.10) is False and abs(other.spent - 0.20) < 1e-9


def test_an_amount_that_is_not_a_plain_number_is_refused_and_charges_nothing():
    grant = g.grant_spend(SITE, PLAN, 1.0)
    for cost in (math.nan, math.inf, -0.5, True, "0.1", None):
        assert grant.charge(cost) is False, cost
    assert grant.spent == 0.0


def test_a_grant_is_for_exactly_one_site_and_one_plan():
    grant = g.grant_spend(SITE, PLAN, 2.0)
    assert g.spend_grant(SITE, PLAN) is grant
    assert g.spend_grant("/clients/two/website", PLAN) is None and g.spend_grant(SITE, "c" * 64) is None
    assert g.spend_grant(SITE.upper(), PLAN) is None, "a folder is named whole, never matched loosely"


def test_a_new_yes_for_the_same_site_and_plan_starts_a_new_ledger():
    first = g.grant_spend(SITE, PLAN, 1.0)
    first.charge(1.0)
    second = g.grant_spend(SITE, PLAN, 1.0)
    assert second is not first and second.spent == 0.0 and g.spend_grant(SITE, PLAN) is second


def test_a_grant_goes_stale(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(g.time, "monotonic", lambda: now[0])
    g.grant_spend(SITE, PLAN, 1.0)
    now[0] += g.SPEND_GRANT_FRESH_S - 1
    assert g.spend_grant(SITE, PLAN) is not None
    now[0] += 2
    assert g.spend_grant(SITE, PLAN) is None


def test_a_grant_needs_a_site_a_plan_and_a_ceiling_above_zero():
    for site, plan, ceiling in (("", PLAN, 1.0), (SITE, "", 1.0), (None, PLAN, 1.0), (SITE, PLAN, 0), (SITE, PLAN, -1.0),
                                (SITE, PLAN, math.nan), (SITE, PLAN, True), (SITE, PLAN, "2")):
        with pytest.raises(ValueError):
            g.grant_spend(site, plan, ceiling)


def test_a_run_opens_only_on_a_grant_and_only_in_the_call_that_opened_it():
    grant = g.grant_spend(SITE, PLAN, 1.0)
    with pytest.raises(TypeError):
        with g.spend_run(None):
            pass
    seen = {}

    async def other_call():
        await asyncio.sleep(0)
        seen["other"] = g._open_run.get()

    async def the_run():
        with g.spend_run(grant):
            seen["inside"] = g._open_run.get()
            await asyncio.sleep(0)  # the other call, made before the run opened, runs meanwhile
        seen["after"] = g._open_run.get()

    async def both():
        stranger = asyncio.create_task(other_call())
        await the_run()
        await stranger

    asyncio.run(both())
    assert seen["inside"] is grant and seen["after"] is None and seen["other"] is None


def test_the_question_says_the_run_stops_at_the_amount_and_unpriced_assistants_dont_run(monkeypatch):
    asked = []

    async def form(ctx, check):
        asked.append(check.buyer_does)
        return None

    monkeypatch.setattr(g, "_try_elicit", form)
    asyncio.run(g.ask_to_spend(None, SITE, 2.0, PLAN, unpriced=["Perplexity"]))
    said = asked[0]
    assert "EOM stops the run before any request that would pass that amount, and makes no other paid calls" in said
    assert "The price of Perplexity isn't known, so EOM won't run that part." in said
    assert "may cost more" not in said and "makes no paid calls itself" not in said and said.endswith("Approve up to $2.00? Type yes or no.")
