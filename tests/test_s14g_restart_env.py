"""A restarted proxied server gets the names its dock passed that the buyer's approval still holds, or none (S-14g
item 6, for the merge with harden-tool-errors, whose R3c restarts a proxied server through _start_proxy).

One function reads the approval and builds the server's environment, failing closed: _proxy_start_env(name, manifest).
The dock calls it with the names it may pass; a restart calls it with none given.

Safety: nothing is started. The proxied server is a stand-in; HOME and USERPROFILE point at tmp_path, and the record's
path is checked to be there before anything runs. Every value is a stand-in, never a credential.
"""
import os
import subprocess
import types
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_gateway as gw

PLUGIN = "s14g-restart"
SERVER = ["s14g-restart-server"]
NAMED = "S14G_RESTART_SETTING"
VALUE = "s14g-restart-stand-in"
ADDED = "S14G_RESTART_REGION"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setenv(NAMED, VALUE)
    monkeypatch.setenv(ADDED, "s14g-restart-region")
    from coreforged_mcp import cfmcp_passthrough
    assert Path(cfmcp_passthrough.record_path()).resolve().is_relative_to(h.resolve()), "the record isn't in tmp_path"
    monkeypatch.setattr(gw, "_dock_names", {})
    # S-14h: approvals are signed with the KeyRing's control-signing key and written only by the buyer at a
    # terminal, so the scratch home gets a test key and an empty signature registry, and the terminal check is
    # stood in for.
    from coreforged_mcp import cfmcp_docked, cfmcp_terminal
    signing, key = cfmcp_docked._signing(), os.urandom(32)
    monkeypatch.setattr(signing, "signing_key", lambda create=False: key)
    signing._write_registry({}, ())
    monkeypatch.setattr(cfmcp_terminal, "_at_a_terminal", lambda: True)
    monkeypatch.setattr(cfmcp_docked, "_a_products_own_call", lambda: False)
    return h


def _manifest(*names):
    return {"type": "proxy", "command": list(SERVER), "env_passthrough": list(names)}


def _approve(*names):
    from coreforged_mcp import cfmcp_passthrough
    cfmcp_passthrough.approve(PLUGIN, names)


class _Server:
    def __init__(self):
        self.stdin = types.SimpleNamespace(write=lambda data: None, flush=lambda: None)

    def poll(self):
        return None


def _dock(monkeypatch, manifest):
    """Dock a stand-in proxied server as load_gateway docks it, with the names the buyer approved."""
    queue = [{"jsonrpc": "2.0", "id": 1, "result": {}}, {"jsonrpc": "2.0", "id": 2, "result": {"tools": []}}]
    real_popen = subprocess.Popen
    for name, stand_in in {"_check_kit": lambda name, manifest: None, "_check_tool_names": lambda name, names: None,
                           "_principal_of": lambda name: "s14g", "_as_principal": lambda fn, who, tname: fn,
                           "_proxy_processes": {}, "_docked_tools": {},
                           "_jsonrpc_read": lambda proc, timeout=30.0: queue.pop(0) if queue else None}.items():
        monkeypatch.setattr(gw, name, stand_in)
    monkeypatch.setattr(gw.subprocess, "Popen",
                        lambda cmd, *a, **k: _Server() if cmd == SERVER else real_popen(cmd, *a, **k))
    gw._dock_proxy_plugin(PLUGIN, manifest, gw._approved_at_startup(PLUGIN, manifest))


def test_a_restart_gets_the_names_the_dock_passed(home, monkeypatch):
    _approve(NAMED)
    _dock(monkeypatch, _manifest(NAMED))
    env, passed = gw._proxy_start_env(PLUGIN, _manifest(NAMED))
    assert env.get(NAMED) == VALUE and passed == [VALUE]


def test_a_restart_after_the_approval_is_taken_back_gets_none(home, monkeypatch):
    from coreforged_mcp import cfmcp_passthrough
    _approve(NAMED)
    _dock(monkeypatch, _manifest(NAMED))
    cfmcp_passthrough.revoke(PLUGIN)
    env, passed = gw._proxy_start_env(PLUGIN, _manifest(NAMED))
    assert NAMED not in env and passed == []


def test_a_yes_given_after_the_dock_gives_a_restart_nothing_new(home, monkeypatch):
    _approve(NAMED)
    _dock(monkeypatch, _manifest(NAMED, ADDED))
    _approve(NAMED, ADDED)
    env, passed = gw._proxy_start_env(PLUGIN, _manifest(NAMED, ADDED))
    assert env.get(NAMED) == VALUE and ADDED not in env and passed == [VALUE]


def test_a_restart_fails_closed_when_the_approval_cant_be_read(home, monkeypatch):
    from coreforged_mcp import cfmcp_passthrough
    _approve(NAMED)
    _dock(monkeypatch, _manifest(NAMED))

    def unreadable(plugin):
        raise RuntimeError("the record can't be read")

    monkeypatch.setattr(cfmcp_passthrough, "approval", unreadable)
    env, passed = gw._proxy_start_env(PLUGIN, _manifest(NAMED))
    assert NAMED not in env and passed == []


def test_a_plugin_never_docked_gets_no_names_on_a_restart(home):
    _approve(NAMED)
    env, passed = gw._proxy_start_env(PLUGIN, _manifest(NAMED))
    assert NAMED not in env and passed == []


def test_the_dock_builds_its_environment_through_the_same_function(home, monkeypatch):
    calls, real = [], gw._proxy_start_env
    monkeypatch.setattr(gw, "_proxy_start_env", lambda *a, **k: calls.append(a) or real(*a, **k))
    _approve(NAMED)
    _dock(monkeypatch, _manifest(NAMED))
    assert calls == [(PLUGIN, _manifest(NAMED), frozenset({NAMED}))]
