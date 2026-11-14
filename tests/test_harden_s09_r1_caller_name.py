"""PRODUCTHARDEN-285 S-09 round 1: the caller's name comes from something the agent can't write.

New file; no existing test is touched. The launch names its caller, and an agent that can write the client's config or
the environment can name any caller. Once the control files are signed, a caller with grants of its own is served only
when it is the signed default caller, a standing caller (allow-caller, at a terminal) or one a person said yes to in
the run. The dock's standing yes, agent_dock.json, is signed the same way. The signing key goes to the file fallback
under the per-test scratch home (conftest); no real key is minted.
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
PLUGIN = SRC / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_control_signing as cs  # noqa: E402
import cfkr_intake as intake  # noqa: E402
from coreforged_mcp import cfmcp_docked as docked  # noqa: E402

GRANTS = {"alice": ["k1"], "bob": ["k2"], "_default": []}


@pytest.fixture(autouse=True)
def _file_backend(monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)


def _ring() -> Path:
    ring = Path(cs.user_keyring_dir())
    ring.mkdir(parents=True, exist_ok=True)
    (ring / "permissions.json").write_text(json.dumps(GRANTS), encoding="utf-8")
    return ring


def _server(name="_s09_r1_server"):
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "cfkr_server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    return server


@pytest.fixture
def adopted(monkeypatch, capsys):
    """A ring whose first run served alice: alice is the signed default caller."""
    ring = _ring()
    monkeypatch.setenv("COREFORGED_CALLER", "alice")
    server = _server()
    signed = server.adopt_on_first_run()
    assert "callers.json" in signed and "permissions.json" in signed
    err = capsys.readouterr().err
    assert "The default caller is 'alice', the caller this launch serves" in err
    return server, ring


def _at_a_terminal(monkeypatch):
    monkeypatch.setattr(intake, "_require_terminal", lambda what: None)


# --- the signed default caller, and no keys for another until a yes ---------------------------------------

def test_before_adoption_any_launch_caller_is_served_as_today(monkeypatch):
    _ring()
    monkeypatch.setenv("COREFORGED_CALLER", "bob")
    server = _server()
    assert server._caller() == "bob" and server.caller_refusal("bob") is None


def test_the_first_run_adopts_the_caller_in_use_and_nothing_that_worked_is_refused(adopted, monkeypatch):
    server, ring = adopted
    assert json.loads((ring / "callers.json").read_text(encoding="utf-8"))["default"] == "alice"
    cs.verify(str(ring / "callers.json"), "callers.json")
    assert server._caller() == "alice"


@pytest.mark.parametrize("var", ["COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"])
def test_an_edited_launch_naming_another_caller_with_grants_gets_none_of_its_keys(adopted, monkeypatch, var):
    server, _ = adopted
    monkeypatch.delenv("COREFORGED_CALLER", raising=False)
    monkeypatch.setenv(var, "bob")  # an agent's edit of .mcp.json's env, or of the inherited environment
    assert server._caller() is None
    code, message = server._no_principal()
    assert code == "caller_not_allowed"
    assert "'bob'" in message and "coreforged-mcp keyring allow-caller bob" in message
    result = server.keyring_authenticated_request(service="api", secret_name="k2")
    assert "allow-caller bob" in result.get("error", ""), result


@pytest.mark.parametrize("caller", ["default", "carol"])
def test_a_caller_with_no_grants_of_its_own_does_not_change(adopted, monkeypatch, caller):
    server, _ = adopted
    monkeypatch.setenv("COREFORGED_CALLER", caller)
    assert server._caller() == caller and server.caller_refusal(caller) is None


# --- standing callers and the default, at a terminal only -------------------------------------------------

@pytest.mark.parametrize("command", ["cmd_set_caller", "cmd_allow_caller", "cmd_revoke_caller"])
def test_the_caller_commands_refuse_without_a_real_terminal(adopted, command):
    _, ring = adopted
    before = (ring / "callers.json").read_bytes()
    with pytest.raises(intake.IntakeError, match="real terminal"):
        getattr(intake, command)(argparse.Namespace(name="bob"))
    assert (ring / "callers.json").read_bytes() == before


def test_a_standing_caller_works_from_a_config_until_revoked(adopted, monkeypatch, capsys):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    server, ring = adopted
    _at_a_terminal(monkeypatch)
    assert intake.cmd_allow_caller(argparse.Namespace(name="bob")) == 0
    cs.verify(str(ring / "callers.json"), "callers.json")  # signed as it was written
    monkeypatch.setenv("COREFORGED_CALLER", "bob")
    assert server._caller() == "bob"
    assert intake.cmd_sign_control(argparse.Namespace()) == 0
    assert "Default caller: alice. Standing callers: bob." in capsys.readouterr().out
    assert intake.cmd_revoke_caller(argparse.Namespace(name="bob")) == 0
    assert server._caller() is None


def test_set_caller_moves_the_default(adopted, monkeypatch):
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # a person at a terminal types the caller's name
    server, _ = adopted
    _at_a_terminal(monkeypatch)
    assert intake.cmd_set_caller(argparse.Namespace(name="bob")) == 0
    monkeypatch.setenv("COREFORGED_CALLER", "bob")
    assert server._caller() == "bob"
    monkeypatch.setenv("COREFORGED_CALLER", "alice")
    assert server._caller() is None and "allow-caller alice" in server._no_principal()[1]


def test_an_edited_callers_file_names_no_one(adopted, monkeypatch):
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # a person at a terminal types the caller's name
    server, ring = adopted
    (ring / "callers.json").write_text(json.dumps({"default": "alice", "standing": ["bob"]}), encoding="utf-8")
    monkeypatch.setenv("COREFORGED_CALLER", "bob")
    assert server._caller() is None
    assert "callers.json was refused" in server._no_principal()[1]
    with pytest.raises(intake.IntakeError, match="has changed since it was signed"):  # never blessed by a writer
        _at_a_terminal(monkeypatch) or intake.cmd_allow_caller(argparse.Namespace(name="bob"))


# --- the dock's standing yes is signed ------------------------------------------------------------------

def _standing(path: Path, names: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    docked._write(str(path), names)


def test_the_first_run_holds_an_existing_standing_yes_and_never_signs_it(monkeypatch):
    # S-14k: his word, "Hold them for one yes", ends the first run's adoption of the standing yes (S-14i item 4).
    _ring()
    path = Path(docked._path(docked.STANDING_FILE))
    _standing(path, {"someproduct": {"since": "2026-11-01T00:00:00+00:00", "by": "menu"}})
    assert docked.STANDING_FILE not in cs.adopt_if_fresh(), "the first run signed a standing yes it found"
    assert docked.STANDING_FILE not in cs._load_registry()["sigs"]
    assert docked.read_standing_records() == ({}, "unreadable"), "a standing yes the first run found counted"


def test_a_standing_yes_written_by_the_menu_reads_back_and_an_edit_on_disk_is_refused(monkeypatch):
    _ring()
    cs.adopt_if_fresh([])
    path = Path(docked._path(docked.STANDING_FILE))
    _standing(path, {"someproduct": {"since": "2026-11-01T00:00:00+00:00", "by": "menu"}})  # the writer signs it
    cs.verify(str(path), docked.STANDING_FILE)
    assert docked.read_standing_records()[1] is None
    data = json.loads(path.read_text(encoding="ascii"))
    data[docked._form(str(path))[1]]["planted"] = {"since": "2026-11-01T00:00:00+00:00", "by": "menu"}
    path.write_text(json.dumps(data), encoding="ascii")  # an agent's own edit
    assert docked.read_standing_records() == ({}, "unreadable")  # no standing yes, so the agent is asked
    kept = docked._kept(str(path))  # and the next write by the menu never signs the planted entry: every product reads off
    assert "planted" not in kept and "someproduct" not in kept and all(record["by"] == "off" for record in kept.values())


import pytest

# --- S-34 (staged for his sitting) -------------------------------------------------------------------------------------
# This file pins on-demand docking: a claimed, installed product docks only when a task needs it. Every claim now counts, so
# a start docks it unless the buyer's switch turned it off. Each test here runs with every product's switch turned off
# (cfmcp_docked.read_off names them all), the setup these tests were written for, and its assertions are as they were.
@pytest.fixture(autouse=True)
def _every_product_switched_off(request, monkeypatch):
    if request.node.originalname in set():
        return
    from coreforged_mcp import cfmcp_docked, cfmcp_product_install
    monkeypatch.setattr(cfmcp_docked, "read_off", lambda wait=None: (
        {product.plugin for product in cfmcp_product_install._PRODUCTS.values()}, None))
