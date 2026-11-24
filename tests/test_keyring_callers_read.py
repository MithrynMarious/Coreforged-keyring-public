"""The command line reads the KeyRing's two caller files only after they check out against their signatures, and
sign-control says what is wrong before it says what a re-sign does.

INTENT (the callers' reads): code does read callers.json and caller_aliases.json at the command line (set-caller,
allow-caller, revoke-caller, and the grant on add, oauth and the Anthropic proxy intake) without checking them against
their signatures, so a file edited on disk steers the command, and putting its signed bytes back makes everything
verify; check expects (CipherWard's judgment of edfd924: probes p4, p5 and p11, the decoy, and mutant M3 of
`require_present`) that a signed file edited in place, or a map beside the code standing in for one that has gone, is
refused in the words every control file gets, before anyone is asked, and that `require_present` refuses a gone file
when the registry or the key can't speak for it; spec says DEC-144 ("Fix it in this round"): every command-line read of
either file verifies it first; a file that is there and unedited reads as before, and a ring that never wrote one starts
as before.

INTENT (sign-control's lead-in): code does say, when the list of removed keys is gone, only what a re-sign does
("Re-signing starts the list again, empty, ..."); check expects (tests/test_keyring_words_callers.py:190 at edfd924)
that same question; spec says DEC-145 ("Add the lead-in, no path"): "The KeyRing's list of removed keys is missing."
comes first, in sign-control's question only, with no path.

Every test runs under a scratch HOME with invented values only.
"""
import argparse
import json
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_control_signing as control_signing  # noqa: E402
import cfkr_intake as intake  # noqa: E402
from test_keyring_words_callers import (  # noqa: E402,F401  (the last round's fixtures and helpers, as they are)
    CHANGED, REGISTRY_CHANGED, SIGN, _file, _held, _keyring, _removed_k1, at_a_console, file_backend, home, newer, ring)
from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (autouse: stands in for the person `keyring remove` asks)

MISSING_REGISTRY = ("the KeyRing's control-file signatures are missing, so the files are refused. Re-sign them at a "
                    "terminal: " + SIGN)
MISSING_KEY = ("the KeyRing's control files are signed, but the signing key is missing, so they can't be checked and "
               "are refused. Re-sign them at a terminal: " + SIGN)
LEAD_IN = "The KeyRing's list of removed keys is missing."


def _signed_map(kr):
    """A caller map the KeyRing signed, and the bytes it signed."""
    path = kr / "caller_aliases.json"
    path.write_text(json.dumps({"aliases": {"Sparta": "sparta@agentmail.to"}}), encoding="utf-8")
    control_signing.resign(require_terminal=False)
    return path, path.read_bytes()


def _signed_callers(ring_dir, at_a_console, who="pmm"):
    """A ring whose callers.json is there and signed (set-caller wrote it). Returns the file and the prompts shown,
    emptied, so what a later command asks is all that is in it."""
    control_signing.resign(require_terminal=False)
    shown = at_a_console([who])
    assert intake.main(["set-caller", who]) == 0
    shown.clear()
    return _keyring(ring_dir) / "callers.json", shown


def _grant(newer_file, key):
    return ["add", key, "--from-file", str(newer_file), "--grant", "sparta"]


def _drop_line(kr, identity):
    path = kr / "control_sigs.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    del doc["sigs"][identity]
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


# --- 1. the caller map, read at the command line ---------------------------------------------------------------------------

def test_a_grant_refuses_a_caller_map_edited_after_it_was_signed_and_reads_it_once_it_is_put_back(
        file_backend, ring, newer, capsys, tmp_path):
    kr = _keyring(ring)
    aliases, signed_bytes = _signed_map(kr)
    aliases.write_text(json.dumps({"aliases": {"Sparta": "evil-seat"}}), encoding="utf-8")
    capsys.readouterr()
    assert intake.main(_grant(newer, "k5")) == 1
    assert capsys.readouterr().err == f"error: {CHANGED % 'caller_aliases.json'}\n"
    granted = (kr / "permissions.json").read_text(encoding="utf-8")
    assert "evil-seat" not in granted and "k5" not in granted, "nothing was granted"
    aliases.write_bytes(signed_bytes)  # the signed bytes, put back
    assert intake.main(_grant(_file(tmp_path, "six.txt", "dummy-value-6606"), "k6")) == 0
    assert "k6" in json.loads((kr / "permissions.json").read_text(encoding="utf-8"))["sparta@agentmail.to"]


