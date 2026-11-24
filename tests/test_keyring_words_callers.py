"""The gateway's last KeyRing round: the approved words, the registry's own refusal, sign-control's question, and the
caller files' check.

INTENT (the words): code does say of a re-sign "so a key removed before can then be added back", stop the remove steps at
the re-sign, refuse a changed registry in the words every control file gets ("If you meant to change it"), and say "a
service KeyRing knows"; check expects (tests/test_keyring_gates_final.py and tests/test_keyring_gates_last.py at 3f93277,
the pins on those words) the same; spec says DEC-140 (the Magistrate, 2026-11-11, "All leans, plus sign-control's line"):
Harbinger's five rows on his-read-keyring-gates-final.md, whole, and CipherWard's option (ii), a question at sign-control
that says a missing list starts again empty.

INTENT (the caller files): code does read a missing callers.json as the built-in default caller and a missing
caller_aliases.json as no map, whether or not the KeyRing signed them; check expects (CipherWard's second MEDIUM against
3f93277) that deleting either one after it was signed is refused; spec says DEC-141 ("Fix it in this round"): a file the
registry names, and that is gone, is refused; a ring that never wrote the file starts as it does today.

Every test runs under a scratch HOME with invented values only.
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_control_signing as control_signing  # noqa: E402
import cfkr_hostbind_cli as hostbind  # noqa: E402
import cfkr_intake as intake  # noqa: E402
from test_keyring_gates_last import (  # noqa: E402,F401  (the last round's fixtures, as they are)
    _file, _held, at_a_console, file_backend, home, newer, ring, signed)

SIGN = "coreforged-mcp keyring sign-control"
STARTS_EMPTY = ("Re-signing starts the list again, empty, so any key removed earlier can then be added back without the "
                "KeyRing asking you.")
AGAIN = ("After you re-sign, run the remove command again so the list records it:\n"
         "    coreforged-mcp keyring remove %s")
REGISTRY_CHANGED = ("the file that holds the KeyRing's control-file signatures (control_sigs.json) has changed since it was "
                    "signed, so the KeyRing refuses all its control files. Re-signing accepts them as they are now, and if "
                    "the list of removed keys is gone, it starts again, empty, so any key removed earlier can then be added "
                    "back without the KeyRing asking you. If you didn't change it, close your AI apps first. Then run this "
                    "yourself at a terminal:\n    " + SIGN)
MISSING = ("the KeyRing's list of removed keys (%s) is missing, so it can't tell which keys were removed. " + STARTS_EMPTY
           + " If you didn't delete it, close your AI apps first. Then run this yourself at a terminal:\n    " + SIGN)
UNCHECKED = ("the KeyRing's list of removed keys (%s) is missing, and the KeyRing's signatures can't be checked, so it "
             "can't tell which keys were removed. " + STARTS_EMPTY
             + " If you didn't delete it, close your AI apps first. Then run this yourself at a terminal:\n    " + SIGN)
CHANGED = ("'%s' has changed since it was signed, so the KeyRing refuses to use it. If you meant to change it, re-sign it "
           "at a terminal: " + SIGN)
SIGN_QUESTION = ("Signing makes the KeyRing trust its control files exactly as they are now, whatever changed them. %sSign "
                 "only right after a change you made yourself. To sign them, type sign and press Enter. To stop, press "
                 "Enter alone: ")


def _keyring(home_dir):
    return home_dir / ".coreforged" / "keyring"


def _removed_k1(home_dir, capsys):
    """The KeyRing's signing is set up, k1 is off the ring, and the list holds its name."""
    control_signing.resign(require_terminal=False)
    assert intake.main(["remove", "k1"]) == 0
    assert (_keyring(home_dir) / "held_names.json").exists()
    capsys.readouterr()


def _add_k1(newer_file):
    return ["add", "k1", "--from-file", str(newer_file), "--grant", "sparta"]


def _drop_the_lists_line(home_dir):
    path = _keyring(home_dir) / "control_sigs.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    del doc["sigs"]["held_names.json"]
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


