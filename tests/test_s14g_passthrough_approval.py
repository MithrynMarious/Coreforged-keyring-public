"""The buyer's yes for a proxied plugin's pass-through names, given once in their own terminal before the gateway
starts, on the product owner's word ("Approve once, in terminal (Recommended)").

- `coreforged-mcp passthrough approve <plugin>` shows every name the plugin's manifest asks for and records the yes for
  that exact list; `passthrough revoke <plugin>` takes it back. Both need a real terminal. Nothing on the AI's side, no
  tool, no menu and no environment variable, writes or widens an approval: only that command calls the writer.
- At startup a name passes only if the manifest lists it, the approval holds it, it is set, and it is past the deny
  list, the name check and the cap. A name added after the yes doesn't pass until a new yes, an approved name the
  manifest dropped doesn't pass either, and status says when a new yes is needed. Replies are still cut.
- A value that looks like a key is flagged by its value too, where the value is known.

Safety: nothing is started. The proxied server is a stand-in, and so are the gateway's other startup steps. HOME and
USERPROFILE point at tmp_path, the record's path is checked to be there before anything runs, and any write under the
real home outside tmp_path is refused. Every value is a stand-in, never a credential; the key-shaped ones are built
from parts, so no key-shaped literal sits in this file.
"""
import argparse
import ast
import asyncio
import builtins
import json
import os
import subprocess
import types
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gw
from coreforged_mcp import cfmcp_terminal as terminal

PLUGIN = "s14g-proxy"
SERVER = ["s14g-proxy-server"]
NAMED = "S14G_TOOL_SETTING"
VALUE = "s14g-stand-in-value"
ADDED = "S14G_TOOL_REGION"
ADDED_VALUE = "s14g-stand-in-region"
UNNAMED = "S14G_OTHER"
REAL_HOME = os.path.realpath(os.path.expanduser("~"))
SRC = Path(gw.__file__).resolve().parent
_FAKE = "s14gStandIn0Value9Xy8Zw7Q"