def test_a_grant_refuses_a_map_beside_the_code_when_the_signed_one_has_gone(file_backend, ring, newer, capsys,
                                                                            monkeypatch, tmp_path):
    """The map is looked for in the buyer's folder, then beside the code. A map put beside the code is not the one that
    was signed, so it is checked, and refused."""
    kr = _keyring(ring)
    aliases, _ = _signed_map(kr)
    aliases.unlink()
    beside = tmp_path / "beside_the_code"
    beside.mkdir()
    (beside / "caller_aliases.json").write_text(json.dumps({"aliases": {"Sparta": "evil-seat"}}), encoding="utf-8")
    real = intake.resolve_path
    monkeypatch.setattr(intake, "resolve_path",
                        lambda name, folder: real(name, str(beside) if name == "caller_aliases.json" else folder))
    capsys.readouterr()
    assert intake.main(_grant(newer, "k5")) == 1
    assert capsys.readouterr().err == f"error: {CHANGED % 'caller_aliases.json'}\n"
    assert "evil-seat" not in (kr / "permissions.json").read_text(encoding="utf-8")


def test_set_caller_refuses_a_caller_map_edited_after_it_was_signed_before_it_asks(file_backend, ring, capsys,
                                                                                  at_a_console):
    kr = _keyring(ring)
    aliases, signed_bytes = _signed_map(kr)
    aliases.write_text(json.dumps({"aliases": {"alice": "evil-seat"}}), encoding="utf-8")
    shown = at_a_console(["alice"])
    capsys.readouterr()
    assert intake.main(["set-caller", "alice"]) == 1
    assert capsys.readouterr().err == f"error: {CHANGED % 'caller_aliases.json'}\n"
    assert shown == [] and not (kr / "callers.json").exists(), "refused before anyone was asked; no default was made"
    aliases.write_bytes(signed_bytes)  # the signed bytes, put back
    assert intake.main(["set-caller", "alice"]) == 0
    assert json.loads((kr / "callers.json").read_text(encoding="utf-8"))["default"] == "alice"


# --- 2. the callers file, read at the command line -------------------------------------------------------------------------

def test_revoke_caller_refuses_a_callers_file_edited_after_it_was_signed_and_revokes_once_it_is_put_back(
        file_backend, ring, capsys, at_a_console):
    control_signing.resign(require_terminal=False)
    shown = at_a_console(["bob"])
    assert intake.main(["allow-caller", "bob"]) == 0
    callers = _keyring(ring) / "callers.json"
    signed_bytes = callers.read_bytes()
    callers.write_text(json.dumps({"default": "default", "standing": [], "until": {}}), encoding="utf-8")  # bob dropped
    edited = callers.read_bytes()
    shown.clear()
    capsys.readouterr()
    assert intake.main(["revoke-caller", "bob"]) == 1
    assert capsys.readouterr().err == f"error: {CHANGED % 'callers.json'}\n", "never 'not a standing caller'"
    assert shown == [] and callers.read_bytes() == edited
    callers.write_bytes(signed_bytes)  # the signed bytes, put back
    at_a_console(["bob"])
    assert intake.main(["revoke-caller", "bob"]) == 0
    assert "'bob' is no longer a standing caller." in capsys.readouterr().out


@pytest.mark.parametrize("command", ["set-caller", "allow-caller", "revoke-caller"])
def test_every_caller_command_refuses_a_callers_file_edited_after_it_was_signed_before_it_asks(
        file_backend, ring, capsys, at_a_console, command):
    callers, shown = _signed_callers(ring, at_a_console)
    callers.write_text(json.dumps({"default": "evil-seat", "standing": ["evil-seat"], "until": {}}), encoding="utf-8")
    edited = callers.read_bytes()
    capsys.readouterr()
    at_a_console(["bob"])
    assert intake.main([command, "bob"]) == 1
    assert capsys.readouterr().err == f"error: {CHANGED % 'callers.json'}\n"
    assert shown == [] and callers.read_bytes() == edited, "refused before anyone was asked, and nothing was written"


# --- 3. a file that is there and unedited, and a ring that never wrote one, read as before --------------------------------

def test_a_ring_the_keyring_never_signed_reads_both_caller_files_as_before(file_backend, ring, newer, capsys,
                                                                          at_a_console):
    kr = _keyring(ring)
    assert control_signing.require_whole() is None, "nothing signed yet"
    (kr / "caller_aliases.json").write_text(json.dumps({"aliases": {"Sparta": "sparta@agentmail.to"}}),
                                            encoding="utf-8")
    (kr / "callers.json").write_text(json.dumps({"default": "pmm", "standing": ["bob"], "until": {}}), encoding="utf-8")
    assert intake.main(_grant(newer, "k5")) == 0
    assert "k5" in json.loads((kr / "permissions.json").read_text(encoding="utf-8"))["sparta@agentmail.to"]
    at_a_console(["bob"])
    assert intake.main(["revoke-caller", "bob"]) == 0
    assert "'bob' is no longer a standing caller." in capsys.readouterr().out


# --- 4. require_present, where the signatures can't speak for a file that has gone ---------------------------------------

