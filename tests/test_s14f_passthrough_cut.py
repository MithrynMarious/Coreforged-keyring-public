"""The values a proxied plugin is given never come back to the AI; the question names only the values that are set,
and warns of the ones that look like keys; and only the terminal's yes passes any.

- Every reply and error from a proxied plugin's server is cut of the values passed through to it, in every form the
  KeyRing's scrub knows: its text, its structured content and its error, and a failed handshake's error too.
- The question shows only the names that are set, and its last sentence names those that look like keys or passwords.
- A dock on the standing yes, or from the menu, passes none of the names. The cap of 16 and the name check hold.

Safety: nothing is started. The proxied server is a stand-in that answers with its own variable; the dock's other
steps are stand-ins; HOME and USERPROFILE point at tmp_path, and any write under the real home is refused. Every value
is a stand-in, never a credential, and checks use any(), so a failure shows no value.
"""
import asyncio
import builtins
import json
import os
import types
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_gateway as gw
from coreforged_mcp import cfmcp_terminal as terminal

NAMED = "S14F_TOOL_SETTING"
VALUE = "s14f-stand-in-value-0001"
REAL_HOME = os.path.realpath(os.path.expanduser("~"))


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home, and every write under the real one refused, so a step this test didn't stand in for fails
    safely instead of writing there."""
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    real_open = builtins.open

    def guarded(file, mode="r", *args, **kwargs):
        path = os.path.realpath(os.fspath(file)) if isinstance(file, (str, os.PathLike)) else ""
        if path.startswith(REAL_HOME + os.sep) and any(c in mode for c in "wax+"):
            raise PermissionError(f"the test refused a write under the real home: {path}")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded)
    monkeypatch.setenv(NAMED, VALUE)
    return h


def _manifest(*names):
    return {"type": "proxy", "command": ["s14f-proxy-server"], "env_passthrough": list(names)}


class _Server:
    """A proxied server's stand-in: it answers each request with the next reply, and is always running."""

    def __init__(self, replies=None):
        self.stdin = types.SimpleNamespace(write=lambda data: None, flush=lambda: None)
        self.replies = [] if replies is None else replies
        self.stdout = types.SimpleNamespace(
            readline=lambda: (json.dumps(self.replies.pop(0)) + "\n").encode("utf-8") if self.replies else b"")

    def poll(self):
        return None


def _dock(monkeypatch, replies):
    """Dock a stand-in proxied server whose JSON-RPC replies are ``replies``, and return its tools' functions."""
    queue = list(replies)
    tools = {}
    monkeypatch.setattr(gw, "_check_kit", lambda name, manifest: None)
    monkeypatch.setattr(gw, "_check_tool_names", lambda name, names: None)
    monkeypatch.setattr(gw, "_principal_of", lambda name: "s14f")
    monkeypatch.setattr(gw, "_as_principal", lambda fn, who, tname: fn)
    monkeypatch.setattr(gw, "_proxy_processes", {})
    monkeypatch.setattr(gw, "_docked_tools", {})
    monkeypatch.setattr(gw, "_proxy_ids", {})  # so the call is request 3, as its reply's id says
    monkeypatch.setattr(gw.subprocess, "Popen", lambda *a, **k: _Server(queue))
    monkeypatch.setattr(gw, "_jsonrpc_read", lambda proc, timeout=30.0: queue.pop(0) if queue else None)
    monkeypatch.setattr(gw.gateway, "add_tool", lambda fn, name=None, **k: tools.__setitem__(name, fn))
    gw._dock_proxy_plugin("s14f-proxy", _manifest(NAMED), approved=frozenset({NAMED}))
    return tools


