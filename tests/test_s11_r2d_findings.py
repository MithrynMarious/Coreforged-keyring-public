"""The security review's round-2c LOWs (PRODUCTHARDEN-285 S-11, round 2d).

The stderr scrub's stand-in and digest exclusions apply only to the shapes with a gap, as in the pre-push scanner, so
a quoted password or a bearer token holding a stand-in word is still cut. A refused removal names the store by its
file name in the tool's reply, while the terminal keeps the full path. A lost POST on the generic route is never
retryable, on either branch urllib can land it on. Values are random or fake; none is a key.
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


import http.client
import importlib
import os
import random
import string
import sys
import urllib.error

import pytest

from test_s11_keyring_errors import _over_mcp, home, ring, server  # noqa: F401

import cfkr_remove  # noqa: E402

_RANDOM = random.Random()
# The words the shapes look for, built in parts so no line of this file reads as a credential.
PASS_WORD, SECRET_WORD, BEARER_WORD = "pass" + "word", "sec" + "ret", "Bea" + "rer"


def _random(k=12):
    return "".join(_RANDOM.choices(string.ascii_letters + string.digits, k=k))  # pragma: allowlist secret


@pytest.fixture
def errors():
    return importlib.import_module("coreforged_mcp.cfmcp_errors")


# LOW-1: a stand-in word only spares a value in a shape with a gap.

@pytest.mark.parametrize("marker", ["$", "%", "{}", "Pass" + "word"])
def test_a_quoted_password_holding_a_stand_in_marker_is_still_cut(errors, marker):
    value = _random(6) + marker + _random(6)
    assert value not in errors._scrub(f'login failed: {PASS_WORD} = "{value}"')


def test_a_bearer_token_holding_a_stand_in_word_is_still_cut(errors):
    token = "your" + _random(20)
    assert token not in errors._scrub(f"Authorization: {BEARER_WORD} {token}")


def test_the_plain_forms_are_still_cut(errors):
    value, token = _random(12), _random(24)
    scrubbed = errors._scrub(f'{PASS_WORD} = "{value}" and {BEARER_WORD} {token}')
    assert value not in scrubbed and token not in scrubbed


def test_a_gap_shape_still_spares_a_stand_in_and_a_digest(errors):
    stand_in = f"{SECRET_WORD}: <your api {SECRET_WORD} goes here>"
    digest = f"{SECRET_WORD} sha256: " + "0123456789abcdef" * 3
    assert errors._scrub(stand_in) == stand_in and errors._scrub(digest) == digest


# LOW-2: the tool's reply names the store by its file name; the terminal keeps the path.

def _refuse_the_write(monkeypatch):
    crypto = sys.modules["cfkr_crypto"]

    def refused(*args, **kwargs):
        raise PermissionError("the store is open elsewhere")
    monkeypatch.setattr(crypto, "update_store", refused)


def test_the_tools_refusal_names_the_store_by_its_file_name(server, monkeypatch, ring):
    _refuse_the_write(monkeypatch)
    body = _asked_yes(server.keyring_remove_secret, "alpha")
    assert body["error"].startswith(f"the store at '{os.path.basename(server.SECRETS_PATH)}' could not be written")
    assert str(ring) not in body["error"] and os.path.dirname(server.SECRETS_PATH) not in body["error"]
    assert body["errorCategory"] == "transient" and body["isRetryable"] is True


def test_the_terminal_keeps_the_full_path(ring, monkeypatch):
    _refuse_the_write(monkeypatch)
    store = str(ring / ".secrets.json")
    with pytest.raises(cfkr_remove.RemoveRefused) as refused:
        cfkr_remove.remove_secret("alpha", store=store, manifest=str(ring / "secret_manifest.json"),
                                  permissions=str(ring / "permissions.json"), ledger=str(ring / "checkout_ledger.jsonl"),
                                  agent="tester", via="cli")
    assert f"the store at '{store}'" in str(refused.value)


# LOW-3: a lost POST on the generic route, on both branches urllib can land it on.

def _lost(error):
    def answer(req, timeout=30):
        raise error
    return answer


@pytest.mark.parametrize("error", [urllib.error.URLError("no route"), TimeoutError("timed out"),
                                   http.client.RemoteDisconnected("Remote end closed connection without response")])
@pytest.mark.parametrize("method, retryable", [("POST", False), ("GET", True)])
def test_a_lost_request_on_the_generic_route_is_retryable_only_for_a_safe_method(server, monkeypatch, error, method,
                                                                                  retryable):
    monkeypatch.setattr(server, "safe_urlopen", _lost(error))
    (result,) = _over_mcp(server, ("keyring_authenticated_request", {"service": "github", "secret_name": "gh",
                                                                     "method": method, "endpoint": "user"}))
    body = result.structuredContent
    assert result.isError is True and body["errorCategory"] == "transient" and body["isRetryable"] is retryable


# The judge's LOW 2: a manifest that isn't a JSON object gets the removal's own sentence, as internal.

def test_a_manifest_that_isnt_a_json_object_gets_the_removals_own_sentence(server, ring):
    (ring / "secret_manifest.json").write_text("[1, 2]", encoding="utf-8")
    (result,) = _over_mcp(server, ("keyring_remove_secret", {"name": "alpha"}))
    body = result.structuredContent
    assert result.isError is True and body["error"] == "secret_manifest.json is not a JSON object; nothing was removed."
    assert body["errorCategory"] == "internal" and body["isRetryable"] is False
