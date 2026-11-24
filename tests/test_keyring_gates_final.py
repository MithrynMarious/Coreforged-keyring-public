"""The KeyRing's final gateway round: the list of removed keys can't be made to read as empty by an edit of files, the
caller commands ask for their typed answer themselves, and the approved words are in.

INTENT (the list): code does read a missing list of removed keys as "no key was ever removed" whenever the signature
registry doesn't name it; check expects (the probe that found it) that deleting the list's line from the registry
and the list itself leaves `keyring add NAME` of a removed name refused at a non-terminal; spec says an agent with file
access must not be able to forget a removed name, by deleting or editing the list, its line in the registry, or the
registry. The registry now carries an HMAC, a missing registry or key is refused for an absent list, and where an OS
keystore exists a seal kept there tells a registry whose mac was taken off from one that never had it.

INTENT (the caller commands): code does ask the typed answer in `run_set_caller`, `run_allow_caller` and
`run_revoke_caller` only; check expects `cmd_*` called directly to ask too; spec says no entry point
may skip it, and a person is asked once.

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
import cfkr_hostbind_cli as hostbind  # noqa: E402
import cfkr_intake as intake  # noqa: E402
from test_keyring_gates_last import (  # noqa: E402,F401  (the last round's fixtures, as they are)
    NO_ANSWER, NOT_A_TERMINAL, OLD, _file, _held, at_a_console, file_backend, home, newer, ring, signed)

REGISTRY_CHANGED = ("the file that holds the KeyRing's control-file signatures (control_sigs.json) has changed since it was "
                    "signed, so the KeyRing refuses all its control files. Re-signing accepts them as they are now, and if "
                    "the list of removed keys is gone, it starts again, empty, so any key removed earlier can then be added "
                    "back without the KeyRing asking you. If you didn't change it, close your AI apps first. Then run this "
                    "yourself at a terminal:")


def _keyring(home):
    return home / ".coreforged" / "keyring"


def _add_k1(newer):
    return ["add", "k1", "--from-file", str(newer), "--grant", "sparta"]


def _registry(home):
    return json.loads((_keyring(home) / "control_sigs.json").read_text(encoding="utf-8"))


def _put_registry(home, doc):
    text = doc if isinstance(doc, str) else json.dumps(doc, indent=2)
    (_keyring(home) / "control_sigs.json").write_text(text, encoding="utf-8")


def _held_k1(home, newer, capsys):
    """The ring has removed k1 with the KeyRing's signing set up, and the hold holds: putting it back is refused."""
    control_signing.resign(require_terminal=False)
    assert intake.main(["remove", "k1"]) == 0
    assert intake.main(_add_k1(newer)) == 1, "the hold holds"
    assert (_keyring(home) / "held_names.json").exists()
    capsys.readouterr()


class FakeKeystore:
    """An OS keystore a file edit can't reach: the signing key and the registry's seal live here, not beside the store."""

    def __init__(self):
        self.items = {}

    def get(self, name):
        return self.items.get(name)

    def set(self, name, value):
        self.items[name] = value

    def delete(self, name):
        self.items.pop(name, None)


# --- 1. the list of removed keys can't be forgotten by an edit of files -----------------------------------------------------

def test_dropping_the_lists_line_from_the_registry_and_deleting_the_list_is_refused(file_backend, ring, newer, capsys):
    """The probe that found the hole: it put a removed key back with no terminal."""
    _held_k1(ring, newer, capsys)
    doc = _registry(ring)
    del doc["sigs"]["held_names.json"]
    _put_registry(ring, doc)
    (_keyring(ring) / "held_names.json").unlink()
    assert intake.main(_add_k1(newer)) == 1, "the list forgot k1"
    assert capsys.readouterr().err == f"error: {REGISTRY_CHANGED}\n    coreforged-mcp keyring sign-control\n"


@pytest.mark.parametrize("edit", ["emptied", "not json", "no marker", "another line dropped", "deleted"])
def test_an_edit_of_the_registry_and_no_list_is_refused(file_backend, ring, newer, capsys, edit):
    _held_k1(ring, newer, capsys)
    registry = _keyring(ring) / "control_sigs.json"
    if edit == "emptied":
        _put_registry(ring, {})
    elif edit == "not json":
        _put_registry(ring, "{ not json")
    elif edit == "no marker":
        doc = _registry(ring)
        del doc["__coreforged_control_sigs__"]
        _put_registry(ring, doc)
    elif edit == "another line dropped":
        doc = _registry(ring)
        del doc["sigs"]["permissions.json"]
        del doc["sigs"]["held_names.json"]
        _put_registry(ring, doc)
    else:
        registry.unlink()
    (_keyring(ring) / "held_names.json").unlink()
    assert intake.main(_add_k1(newer)) == 1, f"the list forgot k1 ({edit})"
    err = capsys.readouterr().err
    assert (REGISTRY_CHANGED in err) if edit != "deleted" else ("the KeyRing's signatures can't be checked" in err)
    assert "coreforged-mcp keyring sign-control" in err


