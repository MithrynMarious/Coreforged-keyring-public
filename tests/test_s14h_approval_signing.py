"""Only the buyer's yes writes a pass-through approval (S-14h): the record is signed as S-10's standing yes is, and
startup checks it, so a record written by hand, edited, copied from another plugin or restored after a revoke passes
nothing. Approve and revoke are locked against each other; a name whose value looks like a key now, though the yes
didn't warn of it, is held back; a proxy setting's password never reaches a proxied server.

Safety: nothing is started. The proxied server is a stand-in. HOME, USERPROFILE, APPDATA and LOCALAPPDATA point at
tmp_path, the record's and the signatures' paths are checked to be there, and any replace under the real home outside
tmp_path is refused. The signing key is a test key made in the test and never shown; every value is a stand-in.
"""
import argparse
import builtins
import json
import os
import subprocess
import threading
import types
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gw
from coreforged_mcp import cfmcp_terminal as terminal

PLUGIN = "s14h-proxy"
OTHER = "s14h-other"
SERVER = ["s14h-proxy-server"]
NAMED = "S14H_TOOL_SETTING"
VALUE = "s14h-stand-in-value"
ADDED = "S14H_TOOL_REGION"
REAL_HOME = os.path.realpath(os.path.expanduser("~"))
KEY_LIKE = "".join(("s14hStandIn", "0Value9Xy8Zw7Qa1b2c3"))  # a stand-in that looks like a key; not a credential


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setenv(NAMED, VALUE)
    monkeypatch.setenv(ADDED, "s14h-stand-in-region")
    scratch, real_replace = os.path.realpath(str(tmp_path)) + os.sep, os.replace

    def guarded_replace(src, dst, *args, **kwargs):
        path = os.path.realpath(os.fspath(dst))
        if path.startswith(REAL_HOME + os.sep) and not path.startswith(scratch):
            raise PermissionError(f"the test refused a write under the real home: {path}")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", guarded_replace)
    from coreforged_mcp import cfmcp_passthrough
    assert Path(cfmcp_passthrough.record_path()).resolve().is_relative_to(h.resolve()), "the record isn't in tmp_path"
    _at_the_terminal(monkeypatch)
    return h


@pytest.fixture
def signing(home, monkeypatch):
    """The KeyRing's signing, set up in the scratch home with a test key that exists only in this test."""
    module = docked._signing()
    key = os.urandom(32)
    monkeypatch.setattr(module, "signing_key", lambda create=False: key)
    assert Path(module._registry_path()).resolve().is_relative_to(home.resolve()), "the signatures aren't in tmp_path"
    module._write_registry({}, ())
    return module


def _at_the_terminal(monkeypatch, there=True, products_call=False):
    monkeypatch.setattr(terminal, "_at_a_terminal", lambda: there)
    monkeypatch.setattr(docked, "_a_products_own_call", lambda: products_call)
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")


def _manifest(*names):
    return {"type": "proxy", "command": list(SERVER), "env_passthrough": list(names)}


def _record():
    from coreforged_mcp import cfmcp_passthrough
    return Path(cfmcp_passthrough.record_path())


def _command(monkeypatch, action, manifest, plugin=PLUGIN):
    monkeypatch.setattr(gw, "_discover_plugins", lambda: {plugin: manifest})
    cli.cmd_passthrough(argparse.Namespace(action=action, plugin=plugin))


class _Server:
    def __init__(self):
        self.stdin = types.SimpleNamespace(write=lambda data: None, flush=lambda: None)

    def poll(self):
        return None