# --- 1. row 11's clause, the registry's own refusal, and the list reader's third state ----------------------------------

def test_a_missing_list_says_any_key_removed_earlier_can_be_added_back(file_backend, ring, newer, capsys):
    _removed_k1(ring, capsys)
    record = _keyring(ring) / "held_names.json"
    record.unlink()
    assert intake.main(_add_k1(newer)) == 1
    assert capsys.readouterr().err == f"error: {MISSING % record}\n"


def test_the_registrys_refusal_names_the_file_by_what_it_holds_and_says_what_a_re_sign_does(file_backend, ring, newer,
                                                                                            capsys):
    """DEC-136's own case: the list's line dropped from the registry, and the list deleted."""
    _removed_k1(ring, capsys)
    _drop_the_lists_line(ring)
    (_keyring(ring) / "held_names.json").unlink()
    assert intake.main(_add_k1(newer)) == 1
    assert capsys.readouterr().err == f"error: {REGISTRY_CHANGED}\n"


@pytest.mark.parametrize("door", ["verify", "require_whole", "record_write"])
def test_every_place_that_refuses_the_registry_says_it_in_the_same_words(file_backend, ring, door):
    control_signing.resign(require_terminal=False)
    (_keyring(ring) / "control_sigs.json").write_text("{ not json", encoding="utf-8")
    perms = str(_keyring(ring) / "permissions.json")
    call = {"verify": lambda: control_signing.verify(perms, "permissions.json"),
            "require_whole": control_signing.require_whole,
            "record_write": lambda: control_signing.record_write(perms, b"{}")}[door]
    with pytest.raises(control_signing.ControlFileRefused) as stop:
        call()
    assert str(stop.value) == REGISTRY_CHANGED


@pytest.mark.parametrize("gone", ["the registry", "the signing key"])
def test_the_list_reader_says_the_signatures_cant_be_checked(file_backend, ring, capsys, gone):
    """Probed at the list's reader: with the registry or the key gone and no list, it must refuse. Made a no-op,
    `require_whole` leaves the reader returning an empty list, which reads as a ring that never lost a key."""
    _removed_k1(ring, capsys)
    record = _keyring(ring) / "held_names.json"
    record.unlink()
    lost = _keyring(ring) / ("control_sigs.json" if gone == "the registry" else ".control_sign_key")
    assert lost.exists(), f"{gone} is where the test looks for it"
    lost.unlink()
    with pytest.raises(_held().HeldNamesRefused) as stop:
        _held().removed()
    assert str(stop.value) == UNCHECKED % record


# --- 2. F3: the steps end with the remove command run again, after the re-sign -------------------------------------------

def test_a_removal_that_finds_the_list_missing_warns_and_ends_with_the_remove_again_steps(file_backend, ring, newer,
                                                                                         capsys, tmp_path):
    assert intake.main(["add", "k2", "--from-file", str(_file(tmp_path, "two.txt", "old-dummy-value-7701")),
                        "--grant", "sparta"]) == 0
    _removed_k1(ring, capsys)
    record = _keyring(ring) / "held_names.json"
    record.unlink()
    assert intake.main(["remove", "k2"]) == 0
    assert ("warning: 'k2' is removed. If it is ever added back, the KeyRing won't ask you first, because "
            + MISSING % record + "\n" + AGAIN % "k2" + "\n") in capsys.readouterr().err


def test_a_repeat_remove_with_the_list_missing_opens_with_the_lists_state_and_ends_with_the_steps(file_backend, ring,
                                                                                                 capsys):
    _removed_k1(ring, capsys)
    record = _keyring(ring) / "held_names.json"
    record.unlink()
    assert intake.main(["remove", "k1"]) == 1
    assert capsys.readouterr().err == ("error: 'k1' was already removed, but the KeyRing's list of removed keys can't be "
                                       "updated yet: " + MISSING % record + "\n" + AGAIN % "k1" + "\n")


