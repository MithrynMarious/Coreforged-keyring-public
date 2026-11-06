"""HUMANGATE-279 S-07, round 3d: on the Cloud way, step 6 passes only on the KeyRing read's 200, on every route.

The buyer's yes proves their own access, not the key's, so it never passes the Cloud way's 6 alone: not through
advance, the gate tool or the page. advance runs the read itself while no pass from it is on record. A 403 or 404 gives
the plan's sentence 2 over the yes, and anything else stays not yet. The no-Cloud way still passes on the buyer's yes.
A fake door stands in for the KeyRing: it keeps no key, and nothing reaches Google or any network.
"""
import pytest

from coreforged_mcp import cfmcp_site_scan
from test_hg_s06_r1_cloud_needs_an_answer import smod  # noqa: F401  (fixture)
from test_hg_s07_r2f_adobe_walks_on_by_the_buyers_answers import ai_said, answered
from test_hg_s07_r3c_the_cloud_read_on_step_6 import CALL, SENTENCE_2, at_step_6, walk

CLOUD_UNANSWERED = True  # each test answers Cloud itself
GOOGLE_SETUP_UNANSWERED = True  # step 6's gate is this module's subject
CHANNELS = ["elicit", "page", "terminal"]
NO_ANSWER = [{"ok": False, "status": None, "problem": "missing", "error": "Add the key to the KeyRing."},
             {"ok": False, "status": 500, "error": "backend"}]


def test_gauges_repro_a_403_holds_6_over_the_buyers_yes_on_advance(smod, monkeypatch):
    j, door = at_step_6(smod, monkeypatch, {"ok": False, "status": 403, "error": "denied"})
    answered(smod, "elicit", j.GOOGLE_ACCESS, "yes")
    result = j.advance("6")
    assert "error" in result and result.get("assumption") == SENTENCE_2, result
    assert door.calls == [CALL]
    assert j._read()["gate_verdicts"]["6"] == {"verdict": "error", "source": "read"}


def test_the_page_route_to_the_gate_reads_and_fails_over_the_yes(smod, monkeypatch):
    j, _door = at_step_6(smod, monkeypatch, {"ok": False, "status": 403, "error": "denied"})
    calls = []  # the page reads through its own copy of DAM, so the gateway's read is faked for every copy
    monkeypatch.setattr(cfmcp_site_scan, "property_access", lambda *args, **kwargs: calls.append(args) or False)
    answered(smod, "page", j.GOOGLE_ACCESS, "yes")
    assert answered(smod, "page", "property_access", "yes") == "error" and calls
    assert "error" in j.advance("6")


def test_googles_200_passes_6_on_advance_with_no_yes_at_all(smod, monkeypatch):
    j, door = at_step_6(smod, monkeypatch, {"ok": True, "status": 200, "data": {}})
    assert j.advance("6").get("status") == "done" and door.calls == [CALL]
    assert j._read()["gate_verdicts"]["6"] == {"verdict": "pass", "source": "read"}
    assert j._counts(j._read(), "6") == "done"


@pytest.mark.parametrize("reply", NO_ANSWER)
@pytest.mark.parametrize("channel", CHANNELS)
def test_on_the_cloud_way_the_buyers_yes_alone_never_passes_6(smod, monkeypatch, channel, reply):
    j, _door = at_step_6(smod, monkeypatch, reply)
    answered(smod, channel, j.GOOGLE_ACCESS, "yes")
    result = j.advance("6")
    assert "error" in result and "property_access" in result.get("hint", ""), result
    assert walk(smod)["verdict"] == "not_yet"
    assert j.get_status()["google_setup"]["asking"] == []  # nothing for the buyer to answer on the Cloud way's 6


def test_a_later_200_passes_6_after_a_403(smod, monkeypatch):
    j, door = at_step_6(smod, monkeypatch, {"ok": False, "status": 403, "error": "denied"})
    assert "error" in j.advance("6")
    door.reply = {"ok": True, "status": 200, "data": {}}
    assert j.advance("6").get("status") == "done"


def test_the_no_cloud_way_still_passes_on_the_buyers_own_yes(smod):
    j = smod.journey
    ai_said(j, "ga4", "gtm")  # Cloud "no"
    answered(smod, "elicit", j.GOOGLE_ACCESS, "yes")
    assert j.advance("6").get("status") == "done"
