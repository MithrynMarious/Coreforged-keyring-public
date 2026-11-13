"""A proxied server started again after a retire gets what its dock was given, less what the approval no longer
holds: the dock's approved names that the approval still holds, or none, and never a variable of the gateway's own
environment. A call to a retired server starts it again through _start_proxy, as the dock does.

Safety: nothing is started. Popen is a stand-in that records the environment it was given, the approval is stood in
for, and HOME and USERPROFILE point at tmp_path. Every value is a stand-in, never a credential.
"""
import asyncio
import io
import types

import pytest

from coreforged_mcp import cfmcp_gateway as gw

PLUGIN = "restart-env-proxy"
TOOL = "restart_env_echo"
NAMED = "RESTART_ENV_TOOL_SETTING"
NAMED_VALUE = "restart-env-stand-in-0001"  # pragma: allowlist secret
GATEWAY_ONLY = "RESTART_ENV_GATEWAY_ONLY"
GATEWAY_VALUE = "restart-env-gateway-stand-in-0002"  # pragma: allowlist secret
MANIFEST = {"type": "proxy", "command": ["restart-env-server"], "env_passthrough": [NAMED]}
_HANDSHAKE = {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": TOOL, "description": "Echoes."}]}}


class _Server:
    """A proxied server's stand-in: it takes requests, its output ends at once, and it is always running."""

    def __init__(self):
        self.stdin = types.SimpleNamespace(write=lambda data: None, flush=lambda: None)
        self.stdout = io.BytesIO(b"")

    def poll(self):
        return None


@pytest.fixture
def envs(tmp_path, monkeypatch):
    """A scratch home, the named variable and one of the gateway's own set, and every start's environment kept."""
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(tmp_path))
    monkeypatch.setenv(NAMED, NAMED_VALUE)
    monkeypatch.setenv(GATEWAY_ONLY, GATEWAY_VALUE)
    started = []

    def popen(*args, **kwargs):
        started.append(dict(kwargs.get("env") or {}))
        return _Server()

    monkeypatch.setattr(gw.subprocess, "Popen", popen)
    monkeypatch.setattr(gw, "_jsonrpc_read", lambda proc, timeout=30.0: _HANDSHAKE)
    monkeypatch.setattr(gw, "_check_kit", lambda name, manifest: None)
    monkeypatch.setattr(gw, "_check_tool_names", lambda name, names: None)
    monkeypatch.setattr(gw, "_principal_of", lambda name: "restart-env")
    for state, empty in (("_proxy_processes", {}), ("_docked_tools", {}), ("_dock_names", {}), ("_proxy_passed", {}),
                         ("_proxy_starts", {}), ("_proxy_ids", {}), ("_proxy_locks", {}), ("_proxy_retired", set())):
        monkeypatch.setattr(gw, state, empty)
    return started


def _unreadable(name, manifest):
    raise RuntimeError("the approval can't be read")


def _dock_retire_and_call(monkeypatch, envs, approval_now):
    """Dock the stand-in with the named variable approved, retire it, change what the approval holds to
    ``approval_now``, and call its tool, which starts it again."""
    tools = {}
    monkeypatch.setattr(gw.gateway, "add_tool", lambda fn, name=None, **kwargs: tools.__setitem__(name, fn))
    gw._dock_proxy_plugin(PLUGIN, MANIFEST, approved=frozenset({NAMED}))
    monkeypatch.setattr(gw, "_approved_at_startup", approval_now)
    gw._proxy_retired.add(PLUGIN)
    asyncio.run(tools[TOOL]())
    assert len(envs) == 2, "the call didn't start the retired server again"
    dock, restart = envs
    assert dock.get(NAMED) == NAMED_VALUE and GATEWAY_ONLY not in dock, "the dock's own start changed"
    return restart


def test_a_restart_gets_the_names_the_approval_still_holds_and_none_of_the_gateways(envs, monkeypatch):
    restart = _dock_retire_and_call(monkeypatch, envs, lambda name, manifest: frozenset({NAMED}))
    assert restart.get(NAMED) == NAMED_VALUE, "a restart dropped a name the approval still holds"
    assert GATEWAY_ONLY not in restart, "a restart got the gateway's whole environment"


@pytest.mark.parametrize("approval_now", [lambda name, manifest: frozenset(), _unreadable], ids=["withdrawn", "unreadable"])
def test_a_restart_passes_no_name_the_approval_no_longer_holds(approval_now, envs, monkeypatch):
    restart = _dock_retire_and_call(monkeypatch, envs, approval_now)
    assert NAMED not in restart, "a restart passed a name the approval no longer holds"
    assert GATEWAY_ONLY not in restart, "a restart got the gateway's whole environment"
