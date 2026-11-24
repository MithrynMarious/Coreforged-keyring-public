"""The judge's findings on round 2 (PRODUCTHARDEN-285 S-11, round 2c).

A delivered write that fails is never retryable; a removal's refusal takes its category from its cause; a removal
that stopped part-way is transient, says what was taken off and holds no value; a 2xx whose reply broke off keeps
its status and is never retryable; the boundary can run a docked tool as its principal in one wrapper; and the
stderr scrub cuts every key shape the pre-push scanner knows, plus the generic secret line. Fake values only.
"""
from __future__ import annotations

def _asked_yes(tool, *args, **kwargs):
    """The tool asks the owner now, through the gate engine, so it is async: these tests call it as the AI app does and answer yes in the form."""
    import asyncio
    from unittest import mock

    async def yes(ctx, check):
        return "yes"

    with mock.patch("coreforged_mcp.cfmcp_gate._try_elicit", yes):
        return asyncio.run(tool(*args, **kwargs))


import pytest as _pytest_c2a


@_pytest_c2a.fixture(autouse=True)
def _the_owner_says_yes_in_the_form(monkeypatch):
    """A call that reaches the tool another way (over MCP, through the gateway) is answered yes in the form too."""
    async def yes(ctx, check):
        return "yes"

    monkeypatch.setattr("coreforged_mcp.cfmcp_gate._try_elicit", yes)


import asyncio
import importlib
import io
import json
import re
import sys
import urllib.error
from contextlib import contextmanager
from pathlib import Path

import pytest

from test_s11_keyring_errors import GH, PLUGIN, _over_mcp, _Reply, home, ring, server  # noqa: F401

import cfkr_remove  # noqa: E402

FAKE_HEX = "0123456789abcdef" * 3  # pragma: allowlist secret
FAKE_GENERIC = "Zq9xK2mP" + "7vL4nR8tW1yB"  # pragma: allowlist secret
FAKE_ANT = "sk-" + "ant-" + "Ab3Cd4Ef5G" * 3  # pragma: allowlist secret


@pytest.fixture
def errors():
    return importlib.import_module("coreforged_mcp.cfmcp_errors")


def _http_error(code):
    def answer(req, timeout=30):
        raise urllib.error.HTTPError("https://api.github.com/user", code, "upstream", {}, io.BytesIO(b"upstream said no"))
    return answer


# 1. No retry after a delivered write, on the generic route over MCP and on the Ads and DAM sends.

@pytest.mark.parametrize("method, code, retryable", [("POST", 500, False), ("POST", 502, False), ("POST", 503, False),
                                                     ("POST", 504, False), ("DELETE", 500, False), ("PATCH", 502, False),
                                                     ("GET", 503, True)])
def test_a_delivered_request_that_fails_is_retryable_only_for_a_safe_method(server, monkeypatch, method, code, retryable):
    monkeypatch.setattr(server, "safe_urlopen", _http_error(code))
    (result,) = _over_mcp(server, ("keyring_authenticated_request", {"service": "github", "secret_name": "gh",
                                                                     "method": method, "endpoint": "user"}))
    body = result.structuredContent
    assert result.isError is True and body["errorCategory"] == "transient" and body["status"] == code
    assert body["isRetryable"] is retryable


@pytest.mark.parametrize("send", ["_ads_send", "_dam_send"])
@pytest.mark.parametrize("method, retryable", [("POST", False), ("GET", True)])
def test_the_ads_and_dam_sends_follow_the_same_rule(server, monkeypatch, send, method, retryable):
    monkeypatch.setattr(server, "safe_urlopen", _http_error(503))
    args = ("https://example.test/x", method, None, "bearer-value") + ((None,) if send == "_ads_send" else ())
    status, body = getattr(server, send)(*args)
    assert status == 503 and body["errorCategory"] == "transient" and body["isRetryable"] is retryable


@pytest.mark.parametrize("send", ["_ads_send", "_dam_send"])
@pytest.mark.parametrize("method, retryable", [("POST", False), ("GET", True)])
def test_a_raised_send_is_retryable_only_for_a_safe_method(server, monkeypatch, send, method, retryable):
    def lost(req, timeout=30):
        raise urllib.error.URLError("no route")
    monkeypatch.setattr(server, "safe_urlopen", lost)
    args = ("https://example.test/x", method, None, "bearer-value") + ((None,) if send == "_ads_send" else ())
    _, body = getattr(server, send)(*args)
    assert body["errorCategory"] == "transient" and body["isRetryable"] is retryable


def test_post_is_never_safe_to_resend(server):
    assert [m for m in ("GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE") if server._safe_to_resend(m)] == [
        "GET", "HEAD", "OPTIONS"]


# 5. A 2xx whose reply broke off keeps its status and is never retryable, on the generic route too.

class _BrokenReply(_Reply):
    def read(self, *args):
        raise ConnectionResetError("the reply broke off")


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_2xx_whose_reply_broke_off_keeps_its_status_and_is_never_retryable(server, monkeypatch, method):
    monkeypatch.setattr(server, "safe_urlopen", lambda req, timeout=30: _BrokenReply(200, b""))
    body = server.keyring_authenticated_request(service="github", secret_name="gh", method=method, endpoint="user")
    assert body["status"] == 200 and body["isRetryable"] is False and "errorCategory" in body


# 2 and 3. A removal's refusal by its cause; a removal that stopped part-way.

def _paths(ring):
    return {"store": str(ring / ".secrets.json"), "manifest": str(ring / "secret_manifest.json"),
            "permissions": str(ring / "permissions.json"), "ledger": str(ring / "checkout_ledger.jsonl")}