@pytest.mark.parametrize("state, said", [("the registry deleted", MISSING_REGISTRY),
                                         ("the registry broken", REGISTRY_CHANGED),
                                         ("its line dropped from the registry", REGISTRY_CHANGED),
                                         ("the signing key deleted", MISSING_KEY)])
@pytest.mark.parametrize("identity", ["callers.json", "caller_aliases.json"])
def test_a_control_file_that_has_gone_is_refused_when_the_signatures_cant_speak_for_it(
        file_backend, ring, capsys, at_a_console, identity, state, said):
    """Probed at `require_present` itself. Made to swallow `require_whole`'s refusal, it returns, and the file that
    has gone reads as absent: the built-in default caller, or no caller map."""
    kr = _keyring(ring)
    if identity == "callers.json":
        gone, _ = _signed_callers(ring, at_a_console)
    else:
        gone, _ = _signed_map(kr)
    gone.unlink()
    if state == "the registry deleted":
        (kr / "control_sigs.json").unlink()
    elif state == "the registry broken":
        (kr / "control_sigs.json").write_text("{ not json", encoding="utf-8")
    elif state == "its line dropped from the registry":
        _drop_line(kr, identity)
    else:
        (kr / ".control_sign_key").unlink()
    with pytest.raises(control_signing.ControlFileRefused) as stop:
        control_signing.require_present(str(gone), identity)
    assert str(stop.value) == said


def test_a_control_file_that_was_never_written_or_is_still_there_is_not_refused(file_backend, ring, at_a_console):
    callers = _keyring(ring) / "callers.json"
    assert control_signing.require_whole() is None
    control_signing.require_present(str(callers), "callers.json")  # before the KeyRing signs anything
    control_signing.resign(require_terminal=False)
    control_signing.require_present(str(callers), "callers.json")  # signatures whole, and they don't name it
    at_a_console(["pmm"])
    assert intake.main(["set-caller", "pmm"]) == 0
    control_signing.require_present(str(callers), "callers.json")  # there
    callers.unlink()
    with pytest.raises(control_signing.ControlFileRefused) as stop:
        control_signing.require_present(str(callers), "callers.json")  # named by the registry, and gone
    assert str(stop.value) == CHANGED % "callers.json"


@pytest.mark.parametrize("how, said", [("its line dropped from the registry", REGISTRY_CHANGED),
                                       ("the registry deleted", MISSING_REGISTRY)])
@pytest.mark.parametrize("which", ["callers.json", "caller_aliases.json"])
def test_the_command_line_refuses_a_gone_caller_file_when_the_signatures_cant_say_it_was_never_there(
        file_backend, ring, newer, capsys, at_a_console, which, how, said):
    kr = _keyring(ring)
    if which == "callers.json":
        gone, _ = _signed_callers(ring, at_a_console)
        command = ["allow-caller", "bob"]
    else:
        gone, _ = _signed_map(kr)
        command = ["set-caller", "bob"]
    gone.unlink()
    if how == "the registry deleted":
        (kr / "control_sigs.json").unlink()
    else:
        _drop_line(kr, which)
    shown = at_a_console(["bob"])
    shown.clear()
    capsys.readouterr()
    assert intake.main(command) == 1
    assert capsys.readouterr().err == f"error: {said}\n"
    assert shown == [] and not gone.exists(), "refused before anyone was asked, and nothing was written"


# --- 5. sign-control's lead-in ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["the list deleted", "the list deleted and its line dropped",
                                 "the list and the registry deleted"])
def test_sign_controls_question_says_the_list_is_missing_before_it_says_what_a_re_sign_does(
        file_backend, ring, capsys, at_a_console, how):
    _removed_k1(ring, capsys)
    (_keyring(ring) / "held_names.json").unlink()
    if how == "the list deleted and its line dropped":
        _drop_line(_keyring(ring), "held_names.json")
    elif how == "the list and the registry deleted":
        (_keyring(ring) / "control_sigs.json").unlink()
    shown = at_a_console(["sign"])
    assert intake.cmd_sign_control(argparse.Namespace()) == 0
    assert shown == [
        "Signing makes the KeyRing trust its control files exactly as they are now, whatever changed them. "
        "The KeyRing's list of removed keys is missing. Re-signing starts the list again, empty, so any key removed "
        "earlier can then be added back without the KeyRing asking you. Sign only right after a change you made "
        "yourself. To sign them, type sign and press Enter. To stop, press Enter alone: "]


def test_the_lead_in_is_sign_controls_alone_so_the_lists_own_refusals_say_it_once(file_backend, ring, newer, capsys):
    """The lead-in is not in the sentence the list's refusals share, which already say the list is missing."""
    assert LEAD_IN not in _held().STARTS_EMPTY
    _removed_k1(ring, capsys)
    (_keyring(ring) / "held_names.json").unlink()
    assert intake.main(_grant(newer, "k5")) == 1
    refusal = capsys.readouterr().err
    assert refusal.count("is missing") == 1 and LEAD_IN not in refusal
