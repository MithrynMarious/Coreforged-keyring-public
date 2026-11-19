"""WP04 round C2d2, item 1: under one yes, each request goes once.

CipherWard's C2d finding: the grant charged a count and kept no request ids, so after a broken vendor reply a second run on the same yes sent the
same request again, and the plan's last request never went. The grant now keeps the ids it charged, under its own lock, and refuses a repeat: one
after another or at once, a request is charged once under a yes. A new yes starts a new ledger, ids and all.
"""
from __future__ import annotations

import threading
import time

from coreforged_mcp import cfmcp_gate as g

SITE = "C:/Sites/alpha"
PLAN = "a" * 64


def test_a_request_already_charged_under_this_yes_is_a_repeat_and_charges_nothing():
    grant = g.SpendGrant(SITE, PLAN, 3)
    assert grant.take(1, "2026-11:chatgpt:q1") == "charged"
    assert grant.take(1, "2026-11:chatgpt:q1") == "repeat"
    assert grant.spent == 1
    assert grant.take(1, "2026-11:chatgpt:q2") == "charged" and grant.spent == 2


def test_the_ceiling_is_checked_first_and_a_bad_amount_is_refused():
    grant = g.SpendGrant(SITE, PLAN, 1)
    assert grant.take(1, "r1") == "charged"
    assert grant.take(1, "r1") == "refused"  # at the ceiling, nothing more goes, a repeat or not
    assert grant.take(1, "r2") == "refused"
    for bad in (True, -1, float("nan"), "1"):
        assert g.SpendGrant(SITE, PLAN, 3).take(bad, "r1") == "refused"


def test_charge_without_an_id_is_unchanged():
    grant = g.SpendGrant(SITE, PLAN, 2)
    assert grant.charge(1) and grant.charge(1) and not grant.charge(1)
    assert grant.spent == 2


def test_a_new_yes_starts_a_new_ledger_with_no_ids():
    g.clear_spend_grants()
    first = g.grant_spend(SITE, PLAN, 3)
    assert first.take(1, "r1") == "charged"
    second = g.grant_spend(SITE, PLAN, 3)
    assert second.take(1, "r1") == "charged"
    g.clear_spend_grants()


def test_runs_at_once_in_threads_charge_each_request_once():
    for _trial in range(20):
        grant = g.SpendGrant(SITE, PLAN, 3)
        taken: list = []
        start = threading.Barrier(8)

        def go():
            start.wait()
            for rid in ("r1", "r2", "r3"):
                if grant.take(1, rid) == "charged":
                    taken.append(rid)
                time.sleep(0.002)  # the send itself, outside the lock, so the threads interleave

        threads = [threading.Thread(target=go) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert sorted(taken) == ["r1", "r2", "r3"] and grant.spent == 3
