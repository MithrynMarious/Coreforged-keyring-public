"""Replacing a key already on the ring takes a person at a real terminal (`keyring add NAME --replace`).

`keyring add NAME --replace` swaps the value of a key that is already stored, and the key keeps the grants it had.
`--prompt` has always needed a real terminal. `--from-file` did not, so a shell an agent runs could swap a stored
key's value, and the control files were signed as the write landed. The gate now comes first in cmd_add: `--replace`
without a real terminal is refused before the value file, the store or the records are read, and before anything is
written or signed, whatever the value's source. A new key from a file, without --replace, still goes on without one.

Every test runs under a scratch HOME with invented values only. A terminal is simulated the way the intake's other
terminal tests do it: by setting the intake's own check (``_stdin_is_terminal``) or its ``_require_terminal``.
"""
import argparse
import getpass
import importlib.util
import json
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
SRC = PLUGIN.parents[1]  # src/coreforged_mcp
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_intake as intake  # noqa: E402

OLD = "old-dummy-value-4401"  # pragma: allowlist secret
NEW = "new-dummy-value-4402"  # pragma: allowlist secret
FRESH = "fresh-dummy-value-4403"  # pragma: allowlist secret


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    return h


def _file(tmp_path, name, text):
    p = tmp_path / "incoming" / name
    p.parent.mkdir(exist_ok=True)
    p.write_text(text + "\n", encoding="utf-8")
    return p


@pytest.fixture
def ring(home, tmp_path):
    """A ring that already holds k1 (OLD), granted to sparta: put there without a terminal, as a new key may be."""
    assert intake.main(["add", "k1", "--from-file", str(_file(tmp_path, "old.txt", OLD)), "--grant", "sparta"]) == 0
    return home


@pytest.fixture
def newer(tmp_path):
    return _file(tmp_path, "new.txt", NEW)


@pytest.fixture
def spies(monkeypatch):
    """What a refused run must never reach: the value file, the store, and the writer of the store and the records."""
    reached = []
    for fn in ("_read_value", "_load_store", "_commit"):
        real = getattr(intake, fn)

        def spy(*a, _real=real, _fn=fn, **k):
            reached.append(_fn)
            return _real(*a, **k)

        monkeypatch.setattr(intake, fn, spy)
    return reached


