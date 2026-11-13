"""The KeyRing's failures in the one shape (PRODUCTHARDEN-285 S-11, round 2).

Each of the KeyRing's seven tools is registered through cfmcp_errors.flag_failures, while the module's own
function stays the plain one, so code that calls it directly still gets a dict. Over a real in-memory MCP
connection, each tool's failure arrives with isError set and its category in the structured content. A source
guard keeps every error body in the KeyRing's modules on the one helper. A refusal, a name that isn't there and
a valid empty answer arrive told apart.
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

# Loaded here, at collection, as the KeyRing's other tests do.
import cryptography.fernet  # noqa: F401
import mcp.server.fastmcp  # noqa: F401
from mcp.shared.memory import create_connected_server_and_client_session

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
PLUGIN = SRC / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_crypto as crypto  # noqa: E402

ALPHA, BETA, GH = "S11-R2-VALUE-ALPHA-0001", "S11-R2-VALUE-BETA-0002", "S11-R2-VALUE-GH-0003"
STORE = {"alpha": ALPHA, "beta": BETA, "gh": GH}
MANIFEST = {"secrets": {"alpha": {"service": "svc-a", "description": "the first", "hosts": ["api.example.test"]},
                        "beta": {"service": "svc-b", "description": "the second"},
                        "gh": {"service": "github", "description": "a known service's key"}}}
PERMISSIONS = {"tester": ["alpha", "ghost", "gh"], "_default": []}
TOOLS = {"keyring_list_available", "keyring_authenticated_request", "keyring_run_cli", "keyring_checkout_history",
         "keyring_usage", "keyring_add_note", "keyring_remove_secret"}
CATEGORIES = {"transient", "validation", "business", "permission", "internal"}


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("KEYRING_SECRET_STORE", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(crypto, "_restrict_file_permissions", lambda path: None)
    monkeypatch.setattr(crypto, "_LOCK_POLL", 0.01)
    return h


@pytest.fixture
def ring(home) -> Path:
    r = home / ".coreforged" / "keyring"
    r.mkdir(parents=True)
    crypto.update_store(str(r / ".secrets.json"), STORE)
    (r / "secret_manifest.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    (r / "permissions.json").write_text(json.dumps(PERMISSIONS), encoding="utf-8")
    return r


@pytest.fixture
def server(ring, monkeypatch, request):
    monkeypatch.setenv("COREFORGED_CALLER", "tester")
    spec = importlib.util.spec_from_file_location(f"_s11_r2_server_{request.node.name}", PLUGIN / "cfkr_server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _over_mcp(srv, *calls):
    async def scenario():
        async with create_connected_server_and_client_session(srv.mcp._mcp_server) as client:
            return [await client.call_tool(name, arguments) for name, arguments in calls]
    return asyncio.run(scenario())


def _failed(result, category):
    """The structured body of a failure that arrived flagged, with the category asked for."""
    assert result.isError is True, result.content
    body = result.structuredContent
    assert body is not None and json.loads(result.content[0].text) == body
    assert body["errorCategory"] == category and isinstance(body["isRetryable"], bool)
    assert isinstance(body["error"], str) and body["error"].strip()
    return body


def _no_values(result):
    for part in result.content:
        assert ALPHA not in part.text and BETA not in part.text


def test_every_keyring_tool_is_registered_through_the_boundary_and_its_own_function_stays_plain(server):
    tools = server.mcp._tool_manager._tools
    assert set(tools) == TOOLS
    for name in TOOLS:
        assert tools[name].fn.__wrapped__ is getattr(server, name), name


def test_a_refusal_a_missing_name_and_a_bad_argument_arrive_flagged_with_their_categories(server):
    refused, missing, bad_endpoint = _over_mcp(
        server,
        ("keyring_authenticated_request", {"service": "svc-b", "secret_name": "beta", "method": "GET", "endpoint": "/x"}),
        ("keyring_authenticated_request", {"service": "svc-a", "secret_name": "ghost", "method": "GET", "endpoint": "/x"}),
        ("keyring_authenticated_request", {"service": "svc-a", "secret_name": "alpha", "method": "GET",
                                           "endpoint": "/x y"}))
    assert "does not have permission" in _failed(refused, "permission")["error"]
    assert _failed(missing, "validation")["error"] == "Secret 'ghost' not found in store."
    assert _failed(bad_endpoint, "validation")["error"] == "endpoint contains whitespace or control characters."
    for result in (refused, missing, bad_endpoint):
        _no_values(result)


def test_a_valid_empty_answer_arrives_as_a_success(server):
    (history,) = _over_mcp(server, ("keyring_checkout_history", {}))
    assert history.isError is False
    assert "errorCategory" not in json.loads(history.content[0].text)


def test_run_cli_add_note_and_remove_refuse_a_bad_call_as_validation(server):
    command, note, name = _over_mcp(
        server,
        ("keyring_run_cli", {"service": "svc-a", "command": [], "working_dir": ".", "timeout": 10}),
        ("keyring_add_note", {"service": "svc-a", "subsection": "Nope", "text": "t"}),
        ("keyring_remove_secret", {"name": "*"}))
    assert _failed(command, "validation")["error"] == "command must be a non-empty list of strings."
    assert _failed(note, "validation")["error"].startswith("subsection must be one of: ")
    assert _failed(name, "validation")["error"].startswith("name the secret exactly")


@pytest.mark.parametrize("tool, arguments", [("keyring_list_available", {}), ("keyring_usage", {"service": "svc-a"})])
def test_an_exception_inside_a_tool_arrives_as_the_internal_shape_without_its_text(server, monkeypatch, tool, arguments):
    def boom(*args, **kwargs):
        raise OSError(f"could not read {ALPHA}")

    monkeypatch.setattr(server, "_load_json", boom)
    (result,) = _over_mcp(server, (tool, arguments))
    body = _failed(result, "internal")
    assert body["isRetryable"] is False and tool in body["error"] and "OSError" in body["error"]
    _no_values(result)


def test_a_broken_checkout_ledger_arrives_as_the_internal_shape(server, ring):
    # A line that is JSON but not an object stops the agent filter, which reads it as one.
    (ring / "checkout_ledger.jsonl").write_text("[1, 2]\n", encoding="utf-8")
    (result,) = _over_mcp(server, ("keyring_checkout_history", {"agent_id": "tester"}))
    assert _failed(result, "internal")["isRetryable"] is False


def test_the_module_function_still_answers_a_plain_dict_with_the_fields(server):
    body = server.keyring_add_note("svc-a", "Nope", "t")
    assert type(body) is dict and body["errorCategory"] == "validation" and body["isRetryable"] is False


def _error_literals(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def in_fallback(node):
        while node in parents:
            node = parents[node]
            if isinstance(node, ast.FunctionDef) and node.name == "tool_error":
                return True
        return False

    return [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Dict) and not in_fallback(n)
            and any(isinstance(k, ast.Constant) and k.value == "error" for k in n.keys)]


def test_no_error_body_in_the_keyrings_modules_is_built_outside_the_helper():
    found = {str(p.relative_to(PLUGIN)): lines for p in sorted(PLUGIN.rglob("*.py")) if (lines := _error_literals(p))}
    assert found == {}


def test_every_refusal_reason_in_the_keyring_has_a_category(server):
    source = (PLUGIN / "cfkr_server.py").read_text(encoding="utf-8")
    reasons = set(re.findall(r"\b(?:deny|refuse)\(\"([a-z_]+)\"", source)) | {"caller_not_allowed", "no_principal"}
    assert reasons and reasons <= set(server._REASON_CATEGORY)
    assert set(server._REASON_CATEGORY.values()) <= CATEGORIES


class _Reply:
    """What safe_urlopen hands back for a delivered request: a status and a body."""

    def __init__(self, status, body: bytes):
        self.status, self._body = status, body

    def read(self, *args):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.mark.parametrize("status, body", [(204, b""), (200, b"<html>not json</html>")])
def test_a_delivered_request_never_reads_as_failed(server, monkeypatch, status, body):
    monkeypatch.setattr(server, "safe_urlopen", lambda req, timeout=30: _Reply(status, body))
    answer = server.keyring_authenticated_request(service="github", secret_name="gh", endpoint="user")
    assert "error" not in answer and "errorCategory" not in answer, answer
    assert answer == {"status": status, "data": None}
    (result,) = _over_mcp(server, ("keyring_authenticated_request", {"service": "github", "secret_name": "gh",
                                                                     "endpoint": "user"}))
    assert result.isError is False and json.loads(result.content[0].text)["status"] == status


@pytest.mark.parametrize("send", ["_ads_send", "_dam_send"])
@pytest.mark.parametrize("status, body", [(204, b""), (200, b"<html>not json</html>")])
def test_the_ads_and_dam_sends_read_a_delivered_request_as_delivered(server, monkeypatch, send, status, body):
    monkeypatch.setattr(server, "safe_urlopen", lambda req, timeout=30: _Reply(status, body))
    args = ("https://example.test/x", "POST", b"{}", "bearer-value") + ((None,) if send == "_ads_send" else ())
    assert getattr(server, send)(*args) == (status, {"status": status, "data": None})
