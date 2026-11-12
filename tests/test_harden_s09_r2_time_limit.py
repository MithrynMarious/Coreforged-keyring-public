"""PRODUCTHARDEN-285 S-09 round 2: the yes for another caller is given at a real terminal only, and can be given for
a set time (DEC-017).

New file; no existing test is touched. `keyring allow-caller <name> --for <duration>` makes a caller standing until a
time by the system clock, signed with the rest of callers.json. After it, the caller is refused again, with the fix
named. The clock is a seam the test moves (cfkr_server._now, cfkr_intake._now); nothing a launch or a file names moves
it. The signing key goes to the file fallback under the scratch home; no real key is minted.
"""
import argparse
import datetime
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

GRANTS = {"alice": ["k1"], "bob": ["k2"], "carol": ["k3"], "_default": []}
T0 = datetime.datetime(2026, 11, 1, 12, 0, tzinfo=datetime.timezone.utc)
HOUR = datetime.timedelta(hours=1)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def _file_backend(monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def world(monkeypatch):
    """A ring whose first run served alice, a person at the terminal, and one clock for the server and the CLI."""
    ring = Path(cs.user_keyring_dir())
    ring.mkdir(parents=True, exist_ok=True)
    (ring / "permissions.json").write_text(json.dumps(GRANTS), encoding="utf-8")
    monkeypatch.setenv("COREFORGED_CALLER", "alice")
    spec = importlib.util.spec_from_file_location("_s09_r2_server", PLUGIN / "cfkr_server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    assert "callers.json" in server.adopt_on_first_run()
    clock = Clock(T0)
    monkeypatch.setattr(server, "_now", clock)
    monkeypatch.setattr(intake, "_now", clock)
    monkeypatch.setattr(intake, "_require_terminal", lambda what: None)
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # a person at a terminal types the caller's name
    return server, ring, clock


def _allow(name, duration=None):
    return intake.cmd_allow_caller(argparse.Namespace(name=name, duration=duration))


def _as(monkeypatch, name):
    monkeypatch.setenv("COREFORGED_CALLER", name)


def test_a_caller_allowed_for_a_set_time_is_served_until_then_and_refused_after(world, monkeypatch):
    server, ring, clock = world
    assert _allow("bob", "8h") == 0
    doc = json.loads((ring / "callers.json").read_text(encoding="utf-8"))
    assert doc["until"]["bob"] == (T0 + 8 * HOUR).isoformat(timespec="seconds")
    cs.verify(str(ring / "callers.json"), "callers.json")  # the limit is signed with the rest of the file
    _as(monkeypatch, "bob")
    clock.now = T0 + 8 * HOUR - datetime.timedelta(seconds=1)
    assert server._caller() == "bob"
    clock.now = T0 + 8 * HOUR
    assert server._caller() is None
    code, message = server._no_principal()
    assert code == "caller_not_allowed"
    assert "'bob', whose standing yes ran out at 2026-11-01T20:00:00+00:00" in message
    assert "at a real terminal: coreforged-mcp keyring allow-caller bob [--for 8h]" in message
    assert "ran out" in server.keyring_authenticated_request(service="api", secret_name="k2")["error"]


def test_without_for_the_yes_has_no_limit_and_replaces_one(world, monkeypatch):
    server, ring, clock = world
    _allow("bob", "1h")
    _allow("bob")
    assert "bob" not in json.loads((ring / "callers.json").read_text(encoding="utf-8"))["until"]
    _as(monkeypatch, "bob")
    clock.now = T0 + 24 * 365 * HOUR
    assert server._caller() == "bob"


def test_sign_control_shows_each_standing_callers_time_left_or_no_limit(world, capsys, monkeypatch):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    _, _, clock = world
    _allow("bob", "8h")
    _allow("carol")
    clock.now = T0 + datetime.timedelta(minutes=30)
    capsys.readouterr()
    assert intake.cmd_sign_control(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "  bob: 7h 30m left, until 2026-11-01 20:00 UTC" in out and "  carol: no limit" in out
    clock.now = T0 + 9 * HOUR
    intake.cmd_sign_control(argparse.Namespace())
    assert "  bob: time ran out at 2026-11-01 20:00 UTC" in capsys.readouterr().out


def test_an_edited_time_limit_on_disk_is_refused(world, monkeypatch):
    server, ring, clock = world
    _allow("bob", "1h")
    path = ring / "callers.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["until"]["bob"] = (T0 + 24 * 3650 * HOUR).isoformat(timespec="seconds")
    path.write_text(json.dumps(doc), encoding="utf-8")  # an agent's own edit
    clock.now = T0 + 2 * HOUR
    _as(monkeypatch, "bob")
    assert server._caller() is None
    assert "callers.json was refused" in server._no_principal()[1]
    with pytest.raises(intake.IntakeError, match="has changed since it was signed"):  # nor does a writer bless it
        _allow("bob", "8h")


@pytest.mark.parametrize("command,args", [("cmd_allow_caller", {"name": "bob", "duration": "8h"}),
                                          ("cmd_revoke_caller", {"name": "bob"})])
def test_allow_for_and_revoke_still_need_a_real_terminal(world, monkeypatch, command, args):
    _, ring, _ = world
    _allow("bob", "1h")
    monkeypatch.undo()  # no seam: stdin under pytest is not a terminal
    before = (ring / "callers.json").read_bytes()
    with pytest.raises(intake.IntakeError, match="real terminal"):
        getattr(intake, command)(argparse.Namespace(**args))
    assert (ring / "callers.json").read_bytes() == before


@pytest.mark.parametrize("duration", ["", "0h", "8", "8x", "-1h", "1h 30m", "400d"])
def test_a_time_that_is_none_too_long_or_not_a_time_is_refused_and_nothing_is_written(world, duration):
    _, ring, _ = world
    before = (ring / "callers.json").read_bytes()
    with pytest.raises(intake.IntakeError, match="--for takes a time"):
        _allow("bob", duration)
    assert (ring / "callers.json").read_bytes() == before


def test_revoke_ends_a_time_limited_yes(world, monkeypatch):
    server, ring, _ = world
    _allow("bob", "8h")
    assert intake.cmd_revoke_caller(argparse.Namespace(name="bob")) == 0
    doc = json.loads((ring / "callers.json").read_text(encoding="utf-8"))
    assert "bob" not in doc["standing"] and "bob" not in doc["until"]
    _as(monkeypatch, "bob")
    assert server._caller() is None


def test_every_refusal_names_the_terminal_fix_and_no_question(world, monkeypatch):
    server, _, _ = world
    _as(monkeypatch, "bob")
    message = server._no_principal()[1]
    assert "run this yourself at a real terminal: coreforged-mcp keyring allow-caller bob [--for 8h]" in message
    assert not any(word in message.lower() for word in ("question", "client", "elicit", "menu"))


def test_no_per_run_yes_is_left_to_fill(world):
    server, _, _ = world
    assert not hasattr(server, "_YES_THIS_RUN")


def test_on_the_terminal_route_a_time_limit_serves_until_then_and_refuses_after(tmp_path, monkeypatch):
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # a person at a terminal types the caller's name
    from terminal_fixtures import first_run_done, home_of, project_of, run_cli
    home, project = home_of(tmp_path), project_of(tmp_path, "proj")
    first_run_done(home)
    assert run_cli(home, project, "init").returncode == 0
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True, exist_ok=True)
    (ring / "permissions.json").write_text(json.dumps({"bob": ["k2"], "_default": []}), encoding="utf-8")
    assert run_cli(home, project, "tools").returncode == 0  # the first run: the default caller is 'default'
    config_path = project / ".mcp.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["mcpServers"]["coreforged"].setdefault("env", {})["COREFORGED_CALLER"] = "bob"
    config_path.write_text(json.dumps(config), encoding="utf-8")

    monkeypatch.setenv("HOME", str(home))  # the person, at a terminal, on the same machine and home
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("COREFORGED_MASTER_KEY_BACKEND")  # the keystore the child used, under the scratch home
    monkeypatch.setattr(intake, "_require_terminal", lambda what: None)
    real = datetime.datetime.now(datetime.timezone.utc)
    monkeypatch.setattr(intake, "_now", lambda: real - 2 * HOUR)
    _allow("bob", "1h")  # by the system clock the child reads, that ran out an hour ago
    cs.verify(str(ring / "callers.json"), "callers.json")  # signed with the key the child minted
    ran = run_cli(home, project, "call", "keyring_authenticated_request",
                  json.dumps({"service": "api", "secret_name": "k2"}))
    said = ran.stdout + ran.stderr
    assert "ran out" in said and "coreforged-mcp keyring allow-caller bob [--for 8h]" in said, said

    monkeypatch.setattr(intake, "_now", lambda: real)
    _allow("bob", "1h")
    ran = run_cli(home, project, "call", "keyring_list_available")
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout)["agent"] == "bob"
