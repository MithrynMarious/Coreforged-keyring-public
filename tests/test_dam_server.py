"""Tests for the DAM MCP server: tool registration, dispatch, and error shape
(EPIC-BIAB-261 S-02).

Target: src/coreforged_mcp/plugins/digital-analytics/server.py

No live Google calls: urllib.request.urlopen is monkeypatched to an
AssertionError-raising stub by default in the `smod` fixture; tests that need
a response override it explicitly with a fake. `_keyring_get_secret` is
always stubbed too, so no test ever touches the real
~/.coreforged/keyring/.secrets.json (DC-1 / CLAUDE.md: never read that file).
"""
import io
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from dam_fixtures import load_server


def _no_network(*a, **kw):
    raise AssertionError("urlopen should not be called in this test -- mock it explicitly")


class _FakeResp:
    def __init__(self, body: bytes):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body


def _http_error(code, body: bytes, url="https://example.test"):
    return urllib.error.HTTPError(url=url, code=code, msg="err", hdrs=None, fp=io.BytesIO(body))


@pytest.fixture
def smod(tmp_path, monkeypatch):
    mod = load_server()
    monkeypatch.setattr(mod, "_USER_DAM_DIR", str(tmp_path))
    monkeypatch.setattr(mod, "LEDGER_PATH", str(tmp_path / "query_ledger.jsonl"))
    monkeypatch.setattr(mod, "_keyring_get_secret", lambda name: None)
    monkeypatch.setattr(mod.journey, "_DAM_DIR", str(tmp_path))
    monkeypatch.setattr(mod.journey, "JOURNEY_PATH", str(tmp_path / "journey.json"))
    monkeypatch.setattr(mod.creds, "_TOKEN_CACHE_PATH", str(tmp_path / "token_cache.json"))
    monkeypatch.setattr(urllib.request, "urlopen", _no_network)
    return mod


def _ledger(mod):
    p = Path(mod.LEDGER_PATH)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line]


class TestToolRegistration:
    # correction (post S-20 merge): foundryline's superset landed -- 16 tools,
    # up from the 12 this set used to pin. 4 new: dashboard pipeline tools.
    EXPECTED_NAMES = {
        "dam_status", "dam_ga4_report", "dam_ga4_realtime", "dam_gsc_performance",
        "dam_gsc_index_status", "dam_pagespeed_audit", "dam_dysfunction_scan",
        "dam_site_overview", "dam_query_history", "dam_journey_status",
        "dam_journey_discover", "dam_journey_advance",
        "dam_ingest", "dam_build_views", "dam_verify_setup", "dam_build_dashboard",
    }

    def test_tool_names_match_current_set(self, smod):
        names = {t.name for t in smod.mcp._tool_manager.list_tools()}
        assert names == self.EXPECTED_NAMES
        # finding: INTENT.md (plugin dir) still says "Nine tools cover..." --
        # actual count is now 16 (was 12 pre-S-20). Stale doc, not a code bug;
        # noted for whoever owns docs. H1 in EPIC-BIAB-261's AFM already
        # tracks "four DAM copies, tool counts 9/12/12/16" -- this confirms
        # the installed/worktree copy is now on the 16-tool side of that split.

    def test_pagespeed_audit_requires_only_url(self, smod):
        tools = {t.name: t for t in smod.mcp._tool_manager.list_tools()}
        schema = tools["dam_pagespeed_audit"].parameters
        assert schema["required"] == ["url"]

    def test_journey_advance_schema_has_step_id_and_proof(self, smod):
        # correction: ties to TestHumanGatedProof in test_dam_journey.py --
        # the merged tool schema now exposes `proof` alongside `step_id`.
        # `proof` carries a default ("") so it is NOT in `required`; an agent
        # can still call this tool with only step_id and simply get refused
        # on a human-gated step (see test_dam_journey.py for the refusal shape).
        tools = {t.name: t for t in smod.mcp._tool_manager.list_tools()}
        schema = tools["dam_journey_advance"].parameters
        assert set(schema["properties"]) == {"step_id", "proof"}
        assert schema["required"] == ["step_id"]
        assert schema["properties"]["proof"]["default"] == ""


class TestDamStatus:
    def test_no_config_file(self, smod):
        result = smod.dam_status()
        assert result["services"]["ga4"]["configured"] is False
        assert result["services"]["ga4"]["credentials"]["status"] == "missing"
        assert result["services"]["pagespeed"]["configured"] is True

    def test_with_config_file(self, smod, tmp_path):
        (tmp_path / "config.json").write_text(
            json.dumps({"ga4_property_id": "999", "gsc_site_url": "sc-domain:example.com"}),
            encoding="utf-8",
        )
        result = smod.dam_status()
        assert result["services"]["ga4"]["configured"] is True
        assert result["services"]["ga4"]["property_id"] == "999"
        assert result["services"]["search_console"]["site_url"] == "sc-domain:example.com"