def test_running_the_remove_again_after_the_re_sign_records_the_name(file_backend, ring, newer, capsys):
    """The steps are true: after the re-sign the list is empty, and the second remove writes the name onto it."""
    _removed_k1(ring, capsys)
    (_keyring(ring) / "held_names.json").unlink()
    assert intake.main(["remove", "k1"]) == 1
    control_signing.resign(require_terminal=False)
    assert _held().removed() == frozenset()
    capsys.readouterr()
    assert intake.main(["remove", "k1"]) == 0
    assert _held().removed() == frozenset({"k1"})
    assert intake.main(_add_k1(newer)) == 1, "the name is held again: putting it back needs a terminal"


# --- 3. row 2: "a service the KeyRing knows" ----------------------------------------------------------------------------

def test_the_clear_prompt_says_a_service_the_keyring_knows(signed, at_a_console):
    shown = at_a_console(["bound-tok"])
    assert hostbind.main(["--manifest", str(signed), "unbind", "bound-tok"]) == 0
    assert shown == [
        "This clears the hosts 'bound-tok' is bound to. A custom key is then refused for every host until you bind one "
        "again; a key for a service the KeyRing knows goes only to that service's own host. To go on, type the key's "
        "name, bound-tok, and press Enter. To stop, press Enter alone: "]


# --- 4. CipherWard's (ii): sign-control says a missing list starts again empty, before it asks ----------------------------

@pytest.mark.parametrize("how", ["the list deleted", "the list deleted and its line dropped",
                                 "the list and the registry deleted"])
def test_sign_controls_question_says_a_missing_list_starts_again_empty(file_backend, ring, capsys, at_a_console, how):
    _removed_k1(ring, capsys)
    (_keyring(ring) / "held_names.json").unlink()
    if how == "the list deleted and its line dropped":
        _drop_the_lists_line(ring)
    elif how == "the list and the registry deleted":
        (_keyring(ring) / "control_sigs.json").unlink()
    shown = at_a_console(["sign"])
    assert intake.cmd_sign_control(argparse.Namespace()) == 0
    assert shown == [SIGN_QUESTION % ("The KeyRing's list of removed keys is missing. " + STARTS_EMPTY + " ")], (
        "the lead-in, then the sentence, come before the ask")
    assert shown[0].index(STARTS_EMPTY) < shown[0].index("To sign them"), "and it is true:"
    assert _held().removed() == frozenset(), "the list started again, empty"


def test_sign_controls_question_is_unchanged_for_a_ring_that_never_lost_a_key_and_while_the_list_is_there(
        file_backend, ring, capsys, at_a_console):
    control_signing.resign(require_terminal=False)  # no list: nothing was removed
    shown = at_a_console(["sign", "sign"])
    assert intake.cmd_sign_control(argparse.Namespace()) == 0
    assert intake.main(["remove", "k1"]) == 0  # now there is a list
    assert intake.cmd_sign_control(argparse.Namespace()) == 0
    assert shown == [SIGN_QUESTION % ""] * 2


# --- 5. DEC-141: the caller files, at the server's doors ---------------------------------------------------------------

GRANTS = {"alice": ["k1"], "bob": ["k2"], "_default": []}


def _server(name):
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "cfkr_server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    return server


def _ring_with_grants(with_aliases=True):
    ring_dir = Path(control_signing.user_keyring_dir())
    ring_dir.mkdir(parents=True, exist_ok=True)
    (ring_dir / "permissions.json").write_text(json.dumps(GRANTS), encoding="utf-8")
    if with_aliases:
        (ring_dir / "caller_aliases.json").write_text(json.dumps({"aliases": {"DAM": "analytics-seat"}}),
                                                      encoding="utf-8")
    return ring_dir