def test_editing_the_list_is_still_refused(file_backend, ring, newer, capsys):
    _held_k1(ring, newer, capsys)
    (_keyring(ring) / "held_names.json").write_text(json.dumps({"removed": []}), encoding="utf-8")
    assert intake.main(_add_k1(newer)) == 1
    assert "'held_names.json' has changed since it was signed" in capsys.readouterr().err


def test_a_registry_with_its_mac_taken_off_is_refused_where_the_keystore_holds_the_seal(file_backend, ring, newer,
                                                                                         monkeypatch, capsys):
    """Taking off the mac too is what a file edit can still do; the seal is in the keystore, which it can't reach."""
    store = FakeKeystore()
    monkeypatch.setattr(control_signing, "get_master_key_store", lambda: store)
    _held_k1(ring, newer, capsys)
    assert control_signing.SEAL_ACCOUNT in store.items, "the first registry the KeyRing wrote sealed it"
    doc = _registry(ring)
    del doc["mac"]
    del doc["sigs"]["held_names.json"]
    _put_registry(ring, doc)
    (_keyring(ring) / "held_names.json").unlink()
    assert intake.main(_add_k1(newer)) == 1, "the list forgot k1"
    assert REGISTRY_CHANGED in capsys.readouterr().err


def test_a_ring_from_before_the_mac_starts_with_no_new_step_and_is_sealed_by_its_first_write(file_backend, ring, newer,
                                                                                              monkeypatch, capsys,
                                                                                              tmp_path):
    """A 1.5.2 ring: a registry with no mac, no list, no seal. It reads as it did, and is refused nothing."""
    store = FakeKeystore()
    monkeypatch.setattr(control_signing, "get_master_key_store", lambda: store)
    control_signing.resign(require_terminal=False)
    doc = _registry(ring)
    del doc["mac"]
    _put_registry(ring, doc)
    store.items.pop(control_signing.SEAL_ACCOUNT, None)  # as the ring was before the seal existed
    assert "mac" not in _registry(ring) and _held().removed() == frozenset(), "a ring that never lost a key: no list"
    assert intake.main(["add", "k2", "--from-file", str(_file(tmp_path, "two.txt", OLD)), "--grant", "sparta"]) == 0
    assert "mac" in _registry(ring) and control_signing.SEAL_ACCOUNT in store.items, "its first write sealed it"
    assert intake.main(["remove", "k2"]) == 0
    doc = _registry(ring)
    del doc["mac"]
    del doc["sigs"]["held_names.json"]
    _put_registry(ring, doc)
    (_keyring(ring) / "held_names.json").unlink()
    capsys.readouterr()
    assert intake.main(["add", "k2", "--from-file", str(_file(tmp_path, "three.txt", OLD)), "--grant", "sparta"]) == 1
    assert REGISTRY_CHANGED in capsys.readouterr().err


def test_a_whole_registry_and_no_list_reads_as_a_ring_that_never_lost_a_key(file_backend, ring, newer, capsys):
    control_signing.resign(require_terminal=False)
    assert _held().removed() == frozenset() and not (_keyring(ring) / "held_names.json").exists()
    assert intake.main(["add", "k3", "--from-file", str(newer), "--grant", "sparta"]) == 0, "a new name needs no terminal"


# --- 2. a missing list: no message tells the buyer to run the same command again ----------------------------------------------

MISSING = ("the KeyRing's list of removed keys (%s) is missing, so it can't tell which keys were removed. Re-signing "
           "starts the list again, empty, so any key removed earlier can then be added back without the KeyRing asking "
           "you. If you didn't delete it, close your AI apps first. Then run this yourself at a terminal:\n"
           "    coreforged-mcp keyring sign-control")


def test_a_repeat_remove_with_the_list_missing_gives_the_re_sign_steps(file_backend, ring, newer, capsys):
    _held_k1(ring, newer, capsys)
    record = _keyring(ring) / "held_names.json"
    record.unlink()
    assert intake.main(["remove", "k1"]) == 1
    err = capsys.readouterr().err
    assert err == ("error: 'k1' was already removed, but the KeyRing's list of removed keys can't be updated yet: "
                   f"{MISSING % record}\nAfter you re-sign, run the remove command again so the list records it:\n"
                   "    coreforged-mcp keyring remove k1\n")
    assert "run the same command again" not in err


def test_a_removal_that_finds_the_list_missing_warns_with_the_re_sign_steps(file_backend, ring, newer, capsys, tmp_path):
    assert intake.main(["add", "k2", "--from-file", str(_file(tmp_path, "two.txt", OLD)), "--grant", "sparta"]) == 0
    _held_k1(ring, newer, capsys)
    record = _keyring(ring) / "held_names.json"
    record.unlink()
    assert intake.main(["remove", "k2"]) == 0, "the removal itself goes through"
    err = capsys.readouterr().err
    assert ("warning: 'k2' is removed. If it is ever added back, the KeyRing won't ask you first, because "
            + MISSING % record + "\nAfter you re-sign, run the remove command again so the list records it:\n"
            "    coreforged-mcp keyring remove k2\n") in err
    assert "run the same command again" not in err