class TestValidateUrl:
    def test_valid(self, smod):
        assert smod._validate_url("https://example.com") is None

    @pytest.mark.parametrize("bad", [None, "", "ftp://x", "example.com"])
    def test_invalid(self, smod, bad):
        assert smod._validate_url(bad) is not None


class TestResolveDateRange:
    def test_custom_range_passthrough(self, smod):
        assert smod._resolve_date_range("2024-01-01:2024-01-31") == ("2024-01-01", "2024-01-31")

    def test_last_7_days_is_six_day_span_ending_yesterday(self, smod):
        from datetime import datetime, timezone, timedelta
        start, end = smod._resolve_date_range("last_7_days")
        yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
        assert end == yesterday
        assert (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days == 6

    def test_unknown_preset_defaults_to_last_28_days_shape(self, smod):
        start, end = smod._resolve_date_range("not_a_real_preset")
        from datetime import datetime
        assert (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days == 27


GA4_RAW = {
    "dimensionHeaders": [{"name": "date"}],
    "metricHeaders": [{"name": "sessions"}],
    "rows": [{"dimensionValues": [{"value": "20240101"}], "metricValues": [{"value": "42"}]}],
    "totals": [{"metricValues": [{"value": "42"}]}],
}


class TestDamGa4Report:
    def test_no_property_id_configured(self, smod):
        result = smod.dam_ga4_report()
        assert result["status"] == "error"
        assert "property ID" in result["error"]

    def test_auth_error_logs_and_returns_error(self, smod, monkeypatch):
        def _boom(get_secret):
            raise smod.creds.CredentialValidationError("boom")
        monkeypatch.setattr(smod.creds, "get_ga4_headers", _boom)
        result = smod.dam_ga4_report(property_id="123", agent_id="tester")
        assert result == {"status": "error", "service": "ga4", "error": "boom"}
        entries = _ledger(smod)
        assert entries[-1]["status"] == "auth_error"
        assert entries[-1]["agent"] == "tester"

    def test_success_path_parses_rows(self, smod, monkeypatch):
        monkeypatch.setattr(smod.creds, "get_ga4_headers", lambda get_secret: {})
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=30: _FakeResp(json.dumps(GA4_RAW).encode()))
        result = smod.dam_ga4_report(property_id="123", dimensions=["date"])
        assert result["status"] == "ok"
        assert result["row_count"] == 1
        assert result["rows"] == [{"date": "20240101", "sessions": "42"}]
        assert result["totals"] == {"sessions": "42"}
        assert _ledger(smod)[-1]["status"] == "ok"

    def test_http_error_path(self, smod, monkeypatch):
        monkeypatch.setattr(smod.creds, "get_ga4_headers", lambda get_secret: {})
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=30: (_ for _ in ()).throw(_http_error(403, b"nope")))
        result = smod.dam_ga4_report(property_id="123")
        assert result["status"] == "error"
        assert "403" in result["error"]
        assert _ledger(smod)[-1]["status"] == "error"


class TestDamPagespeedAudit:
    def test_invalid_url_short_circuits_before_key_lookup(self, smod, monkeypatch):
        def _boom(get_secret):
            raise AssertionError("pagespeed key should not be looked up for an invalid URL")
        monkeypatch.setattr(smod.creds, "get_pagespeed_key", _boom)
        result = smod.dam_pagespeed_audit(url="not-a-url")
        assert result["status"] == "error"

    def test_success_path_computes_score(self, smod, monkeypatch):
        monkeypatch.setattr(smod.creds, "get_pagespeed_key", lambda get_secret: None)
        raw = {"id": "https://example.com/", "lighthouseResult": {
            "configSettings": {"emulatedFormFactor": "mobile"},
            "categories": {"performance": {"score": 0.85}},
            "audits": {}, "lighthouseVersion": "11.0",
        }}
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=60: _FakeResp(json.dumps(raw).encode()))
        result = smod.dam_pagespeed_audit(url="https://example.com")
        assert result["performance_score"] == 85

    def test_http_error_strips_api_key_from_detail(self, smod, monkeypatch):
        monkeypatch.setattr(smod.creds, "get_pagespeed_key", lambda get_secret: "AIzaSECRETVALUE")
        body = b'{"error": {"message": "Quota exceeded ?key=AIzaSECRETVALUE&foo=bar"}}'
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=60: (_ for _ in ()).throw(_http_error(429, body)))
        result = smod.dam_pagespeed_audit(url="https://example.com")
        assert "AIzaSECRETVALUE" not in result["detail"]


class TestDamDysfunctionScan:
    def test_invalid_url(self, smod):
        result = smod.dam_dysfunction_scan(url="bad")
        assert result["status"] == "error"

    def test_detects_duplicate_tag(self, smod, monkeypatch):
        raw = {"lighthouseResult": {"audits": {
            "script-treemap-data": {"details": {"nodes": [
                {"name": "https://www.googletagmanager.com/gtag/js?id=X"},
                {"name": "https://www.googletagmanager.com/gtag/js?id=Y"},
            ]}},
            "third-party-summary": {"details": {"items": []}},
            "unminified-javascript": {"score": 1},
            "is-on-https": {"score": 1},
            "deprecations": {"details": {}},
        }}}
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=60: _FakeResp(json.dumps(raw).encode()))
        result = smod.dam_dysfunction_scan(url="https://example.com")
        kinds = {f["type"] for f in result["findings"]}
        assert "duplicate_tag" in kinds