@pytest.fixture
def no_prompt(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the hidden prompt was reached")
    monkeypatch.setattr(getpass, "getpass", refuse)


def _tree(root):
    """Every file under ``root`` by relative path, with its bytes: the whole of what a run could change."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _stored(name):
    return intake._load_store(intake._store_path()[0]).get(name)


def _perms(home):
    return json.loads((home / ".coreforged" / "keyring" / "permissions.json").read_text(encoding="utf-8"))


def _at_a_terminal(monkeypatch, seam):
    if seam == "stdin":
        monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    else:
        monkeypatch.setattr(intake, "_require_terminal", lambda what: None)


# --- --replace without a real terminal is refused, whatever the value's source --------------------------------

def test_replace_from_a_file_without_a_terminal_is_refused(ring, newer, spies, capsys):
    before = _tree(ring)
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta", "--replace"]) == 1
    reached = list(spies)
    err = capsys.readouterr().err
    assert "needs a person at a real terminal" in err
    assert "--replace writes over a key already on the ring, so it needs a person at a real terminal" in err
    assert "run this there:\n    coreforged-mcp keyring add k1 --grant sparta --from-file " in err
    assert str(newer) in err and " --replace\nIf 'k1' is a new key, leave out --replace." in err, (
        "the refusal names the command to run at a terminal")
    assert "Nothing was read or stored." in err
    assert reached == [], "a refused replace reads no value file, opens no store and writes nothing"
    assert _tree(ring) == before, "nothing is written or signed"
    assert _stored("k1") == OLD
    assert NEW not in err


def test_replace_at_the_prompt_without_a_terminal_is_refused(ring, spies, no_prompt, capsys):
    before = _tree(ring)
    assert intake.main(["add", "k1", "--prompt", "--grant", "sparta", "--replace"]) == 1
    reached = list(spies)
    err = capsys.readouterr().err
    assert "--replace writes over a key already on the ring, so it needs a person at a real terminal" in err
    assert "run this there:\n    coreforged-mcp keyring add k1 --grant sparta --prompt --replace\n" in err
    assert reached == [], "a refused replace reads no value file, opens no store and writes nothing"
    assert _tree(ring) == before, "nothing is written or signed"
    assert _stored("k1") == OLD


def test_the_terminal_is_asked_for_before_the_value_source_is_looked_at(ring, spies):
    """The gate is on --replace, not on one way of giving the value: it comes before the intake looks at the source."""
    args = argparse.Namespace(name="k1", grant="sparta", replace=True, from_file=None, prompt=False,
                              service=None, description=None)
    with pytest.raises(intake.IntakeError) as refused:
        intake.cmd_add(args)
    assert "needs a person at a real terminal" in str(refused.value)
    assert list(spies) == []


def test_the_gateway_command_is_gated_too(ring, newer, monkeypatch, capsys):
    """`coreforged-mcp keyring add` hands its arguments to cmd_add, so it has no side door."""
    spec = importlib.util.spec_from_file_location("coreforged_mcp.cfmcp_welcome", SRC / "cfmcp_welcome.py")
    welcome = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(welcome)
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_welcome", welcome)
    spec = importlib.util.spec_from_file_location("_replace_gate_cli", SRC / "cfmcp_cli.py")
    cli = importlib.util.module_from_spec(spec)
    sys.modules["_replace_gate_cli"] = cli
    spec.loader.exec_module(cli)
    keyring = ring / ".coreforged" / "keyring"
    before = _tree(keyring)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "keyring", "add", "k1", "--from-file", str(newer),
                                      "--grant", "sparta", "--replace"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert "needs a person at a real terminal" in capsys.readouterr().err
    assert _tree(keyring) == before
    assert _stored("k1") == OLD


# --- at a real terminal, replacing still works ----------------------------------------------------------------

@pytest.mark.parametrize("seam", ["stdin", "require"])
def test_replace_at_a_terminal_still_replaces_from_a_file(ring, newer, monkeypatch, capsys, seam):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    _at_a_terminal(monkeypatch, seam)
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta", "--replace"]) == 0
    out = capsys.readouterr().out
    assert "replaced 'k1'" in out and "granted 'k1' to 'sparta'" in out
    assert NEW not in out
    assert _stored("k1") == NEW
    assert _perms(ring)["sparta"] == ["k1"]


def test_replace_at_a_terminal_still_replaces_at_the_prompt(ring, monkeypatch, capsys):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="", stream=None: NEW)
    assert intake.main(["add", "k1", "--prompt", "--grant", "sparta", "--replace"]) == 0
    out = capsys.readouterr().out
    assert "replaced 'k1'" in out and NEW not in out
    assert _stored("k1") == NEW


# --- what the gate leaves alone --------------------------------------------------------------------------------

def test_a_new_key_from_a_file_still_goes_on_without_a_terminal(home, tmp_path, capsys):
    fresh = _file(tmp_path, "fresh.txt", FRESH)
    assert intake.main(["add", "k2", "--from-file", str(fresh), "--grant", "sparta"]) == 0
    out = capsys.readouterr().out
    assert "added 'k2'" in out and "granted 'k2' to 'sparta'" in out
    assert FRESH not in out
    assert _stored("k2") == FRESH
    assert _perms(home)["sparta"] == ["k2"]


def test_an_existing_key_without_replace_is_still_refused_for_the_missing_flag(ring, newer, capsys):
    assert intake.main(["add", "k1", "--from-file", str(newer), "--grant", "sparta"]) == 1
    err = capsys.readouterr().err
    assert "'k1' is already on the ring; pass --replace to overwrite it." in err
    assert "real terminal" not in err
    assert _stored("k1") == OLD