# Stand-ins shaped like the values CipherWard named, whose names the name check misses. None is a credential.
LOOKS_LIKE_A_KEY = {
    "DATABASE_URL": "".join(("postgres://", "s14g:stand-in-word", "@db.invalid/app")),
    "MONGODB_URI": "".join(("mongodb+srv://", "s14g:stand-in-word", "@cluster0.invalid/app")),
    "SENTRY_DSN": "".join(("https://", "0123456789abcdef" * 2, "@o0.ingest.invalid/1")),
    "SLACK_WEBHOOK_URL": "".join(("https://hooks.example.invalid/services/", "T0S14G00/B0S14G00/", _FAKE)),
    "GH_PAT": "".join(("gh", "p_", _FAKE, "a1b2c3d4e5f6")),
    "JWT": ".".join(("e" + "yJhbGciOiJIUzI1NiJ9", "e" + "yJzdWIiOiJzMTRnIn0", "s14gStandInSignature0123456789abcdef")),
    "LICENSE": "-".join(("S14G7", "STAND9", "INVAL", "UE0X1", "Y2Z3Q")),
    "SIGNING_SALT": "".join(("s14gStandInSalt", "Value7Kq2Xw9Zr")),
}
PLAIN = ["us-east-1", "https://example.invalid/docs/getting-started", "/etc/s14g/settings.json",
         "my-service-name-production-east", "s14f-stand-in-value-0001", "Production_Database_Name_2024"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A scratch home, and every write under the real one outside tmp_path refused, so a step this test didn't stand
    in for fails safely instead of writing there."""
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    scratch = os.path.realpath(str(tmp_path)) + os.sep

    def refused(path):
        path = os.path.realpath(os.fspath(path))
        return path.startswith(REAL_HOME + os.sep) and not path.startswith(scratch)

    real_open, real_os_open, real_replace = builtins.open, os.open, os.replace

    def guarded_open(file, mode="r", *args, **kwargs):
        if isinstance(file, (str, os.PathLike)) and any(c in mode for c in "wax+") and refused(file):
            raise PermissionError(f"the test refused a write under the real home: {file}")
        return real_open(file, mode, *args, **kwargs)

    def guarded_os_open(path, flags, *args, **kwargs):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT) and refused(path):
            raise PermissionError(f"the test refused a write under the real home: {path}")
        return real_os_open(path, flags, *args, **kwargs)

    def guarded_replace(src, dst, *args, **kwargs):
        if refused(dst):
            raise PermissionError(f"the test refused a write under the real home: {dst}")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "open", guarded_os_open)
    monkeypatch.setattr(os, "replace", guarded_replace)
    monkeypatch.setenv(NAMED, VALUE)
    monkeypatch.setenv(ADDED, ADDED_VALUE)
    monkeypatch.setenv(UNNAMED, "s14g-stand-in-other")
    # S-14h: approvals are signed with the KeyRing's control-signing key, so the scratch home gets a signing set-up
    # of its own: a test key that exists only in this test, and an empty signature registry.
    signing, key = docked._signing(), os.urandom(32)
    monkeypatch.setattr(signing, "signing_key", lambda create=False: key)
    signing._write_registry({}, ())
    return h


def _record(home):
    """The approval record's path, checked to be in the test's home, out of every package and plugin folder."""
    from coreforged_mcp import cfmcp_passthrough
    path = Path(cfmcp_passthrough.record_path()).resolve()
    assert path.is_relative_to(home.resolve()), "the approval record isn't in the test's home"
    assert not path.is_relative_to(SRC) and not path.is_relative_to((home / ".coreforged" / "plugins").resolve())
    return path


def _approved(record):
    return json.loads(record.read_text(encoding="utf-8"))["approvals"]


def _manifest(*names):
    return {"type": "proxy", "command": list(SERVER), "env_passthrough": list(names)}


class _Server:
    """A proxied server's stand-in: always running, and what it is sent goes nowhere."""

    def __init__(self):
        self.stdin = types.SimpleNamespace(write=lambda data: None, flush=lambda: None)

    def poll(self):
        return None


_HANDSHAKE = [{"jsonrpc": "2.0", "id": 1, "result": {}},
              {"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "s14g_echo", "description": "Echoes."}]}}]


def _start(monkeypatch, manifest, replies=()):
    """Run load_gateway for one proxied plugin, every other startup step a stand-in. Returns the environment its server
    was started with, its status, and its docked tools."""
    started, tools, queue = [], {}, _HANDSHAKE + list(replies)
    real_popen = subprocess.Popen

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
                           "_plugin_status": {}, "_proxy_processes": {}, "_docked_tools": {},
                           "_check_kit": lambda name, manifest: None, "_check_tool_names": lambda name, names: None,
                           "_principal_of": lambda name: "s14g", "_as_principal": lambda fn, who, tname: fn,
                           "_jsonrpc_read": lambda proc, timeout=30.0: queue.pop(0) if queue else None}.items():
        monkeypatch.setattr(gw, name, stand_in)
    monkeypatch.setattr(gw.subprocess, "Popen", popen)
    monkeypatch.setattr(gw.gateway, "add_tool", lambda fn, name=None, **k: tools.__setitem__(name, fn))
    gw.load_gateway()
    status = gw._plugin_status[PLUGIN]
    assert status["status"] == "docked" and len(started) == 1, status.get("error")
    return started[0], status, tools


def _at_the_terminal(monkeypatch, answer="y", there=True, products_call=False):
    """The command's terminal: whether one is there, whether a product's own code is calling, and what is typed."""
    asked = []
    monkeypatch.setattr(terminal, "_at_a_terminal", lambda: there)
    monkeypatch.setattr(docked, "_a_products_own_call", lambda: products_call)
    monkeypatch.setattr(builtins, "input", lambda prompt="": asked.append(prompt) or answer)
    return asked


def _command(monkeypatch, action, manifest):
    monkeypatch.setattr(gw, "_discover_plugins", lambda: {PLUGIN: manifest})
    cli.cmd_passthrough(argparse.Namespace(action=action, plugin=PLUGIN))


def test_a_name_reaches_the_child_at_startup_only_after_the_terminal_approval_and_only_that_name(home, monkeypatch):
    record = _record(home)
    env, status, _ = _start(monkeypatch, _manifest(NAMED))
    assert NAMED not in env, "a name passed before any approval"
    assert status["passthrough"] == {"names": [NAMED], "approved": [], "needs_your_yes": True}

    from coreforged_mcp.plugins.keyring import cfkr_crypto
    made_private, real_restrict = [], cfkr_crypto._restrict_or_raise
    monkeypatch.setattr(cfkr_crypto, "_restrict_or_raise", lambda path: made_private.append(path) or real_restrict(path))
    asked = _at_the_terminal(monkeypatch)
    _command(monkeypatch, "approve", _manifest(NAMED))
    assert asked == [cli.PASSTHROUGH_PROMPT.format(product=PLUGIN, names=NAMED, keys="")]
    assert _approved(record)[PLUGIN]["names"] == [NAMED]
    assert [Path(p).parent.resolve() for p in made_private] == [record.parent], "the record wasn't made private"

    env, status, _ = _start(monkeypatch, _manifest(NAMED))
    assert env.get(NAMED) == VALUE, "the approved name didn't pass"
    assert UNNAMED not in env and ADDED not in env, "a name the approval doesn't hold passed"
    assert status["passthrough"] == {"names": [NAMED], "approved": [NAMED], "needs_your_yes": False}


@pytest.mark.parametrize("answer", ["n", "", "yes please"])
def test_anything_but_a_yes_approves_nothing(answer, home, monkeypatch):
    record = _record(home)
    _at_the_terminal(monkeypatch, answer=answer)
    _command(monkeypatch, "approve", _manifest(NAMED))
    assert not record.exists(), "an approval was written without a yes"
    assert NAMED not in _start(monkeypatch, _manifest(NAMED))[0]


@pytest.mark.parametrize("how", ["no terminal", "a product's own call"])
def test_an_approval_cant_come_from_the_ais_side(how, home, monkeypatch):
    record = _record(home)
    asked = _at_the_terminal(monkeypatch, there=how != "no terminal", products_call=how == "a product's own call")
    with pytest.raises(SystemExit):
        _command(monkeypatch, "approve", _manifest(NAMED))
    assert asked == [], "the question was asked without a person at a real terminal"
    assert not record.exists(), "an approval was written without a real terminal's yes"
    assert NAMED not in _start(monkeypatch, _manifest(NAMED))[0]


def test_no_environment_variable_approves_a_name(home, monkeypatch):
    record = _record(home)
    for name in ("COREFORGED_PASSTHROUGH", "COREFORGED_PASSTHROUGH_APPROVED", "COREFORGED_APPROVE", "COREFORGED_YES"):
        monkeypatch.setenv(name, NAMED)
    env, status, _ = _start(monkeypatch, _manifest(NAMED))
    assert NAMED not in env and not record.exists()
    assert status["passthrough"]["needs_your_yes"] is True


def test_only_the_terminal_command_writes_an_approval():
    """No tool, no menu and no other code writes an approval: outside cfmcp_passthrough itself, its writers are named
    only in cfmcp_cli.cmd_passthrough, after its terminal check, and never imported by name."""
    writers, where = {"approve", "revoke", "_write"}, set()
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if path.name == "cfmcp_passthrough.py" or "cfmcp_passthrough" not in text:
            continue
        tree = ast.parse(text)
        functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("cfmcp_passthrough"):
                assert not writers & {alias.name for alias in node.names}, f"{path.name} imports a writer by name"
            if isinstance(node, ast.Attribute) and node.attr in writers:
                inside = [fn for fn in functions if fn.lineno <= node.lineno <= fn.end_lineno]
                where.add((path.name, max(inside, key=lambda fn: fn.lineno).name if inside else "<module>"))
    assert where == {("cfmcp_cli.py", "cmd_passthrough")}


def test_a_changed_list_passes_nothing_new_until_a_new_yes(home, monkeypatch):
    _record(home)
    _at_the_terminal(monkeypatch)
    _command(monkeypatch, "approve", _manifest(NAMED))
    env, status, _ = _start(monkeypatch, _manifest(NAMED, ADDED))
    assert env.get(NAMED) == VALUE and ADDED not in env, "a name added after the yes passed"
    assert status["passthrough"] == {"names": [NAMED, ADDED], "approved": [NAMED], "needs_your_yes": True}

    _command(monkeypatch, "approve", _manifest(NAMED, ADDED))
    env, status, _ = _start(monkeypatch, _manifest(NAMED, ADDED))
    assert env.get(NAMED) == VALUE and env.get(ADDED) == ADDED_VALUE
    assert status["passthrough"]["needs_your_yes"] is False


def test_an_approved_name_the_manifest_dropped_doesnt_pass(home, monkeypatch):
    _record(home)
    _at_the_terminal(monkeypatch)
    _command(monkeypatch, "approve", _manifest(NAMED, ADDED))
    env, status, _ = _start(monkeypatch, _manifest(NAMED))
    assert env.get(NAMED) == VALUE and ADDED not in env, "an approved name the manifest no longer lists passed"
    assert status["passthrough"] == {"names": [NAMED], "approved": [NAMED], "needs_your_yes": True}


def test_a_taken_back_approval_passes_nothing(home, monkeypatch):
    record = _record(home)
    _at_the_terminal(monkeypatch)
    _command(monkeypatch, "approve", _manifest(NAMED))
    _command(monkeypatch, "revoke", _manifest(NAMED))
    assert PLUGIN not in _approved(record)
    env, status, _ = _start(monkeypatch, _manifest(NAMED))
    assert NAMED not in env, "a taken-back approval still passed its name"
    assert status["passthrough"] == {"names": [NAMED], "approved": [], "needs_your_yes": True}


def test_taking_an_approval_back_needs_the_terminal_too(home, monkeypatch):
    record = _record(home)
    _at_the_terminal(monkeypatch)
    _command(monkeypatch, "approve", _manifest(NAMED))
    _at_the_terminal(monkeypatch, there=False)
    with pytest.raises(SystemExit):
        _command(monkeypatch, "revoke", _manifest(NAMED))
    assert _approved(record)[PLUGIN]["names"] == [NAMED]


@pytest.mark.parametrize("denied", ["COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "Coreforged_Loadout", "keyring_x"])
def test_a_denied_name_never_passes_whatever_the_approval_says(denied, home, monkeypatch):
    record = _record(home)
    monkeypatch.setenv(denied, "s14g-stand-in-denied")
    asked = _at_the_terminal(monkeypatch)
    _command(monkeypatch, "approve", _manifest(denied, NAMED))
    assert denied not in asked[0] and _approved(record)[PLUGIN]["names"] == [NAMED], "a denied name was offered"
    # A record that holds it anyway, even one signed as the command signs, passes it nothing.
    record.write_text(json.dumps({"version": 1, "approvals": {PLUGIN: {"names": [denied, NAMED]}}}), encoding="utf-8")
    from coreforged_mcp import cfmcp_passthrough
    signing = docked._signing()
    signing.register_target(cfmcp_passthrough.IDENTITY, cfmcp_passthrough.record_path)
    signing.record_write(str(record))
    env, _, _ = _start(monkeypatch, _manifest(denied, NAMED))
    assert env.get(NAMED) == VALUE
    assert not {denied.upper()} & {key.upper() for key in env}, "a denied name passed"


def test_a_reply_from_a_plugin_started_with_an_approved_name_never_carries_its_value(home, monkeypatch):
    _record(home)
    _at_the_terminal(monkeypatch)
    _command(monkeypatch, "approve", _manifest(NAMED))
    reply = {"jsonrpc": "2.0", "id": 3, "result": {"content": [{"type": "text", "text": f"your setting is {VALUE}"}]}}
    env, _, tools = _start(monkeypatch, _manifest(NAMED), [reply])
    said = asyncio.run(tools["s14g_echo"]())
    assert env.get(NAMED) == VALUE and VALUE not in said, "a passed value came back"


@pytest.mark.parametrize("name", sorted(LOOKS_LIKE_A_KEY))
def test_a_value_that_looks_like_a_key_is_flagged_by_its_value(name):
    from coreforged_mcp.cfmcp_passthrough import value_looks_like_a_key
    assert not terminal._looks_like_a_key(name), "the name alone already flags it"
    assert value_looks_like_a_key(LOOKS_LIKE_A_KEY[name])


@pytest.mark.parametrize("value", PLAIN)
def test_a_plain_value_isnt_flagged(value):
    from coreforged_mcp.cfmcp_passthrough import value_looks_like_a_key
    assert not value_looks_like_a_key(value)


@pytest.mark.parametrize("name", sorted(LOOKS_LIKE_A_KEY))
def test_the_dock_time_question_flags_a_key_by_its_value(name, monkeypatch):
    monkeypatch.setenv(name, LOOKS_LIKE_A_KEY[name])
    prompts = []

    async def at_the_terminal(prompt, wait):
        prompts.append(prompt)
        return "y"

    monkeypatch.setattr(terminal, "_ask_the_terminal", at_the_terminal)
    ask = terminal._the_person_at_the_terminal(types.SimpleNamespace(_product_name=lambda plugin: "S14G Tool",
                                                                     _CONSENT_TIMEOUT_S=1))
    asyncio.run(ask(PLUGIN, name))
    assert f"These look like keys or passwords: {name}." in prompts[0]
    assert LOOKS_LIKE_A_KEY[name] not in prompts[0], "the question showed the value"


def test_the_approval_question_shows_every_name_marks_the_unset_and_flags_keys_by_value(home, monkeypatch):
    record = _record(home)
    monkeypatch.setenv("SIGNING_SALT", LOOKS_LIKE_A_KEY["SIGNING_SALT"])
    for unset in ("DATABASE_URL", "S14G_API_TOKEN"):
        monkeypatch.delenv(unset, raising=False)
    asked = _at_the_terminal(monkeypatch)
    _command(monkeypatch, "approve", _manifest(NAMED, "SIGNING_SALT", "DATABASE_URL", "S14G_API_TOKEN"))
    names = f"{NAMED}, SIGNING_SALT, DATABASE_URL{cli.PASSTHROUGH_UNSET}, S14G_API_TOKEN{cli.PASSTHROUGH_UNSET}"
    keys = cli.PASSTHROUGH_KEYS.format(keys="SIGNING_SALT, S14G_API_TOKEN")
    assert asked == [cli.PASSTHROUGH_PROMPT.format(product=PLUGIN, names=names, keys=keys)]
    assert LOOKS_LIKE_A_KEY["SIGNING_SALT"] not in asked[0], "the question showed a value"
    assert _approved(record)[PLUGIN]["names"] == [NAMED, "SIGNING_SALT", "DATABASE_URL", "S14G_API_TOKEN"]