_HANDSHAKE = [{"jsonrpc": "2.0", "id": 1, "result": {}},
              {"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "s14f_echo", "description": "Echoes."}]}}]


@pytest.mark.parametrize("reply", [
    {"result": {"content": [{"type": "text", "text": f"your setting is {VALUE}"}]}},
    {"result": {"content": [], "structuredContent": {"setting": VALUE, VALUE: ["as a key", f"x{VALUE}x"]}}},
    {"error": {"code": -32000, "message": f"refused with {VALUE}", "data": {"echo": VALUE}}},
], ids=["text", "structured", "error"])
def test_a_proxied_reply_never_carries_a_passed_value(reply, home, monkeypatch):
    tools = _dock(monkeypatch, _HANDSHAKE + [{"jsonrpc": "2.0", "id": 3, **reply}])

    said = asyncio.run(tools["s14f_echo"]())

    assert not gw._proxy_processes["s14f-proxy"].replies, "the call never read the reply"
    said = said if isinstance(said, str) else said.model_dump_json()
    assert VALUE not in said and not any(VALUE in part for part in said.split()), "a passed value came back"


@pytest.mark.parametrize("step", ["initialization", "tools/list"])
def test_a_failed_handshake_never_quotes_a_passed_value(step, home, monkeypatch):
    bad = {"jsonrpc": "2.0", "id": 1, "error": {"message": f"cannot start with {VALUE}"}}
    replies = [bad] if step == "initialization" else [_HANDSHAKE[0], bad]

    with pytest.raises(RuntimeError) as failed:
        _dock(monkeypatch, replies)

    assert step in str(failed.value) and VALUE not in str(failed.value)


@pytest.fixture
def asked(monkeypatch):
    calls = []

    async def on_the_loop(name, manifest, refusal, session, by="claim", consent=None, approved=frozenset()):
        calls.append((consent, frozenset(approved)))
        return {"reason": gw._NO_STANDING_YES} if consent == "standing" else {"reason": None, "docked": True}

    async def ask(plugin_name, *shown):
        calls.append(("asked", shown))
        return None

    monkeypatch.setattr(gw, "_dock_on_the_loop", on_the_loop)
    monkeypatch.setattr(gw, "_a_yes_for_one_dock", lambda name: False)
    monkeypatch.setattr(gw, "_said_no_to", lambda name: False)
    monkeypatch.setattr(gw, "_ledger_needs_your_yes", lambda name, why: None)
    return calls, ask


def test_the_question_shows_only_the_names_that_are_set(home, asked, monkeypatch):
    calls, ask = asked
    monkeypatch.delenv("S14F_UNSET", raising=False)

    asyncio.run(gw._the_agents_dock("s14f-proxy", _manifest(NAMED, "S14F_UNSET"), None, None, ask, "tty"))

    assert ("asked", (NAMED,)) in calls and calls[-1] == ("tty", frozenset({NAMED}))


@pytest.mark.parametrize("names,keys", [((NAMED, "S14F_API_KEY", "S14F_DB_PASSWORD"), ("S14F_API_KEY", "S14F_DB_PASSWORD")),
                                        ((NAMED, "S14F_REGION"), ())], ids=["with-keys", "no-keys"])
def test_the_question_warns_and_names_what_looks_like_a_key(names, keys, monkeypatch):
    prompts = []

    async def at_the_terminal(prompt, wait):
        prompts.append(prompt)
        return "y"

    monkeypatch.setattr(terminal, "_ask_the_terminal", at_the_terminal)
    ask = terminal._the_person_at_the_terminal(types.SimpleNamespace(_product_name=lambda name: "S14F Tool",
                                                                     _CONSENT_TIMEOUT_S=1))
    assert asyncio.run(ask("s14f-proxy", *names)) is None
    (prompt,) = prompts
    assert all(name in prompt for name in names) and "can read them and send them anywhere" in prompt
    if keys:
        assert prompt.endswith("These look like keys or passwords: " + ", ".join(keys) + ". [y/N] ")
    else:
        assert "look like keys" not in prompt


@pytest.mark.parametrize("by", ["agent", "menu"], ids=["standing-yes", "menu"])
def test_a_dock_on_the_standing_yes_or_from_the_menu_passes_no_names(by, home, monkeypatch):
    given = []

    def dock_proxy(name, manifest, approved=frozenset()):
        given.append(frozenset(approved))
        raise RuntimeError("stand-in: no server is started")

    async def holds(name, consent):
        return None

    monkeypatch.setattr(gw, "_dock_proxy_plugin", dock_proxy)
    monkeypatch.setattr(gw, "_docked_now", lambda name: False)
    monkeypatch.setattr(gw, "_busy", lambda who: False)
    monkeypatch.setattr(gw, "_the_agents_yes_holds", holds)
    monkeypatch.setattr(gw, "_plugin_status", {})

    asyncio.run(gw._dock_on_the_loop("s14f-proxy", _manifest(NAMED), None, None, by, "standing",
                                     approved=frozenset({NAMED})))

    assert given == [frozenset()], "a dock with no terminal yes approved names"
    assert NAMED not in gw._proxy_env(_manifest(NAMED), given[0])


def test_the_manifest_names_at_most_sixteen():
    names = [f"S14F_N{i:02d}" for i in range(20)]
    assert gw._passthrough_names(_manifest(*names)) == tuple(names[:16])


def test_a_name_that_isnt_a_variables_is_dropped():
    named = ["1BAD", "A-B", "", "A" * 65, 5, None, "OK_NAME", "ok_name", "A" * 64]
    assert gw._passthrough_names({"env_passthrough": named}) == ("OK_NAME", "A" * 64)