class TestDamGscPerformance:
    def test_no_site_url_configured(self, smod):
        result = smod.dam_gsc_performance()
        assert result["status"] == "error"
        assert "search_console" == result["service"]

    def test_success_path(self, smod, monkeypatch, tmp_path):
        (tmp_path / "config.json").write_text(json.dumps({"gsc_site_url": "sc-domain:example.com"}), encoding="utf-8")
        monkeypatch.setattr(smod.creds, "get_gsc_headers", lambda get_secret: {})
        raw = {"rows": [{"keys": ["buy shoes"], "clicks": 10, "impressions": 100, "ctr": 0.1, "position": 3.2}]}
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=30: _FakeResp(json.dumps(raw).encode()))
        result = smod.dam_gsc_performance()
        assert result["rows"] == [{"clicks": 10, "impressions": 100, "ctr": 10.0, "position": 3.2, "query": "buy shoes"}]


class TestDamGscIndexStatus:
    def test_no_site_url(self, smod):
        result = smod.dam_gsc_index_status()
        assert result["status"] == "error"


class TestDamSiteOverview:
    def test_composes_sections_from_sub_tools(self, smod, monkeypatch):
        monkeypatch.setattr(smod, "dam_ga4_report", lambda date_range, agent_id=None: {"status": "ok", "totals": {"sessions": "1"}, "row_count": 1})
        monkeypatch.setattr(smod, "dam_gsc_performance", lambda date_range, dimensions, row_limit, agent_id=None: {"status": "ok", "rows": [{"query": "x"}], "row_count": 1})
        result = smod.dam_site_overview()
        assert result["sections"]["ga4"]["status"] == "ok"
        assert result["sections"]["search_console"]["top_queries"] == [{"query": "x"}]
        assert result["sections"]["pagespeed"]["status"] == "skipped"

    def test_propagates_sub_tool_error(self, smod, monkeypatch):
        monkeypatch.setattr(smod, "dam_ga4_report", lambda date_range, agent_id=None: {"status": "error", "error": "no creds"})
        monkeypatch.setattr(smod, "dam_gsc_performance", lambda date_range, dimensions, row_limit, agent_id=None: {"status": "error", "error": "no site"})
        result = smod.dam_site_overview()
        assert result["sections"]["ga4"] == {"status": "error", "error": "no creds"}


class TestDamQueryHistory:
    def test_filters_and_skips_malformed_lines(self, smod, tmp_path):
        lines = [
            json.dumps({"ts": "t1", "agent": "a1", "service": "ga4", "query_type": "report", "status": "ok"}),
            "not-json",
            json.dumps({"ts": "t2", "agent": "a2", "service": "gsc", "query_type": "performance", "status": "ok"}),
        ]
        Path(smod.LEDGER_PATH).write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = smod.dam_query_history(service="ga4")
        assert result["count"] == 1
        assert result["entries"][0]["agent"] == "a1"

    def test_limit_sets_truncated_flag(self, smod, tmp_path):
        lines = [json.dumps({"ts": str(i), "agent": "a", "service": "dam", "query_type": "x", "status": "ok"}) for i in range(5)]
        Path(smod.LEDGER_PATH).write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = smod.dam_query_history(limit=2)
        assert result["count"] == 5
        assert result["truncated"] is True
        assert len(result["entries"]) == 2


class TestJourneyToolsWiredThroughServer:
    def test_discover_then_advance_real_wiring(self, smod):
        smod.dam_journey_discover("ga4", "gtm", "none", "no")
        result = smod.dam_journey_advance("4")  # gcp_api path (active by default), no deps
        assert result["status"] == "done"
        assert smod.dam_journey_status()["steps_done"] >= 3

    def test_advance_human_gated_step_through_tool_dispatch_is_refused(self, smod):
        # correction: same seam as the old "has_no_gate" finding, re-pinned
        # the other way now that S-20 merged the real gate in. step_id alone
        # (proof left at its "" default) must be refused for a gated step.
        smod.dam_journey_discover("ga4", "gtm", "none", "no")
        state = smod.journey._read()
        state["steps"]["20"] = {"status": "done", "completed_at": "t"}
        smod.journey._write(state)
        result = smod.dam_journey_advance("25")  # HUMAN_GATED_STEPS
        assert "error" in result
        assert "human-gated" in result["error"]

    def test_advance_human_gated_step_through_tool_dispatch_accepts_proof(self, smod):
        smod.dam_journey_discover("ga4", "gtm", "none", "no")
        state = smod.journey._read()
        state["steps"]["20"] = {"status": "done", "completed_at": "t"}
        smod.journey._write(state)
        result = smod.dam_journey_advance("25", proof="https://dashboards.example/report")
        assert result["status"] == "done"