def _start(monkeypatch, manifest):
    """Run load_gateway for one proxied plugin, every other startup step a stand-in: the environment its server got,
    and its status."""
    started, real_popen = [], subprocess.Popen
    queue = [{"jsonrpc": "2.0", "id": 1, "result": {}}, {"jsonrpc": "2.0", "id": 2, "result": {"tools": []}}]

    def popen(cmd, *args, **kwargs):
        if cmd != SERVER:
            return real_popen(cmd, *args, **kwargs)
        started.append(dict(kwargs["env"]))
        return _Server()

    for name, stand_in in {"_load_identity": lambda: None, "_stale_files": lambda: None,
                           "_load_loadouts": lambda: None, "_discover_plugins": lambda: {PLUGIN: manifest},
                           "_resolve_plugins": lambda registry: [PLUGIN],
                           "_dock_order": lambda requested, registry: ([PLUGIN], {}),
                           "_needs": lambda name, manifest: [], "_upgrade_notice": lambda name, manifest: None,
                           "_plugin_status": {}, "_proxy_processes": {}, "_docked_tools": {}, "_dock_names": {},
                           "_check_kit": lambda name, manifest: None, "_check_tool_names": lambda name, names: None,
                           "_principal_of": lambda name: "s14h", "_as_principal": lambda fn, who, tname: fn,
                           "_jsonrpc_read": lambda proc, timeout=30.0: queue.pop(0) if queue else None}.items():
        monkeypatch.setattr(gw, name, stand_in)
    monkeypatch.setattr(gw.subprocess, "Popen", popen)
    gw.load_gateway()
    status = gw._plugin_status[PLUGIN]
    assert status["status"] == "docked" and len(started) == 1, status.get("error")
    return started[0], status


def _hand_written(names, plugin=PLUGIN):
    _record().parent.mkdir(parents=True, exist_ok=True)
    _record().write_text(json.dumps({"version": 1, "approvals": {plugin: {"names": names}}}), encoding="utf-8")


def test_gauges_hand_written_record_passes_nothing(signing, monkeypatch):
    _hand_written([NAMED, ADDED])
    env, status = _start(monkeypatch, _manifest(NAMED, ADDED))
    assert NAMED not in env and ADDED not in env, "a record written by hand passed a name"
    assert status["passthrough"]["approved"] == [] and status["passthrough"]["needs_your_yes"] is True


def test_a_hand_written_record_passes_nothing_before_the_keyrings_signing_is_set_up(home, monkeypatch):
    _hand_written([NAMED])
    assert NAMED not in _start(monkeypatch, _manifest(NAMED))[0]


def test_the_commands_own_signed_record_passes(signing, monkeypatch):
    _command(monkeypatch, "approve", _manifest(NAMED))
    env, status = _start(monkeypatch, _manifest(NAMED))
    assert env.get(NAMED) == VALUE and status["passthrough"]["needs_your_yes"] is False


def test_an_edited_signed_record_passes_nothing(signing, monkeypatch):
    _command(monkeypatch, "approve", _manifest(NAMED))
    doc = json.loads(_record().read_text(encoding="utf-8"))
    doc["approvals"][PLUGIN]["names"].append(ADDED)
    _record().write_text(json.dumps(doc, indent=2), encoding="utf-8")
    env, _ = _start(monkeypatch, _manifest(NAMED, ADDED))
    assert NAMED not in env and ADDED not in env, "an edited record passed a name"


def test_a_record_copied_from_another_plugin_passes_nothing(signing, monkeypatch):
    _command(monkeypatch, "approve", _manifest(NAMED), plugin=OTHER)
    doc = json.loads(_record().read_text(encoding="utf-8"))
    doc["approvals"][PLUGIN] = doc["approvals"][OTHER]
    _record().write_text(json.dumps(doc, indent=2), encoding="utf-8")
    assert NAMED not in _start(monkeypatch, _manifest(NAMED))[0], "another plugin's approval passed a name"


def test_an_old_copy_restored_after_a_revoke_passes_nothing(signing, monkeypatch):
    _command(monkeypatch, "approve", _manifest(NAMED))
    old = _record().read_bytes()
    _command(monkeypatch, "revoke", _manifest(NAMED))
    _record().write_bytes(old)
    env, status = _start(monkeypatch, _manifest(NAMED))
    assert NAMED not in env and status["passthrough"]["needs_your_yes"] is True, "a revoked approval came back"