@pytest.fixture
def adopted(home, file_backend, monkeypatch, capsys):
    """A ring whose first run served alice, with a caller map: both files are signed, and the default caller is alice."""
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    ring_dir = _ring_with_grants()
    monkeypatch.setenv("COREFORGED_CALLER", "alice")
    server = _server("_words_callers_server")
    signed_files = server.adopt_on_first_run()
    assert "callers.json" in signed_files and "caller_aliases.json" in signed_files
    capsys.readouterr()
    return server, ring_dir


def test_a_callers_file_that_has_gone_is_refused_never_read_as_the_built_in_default(adopted):
    server, ring_dir = adopted
    assert server.signed_callers()["default"] == "alice"
    (ring_dir / "callers.json").unlink()
    assert server.signed_callers() == {"default": None, "standing": [], "until": {}}
    assert server._caller() is None
    assert "callers.json was refused" in server._no_principal()[1]
    control_signing.resign(require_terminal=False)  # the way back signs what is there: no file, the built-in default
    assert server.signed_callers() == {"default": "default", "standing": [], "until": {}}


def test_a_caller_map_that_has_gone_is_refused_by_the_door_every_product_uses(adopted):
    server, ring_dir = adopted
    assert server.principal_for("DAM") == "analytics-seat"
    (ring_dir / "caller_aliases.json").unlink()
    with pytest.raises(control_signing.ControlFileRefused) as stop:
        server.principal_for("DAM")
    assert str(stop.value) == CHANGED % "caller_aliases.json"
    control_signing.resign(require_terminal=False)
    assert server.principal_for("DAM") == "DAM", "signed as it is now: no map"


def test_a_ring_that_never_wrote_either_file_starts_as_it_does_today(home, file_backend, monkeypatch, capsys):
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    _ring_with_grants(with_aliases=False)
    server = _server("_words_callers_server_fresh")
    signed_files = server.adopt_on_first_run()
    assert "callers.json" not in signed_files and "caller_aliases.json" not in signed_files
    assert server.signed_callers() == {"default": "default", "standing": [], "until": {}}
    assert server.principal_for("DAM") == "DAM"


# --- 6. DEC-141: the same check at the command line's readers ---------------------------------------------------------------

def test_a_caller_command_refuses_a_caller_file_that_has_gone_before_it_asks(file_backend, ring, capsys, at_a_console):
    control_signing.resign(require_terminal=False)
    shown = at_a_console(["pmm"])
    assert intake.main(["set-caller", "pmm"]) == 0
    callers = _keyring(ring) / "callers.json"
    assert callers.exists()
    callers.unlink()
    capsys.readouterr()
    shown.clear()
    at_a_console(["bob"])
    assert intake.main(["allow-caller", "bob"]) == 1
    assert capsys.readouterr().err == f"error: {CHANGED % 'callers.json'}\n"
    assert shown == [] and not callers.exists(), "refused before anyone was asked, and nothing was written"
    control_signing.resign(require_terminal=False)
    at_a_console(["bob"])
    assert intake.main(["allow-caller", "bob"]) == 0, "after the re-sign the command goes through"


def test_a_ring_that_never_wrote_a_callers_file_lets_the_caller_commands_make_one(file_backend, ring, at_a_console):
    control_signing.resign(require_terminal=False)
    at_a_console(["bob"])
    assert not (_keyring(ring) / "callers.json").exists()
    assert intake.main(["allow-caller", "bob"]) == 0
    assert (_keyring(ring) / "callers.json").exists()


def test_a_grant_refuses_a_caller_map_that_has_gone(file_backend, ring, newer, capsys):
    aliases = _keyring(ring) / "caller_aliases.json"
    aliases.write_text(json.dumps({"aliases": {"Sparta": "sparta@agentmail.to"}}), encoding="utf-8")
    control_signing.resign(require_terminal=False)
    aliases.unlink()
    capsys.readouterr()
    assert intake.main(["add", "k5", "--from-file", str(newer), "--grant", "sparta"]) == 1
    assert capsys.readouterr().err == f"error: {CHANGED % 'caller_aliases.json'}\n"

from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (autouse: stands in for the person `keyring remove` asks)
