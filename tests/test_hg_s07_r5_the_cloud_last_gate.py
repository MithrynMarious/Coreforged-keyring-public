"""HUMANGATE-279 S-07, round 5: the Cloud way's last gate, on step 26, reads yesterday's users itself.

DAM can read the number its dashboard shows: yesterday's users in GA4's reports, by the allowlisted runReport call through
the KeyRing, as step 17 reads its count. Any number passes, 0 included, only the read passes it, and its record keeps
when it passed (D7). The no-Cloud way never meets 26. A fake stands in for the read; nothing reaches Google.
"""
import asyncio

import pytest

from buyer_answers import cloud
from coreforged_mcp import cfmcp_site_scan
from test_hg_s06_r1_cloud_needs_an_answer import smod  # noqa: F401  (fixture)
from test_hg_s06_r4_refusals import Answers
from test_hg_s07_r1_site_scan_and_cloud_read import FakeCreds, with_property
from test_hg_s07_r2f_adobe_walks_on_by_the_buyers_answers import ai_said

CLOUD_UNANSWERED = True  # ai_said answers Cloud itself
REPORTS_UNANSWERED = True  # the last gates are this module's subject, so the seed and its fake read stay off


def at_step_26(smod, monkeypatch, count):
    j = smod.journey
    ai_said(j, "ga4", "gtm")
    cloud("yes")
    with_property(smod)
    state = j._read()
    for step in ("11", "12"):
        state["steps"][step] = {"status": "done", "completed_at": "2026-11-06T00:00:00+00:00"}
    state.setdefault("gate_verdicts", {})["12"] = {"verdict": "pass", "source": "tty"}  # the tag gate, passed
    j._write(state)
    asked = []
    monkeypatch.setattr(cfmcp_site_scan, "yesterday_users", lambda *args, **kwargs: asked.append(args) or count)
    return j, asked


@pytest.mark.parametrize("count", [0, 12])
def test_the_read_passes_26_on_any_number_on_advance(smod, monkeypatch, count):
    j, asked = at_step_26(smod, monkeypatch, count)
    assert j.advance("26", proof="the read").get("status") == "done" and asked
    state = j._read()
    assert state["gate_verdicts"]["26"] == {"verdict": "pass", "source": "read"} and state["steps"]["26"]["gate_passed_at"]


def test_with_no_number_26_holds_and_the_hint_says_dam_reads_it(smod, monkeypatch):
    j, _asked = at_step_26(smod, monkeypatch, None)
    result = j.advance("26", proof="the buyer says it's fine")
    assert "has a gate" in result.get("error", "") and "step 26" in result.get("hint", ""), result


def test_the_gate_tool_reads_26(smod, monkeypatch):
    j, _asked = at_step_26(smod, monkeypatch, 3)
    result = asyncio.run(smod.dam_gate_check(Answers(""), gate_name="dashboard_done"))
    assert (result["verdict"], result["source"]) == ("pass", "read"), result


def test_the_call_is_the_allowlisted_runreport_for_yesterday(smod):
    class Door(FakeCreds):
        def request(self, service, method, endpoint, **kwargs):
            self.kwargs = kwargs
            return super().request(service, method, endpoint, **kwargs)
    door = Door({"ok": True, "status": 200, "data": {"rows": [{"metricValues": [{"value": "7"}]}]}})
    assert cfmcp_site_scan.yesterday_users("123456789", door) == 7
    assert door.calls == [("ga4", "POST", "v1beta/properties/123456789:runReport")]
    assert door.kwargs["body"]["dateRanges"] == [{"startDate": "yesterday", "endDate": "yesterday"}]


def test_the_no_cloud_way_never_meets_26(smod, monkeypatch):
    j, _asked = at_step_26(smod, monkeypatch, 3)
    cloud("no")
    assert j._step_excluded("26", j._read()) and not j._google_gate_holds("26", j._read())