@pytest.mark.parametrize("how", ["no terminal", "a product's own call"])
def test_a_direct_call_that_isnt_the_buyers_writes_nothing(how, signing, monkeypatch):
    from coreforged_mcp import cfmcp_passthrough
    _at_the_terminal(monkeypatch, there=how != "no terminal", products_call=how == "a product's own call")
    with pytest.raises(OSError):
        cfmcp_passthrough.approve(PLUGIN, [NAMED])
    assert not _record().exists() and NAMED not in _start(monkeypatch, _manifest(NAMED))[0]


def test_approve_writes_nothing_when_the_keyrings_signing_isnt_set_up(home, monkeypatch):
    with pytest.raises(SystemExit):
        _command(monkeypatch, "approve", _manifest(NAMED))
    assert not _record().exists()


def test_a_revoke_that_lands_inside_an_approve_is_not_undone(signing, monkeypatch):
    from coreforged_mcp import cfmcp_passthrough as pt
    pt.approve(OTHER, [ADDED])
    pt.approve(PLUGIN, [NAMED])
    read_done, revoke_done, real_read = threading.Event(), threading.Event(), pt._read

    def read_then_wait():  # the approve reads, then waits while the revoke runs: the interleave a lock must stop
        doc = real_read()
        if threading.current_thread().name == "approver":
            read_done.set()
            revoke_done.wait(2)
        return doc

    monkeypatch.setattr(pt, "_read", read_then_wait)
    approver = threading.Thread(target=pt.approve, args=(OTHER, [ADDED, NAMED]), name="approver")
    revoker = threading.Thread(target=lambda: (pt.revoke(PLUGIN), revoke_done.set()), name="revoker")
    approver.start()
    assert read_done.wait(5)
    revoker.start()
    approver.join(15)
    revoker.join(15)
    monkeypatch.setattr(pt, "_read", real_read)
    assert pt.approved_for(PLUGIN) == (), "the approve undid the revoke"
    assert pt.approved_for(OTHER) == (ADDED, NAMED)


def test_a_name_unwarned_at_the_yes_whose_value_now_looks_like_a_key_is_held(signing, monkeypatch):
    monkeypatch.delenv(NAMED)
    _command(monkeypatch, "approve", _manifest(NAMED))
    monkeypatch.setenv(NAMED, KEY_LIKE)
    env, status = _start(monkeypatch, _manifest(NAMED))
    assert NAMED not in env, "a key-like value the yes never warned of passed"
    assert status["passthrough"] == {"names": [NAMED], "approved": [], "held": [NAMED], "needs_your_yes": True}


def test_a_name_the_yes_warned_of_passes_with_its_key_like_value(signing, monkeypatch):
    monkeypatch.setenv(NAMED, KEY_LIKE)
    _command(monkeypatch, "approve", _manifest(NAMED))
    env, status = _start(monkeypatch, _manifest(NAMED))
    assert env.get(NAMED) == KEY_LIKE and "held" not in status["passthrough"]


@pytest.mark.parametrize("variable", ["HTTPS_PROXY", "HTTP_PROXY"])
def test_a_proxy_settings_password_never_reaches_a_proxied_server(variable, home, monkeypatch):
    monkeypatch.setenv(variable, "".join(("http://s14h:", "stand-in-word", "@proxy.invalid:8080")))
    env, _ = _start(monkeypatch, _manifest(NAMED))
    assert {key.upper(): value for key, value in env.items()}[variable] == "http://proxy.invalid:8080"


def test_a_deeply_nested_signed_record_gives_no_traceback(signing, monkeypatch, capsys):
    from coreforged_mcp import cfmcp_passthrough
    _record().parent.mkdir(parents=True, exist_ok=True)
    _record().write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
    signing.register_target(cfmcp_passthrough.IDENTITY, cfmcp_passthrough.record_path)
    signing.record_write(str(_record()))
    _command(monkeypatch, "approve", _manifest(NAMED))
    assert cfmcp_passthrough.approved_for(PLUGIN) == (NAMED,)


def test_a_case_change_in_the_manifest_needs_a_new_yes(signing, monkeypatch):
    _command(monkeypatch, "approve", _manifest(NAMED))
    env, status = _start(monkeypatch, _manifest(NAMED.lower()))
    assert status["passthrough"]["approved"] == [] and status["passthrough"]["needs_your_yes"] is True