# --- 3. a denial line alone does not arm a repeat remove ----------------------------------------------------

def test_a_denial_line_in_the_ledger_does_not_arm_a_repeat_remove(ring, capsys):
    with open(intake._ledger_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps({"status": "denied", "agent": "intake", "secret": "k-typo", "via": "cli"}) + "\n")
    capsys.readouterr()
    assert intake.main(["remove", "k-typo"]) == 1
    assert "'k-typo' is not on the KeyRing; nothing was removed." in capsys.readouterr().err
    assert _held().removed() == frozenset() and not (_keyring(ring) / "held_names.json").exists()


# --- 4. the caller commands ask for the typed answer themselves --------------------------------------------

DIRECT = [("cmd_set_caller", argparse.Namespace(name="pmm")),
          ("cmd_allow_caller", argparse.Namespace(name="pmm", duration=None)),
          ("cmd_revoke_caller", argparse.Namespace(name="pmm"))]


@pytest.mark.parametrize("command,args", DIRECT, ids=[d[0] for d in DIRECT])
def test_a_caller_command_called_directly_asks_for_the_callers_name(home, at_a_console, command, args):
    shown = at_a_console([None])
    with pytest.raises(intake.IntakeError) as stop:
        getattr(intake, command)(args)
    assert str(stop.value).startswith(NO_ANSWER + "nothing was changed.") and len(shown) == 1
    assert not (_keyring(home) / "callers.json").exists()


@pytest.mark.parametrize("argv", [["set-caller", "pmm"], ["allow-caller", "pmm"], ["revoke-caller", "pmm"]])
def test_a_person_is_asked_once_through_the_command_line(home, at_a_console, argv):
    shown = at_a_console(["pmm", "pmm"])
    assert intake.main(argv) == 0
    assert len(shown) == 1, "asked before the lock, and not again in the command"


# --- 5. the approved words ------------------------------------------------------------------------

def test_the_bind_prompt_says_to_bind_only_to_hosts_you_trust(signed, monkeypatch, at_a_console):
    shown = at_a_console(["acme-tok", "acme-tok"])
    assert hostbind.main(["--manifest", str(signed), "bind", "acme-tok", "api.acme.example"]) == 0
    assert hostbind.main(["--manifest", str(signed), "bind", "acme-tok", "api.acme.example", "--custom"]) == 0
    assert shown == [
        "This lets 'acme-tok' be sent to api.acme.example. Bind a key only to hosts you trust with it. To go on, type the "
        "key's name, acme-tok, and press Enter. To stop, press Enter alone: ",
        "This lets 'acme-tok' be sent to api.acme.example, and marks it custom, so a caller may choose which of its bound "
        "hosts it goes to. Bind a key only to hosts you trust with it. To go on, type the key's name, acme-tok, and press "
        "Enter. To stop, press Enter alone: "]


def test_the_clear_prompt_says_what_happens_to_a_custom_key_and_a_known_service_key(signed, at_a_console):
    shown = at_a_console(["bound-tok"])
    assert hostbind.main(["--manifest", str(signed), "unbind", "bound-tok"]) == 0
    assert shown == [
        "This clears the hosts 'bound-tok' is bound to. A custom key is then refused for every host until you bind one "
        "again; a key for a service the KeyRing knows goes only to that service's own host. To go on, type the key's "
        "name, bound-tok, and press Enter. To stop, press Enter alone: "]


def test_unbinds_no_terminal_refusal_says_how_to_take_off_only_some_hosts(signed, capsys):
    assert hostbind.main(["--manifest", str(signed), "unbind", "bound-tok"]) == 1
    assert capsys.readouterr().err == (
        "error: clearing the hosts 'bound-tok' is bound to needs a person at a real terminal, " + NOT_A_TERMINAL +
        "    coreforged-mcp keyring unbind bound-tok\nTo take off only some of its hosts, name them after the key's name. "
        "That needs no terminal.\nNothing was changed.\n")
    assert hostbind.main(["--manifest", str(signed), "bind", "acme-tok", "api.acme.example"]) == 1
    assert capsys.readouterr().err.endswith("    coreforged-mcp keyring bind acme-tok api.acme.example\nNothing was changed.\n"), \
        "bind's refusal stays as it was"


def test_revoke_callers_prompt_has_one_stop(home, at_a_console):
    shown = at_a_console([None])
    assert intake.main(["revoke-caller", "my-agent"]) == 1
    assert shown == ["Type the caller's name, my-agent, and press Enter to no longer let a launch that names it use its "
                     "keys. To stop, press Enter alone: "]


def test_revoke_callers_no_terminal_refusal_opens_with_the_launch(home, capsys):
    assert intake.main(["revoke-caller", "my-agent"]) == 1
    assert capsys.readouterr().err == (
        "error: stopping a launch from using another caller's keys needs a person at a real terminal, and stdin here is "
        "not one (piped input, Git Bash's own window and agent shells all count as not one). Open PowerShell, cmd or macOS "
        "Terminal yourself and run the same command there. Nothing was read or stored.\n")

from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (autouse: stands in for the person `keyring remove` asks)