def _refusal_of(ring, name="alpha", **overrides):
    with pytest.raises(cfkr_remove.RemoveRefused) as refused:
        cfkr_remove.remove_secret(name, **{**_paths(ring), **overrides}, agent="tester", via="tool")
    return refused.value


def test_a_name_on_no_part_of_the_ring_is_validation(ring):
    assert _refusal_of(ring, "nowhere").category == "validation"


def test_a_ledger_that_wont_open_is_transient(ring):
    assert _refusal_of(ring, ledger=str(ring)).category == "transient"


def test_a_control_file_that_isnt_json_is_internal(ring):
    (ring / "secret_manifest.json").write_text("[]", encoding="utf-8")
    assert _refusal_of(ring).category == "internal"


def test_a_store_another_writer_holds_is_transient(ring, monkeypatch):
    crypto = sys.modules["cfkr_crypto"]

    def held(*args, **kwargs):
        raise crypto.StoreWriteRefused("another KeyRing process is writing the store, so nothing was written; "
                                       "run this again in a moment")
    monkeypatch.setattr(crypto, "update_store", held)
    assert _refusal_of(ring).category == "transient"


@pytest.mark.parametrize("category", ["validation", "transient", "internal", "business"])
def test_the_tool_sends_a_refusal_under_its_causes_category(server, monkeypatch, category):
    def refused(*args, **kwargs):
        raise cfkr_remove.RemoveRefused("nothing was removed.", category)
    monkeypatch.setattr(cfkr_remove, "remove_secret", refused)
    body = _asked_yes(server.keyring_remove_secret, "alpha")
    assert body["error"] == "nothing was removed." and body["errorCategory"] == category


def test_a_removal_that_stopped_part_way_is_transient_retryable_and_says_what_was_taken_off(server, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("the manifest could not be written")
    monkeypatch.setattr(cfkr_remove, "_remove_entry", broken)
    body = _asked_yes(server.keyring_remove_secret, "alpha")
    assert body["errorCategory"] == "transient" and body["isRetryable"] is True
    assert body["error"].endswith("run the same command again to finish.")
    assert body["partial"]["value_removed"] is True and body["partial"]["left"]
    assert "S11-R2-VALUE" not in json.dumps(body)


# 4. One wrapper, around the tool's own function, for a docked tool run as its principal.

def test_the_boundary_can_run_a_tool_inside_a_context_in_one_wrapper(errors):
    seen = []

    @contextmanager
    def as_someone():
        seen.append("in")
        yield
        seen.append("out")

    def plain() -> dict:
        seen.append("body")
        return {"ok": True}

    async def later() -> dict:
        seen.append("async body")
        return errors.tool_error("validation", "m")

    flagged = errors.flag_failures(plain, "plain", around=as_someone)
    assert flagged.__wrapped__ is plain and errors.unflagged(flagged) is plain and errors.unflagged(plain) is None
    assert flagged() == {"ok": True} and seen == ["in", "body", "out"]
    seen.clear()
    result = asyncio.run(errors.flag_failures(later, "later", around=as_someone)())
    assert result.isError is True and seen == ["in", "async body", "out"]


# The scrub's shapes, against the pre-push scanner's list, and the six mutants the judge left alive.

@pytest.mark.parametrize("text", [f"secret = '{FAKE_HEX}'", f"client secret: {FAKE_HEX}", f"secret={FAKE_GENERIC}",
                                  f"api {FAKE_ANT} here"])
def test_the_scrub_cuts_the_scanners_shapes_and_the_generic_secret_line(errors, text):
    for value in (FAKE_HEX, FAKE_GENERIC, FAKE_ANT):
        assert value not in errors._scrub(text)


@pytest.mark.parametrize("text", [f"secret sha256: {FAKE_HEX}", "secret=<your-secret-here>", "secret = <example>"])
def test_the_scrub_keeps_a_digest_and_a_placeholder_as_the_scanner_does(errors, text):
    assert errors._scrub(text) == text


def test_the_scrub_carries_every_key_shape_in_the_pre_push_scanner():
    found = [p / "claudecode" / "tools" / "git_hooks" / "pre_push_scan.py" for p in Path(__file__).resolve().parents]
    scanner = next((p for p in found if p.is_file()), Path("missing"))
    if not scanner.is_file():
        pytest.skip("the pre-push scanner sits beside claudecode, which this checkout doesn't have")
    ours = (Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "cfmcp_errors.py").read_text(encoding="utf-8")
    shapes = re.findall(r'^\s+\("[^"]+",\s*\n?\s*r"(.+)"\),?$', scanner.read_text(encoding="utf-8"), re.M)
    # The scrub drops the word boundaries around its fixed prefixes, and guards sk- and re_ by a lower-case letter
    # instead, so a key glued to a word is cut: compare without either.
    def bare(text):
        return re.sub(r"\\b|\(\?<!\[a-z\]\)", "", text)
    carried = bare(ours)
    assert shapes and [s for s in shapes if all(bare(form) not in carried
                                                for form in (s, s.replace("\\", "\\\\")))] == []


@pytest.mark.parametrize("key", ["secret_value", "token_value"])
def test_value_is_no_label(errors, key):
    with pytest.raises(ValueError):
        errors.tool_error("validation", "m", **{key: "x"})


def test_both_401_retries_record_what_was_tried():
    source = (PLUGIN / "cfkr_server.py").read_text(encoding="utf-8")
    assert source.count('result["tried"] = [_TRIED_FRESH_TOKEN]') == 2
