"""keyring remove asks before it deletes, and only at a real terminal (CipherWard's N1 and N2).

INTENT: code does: `keyring remove NAME` deletes the value, the manifest entry and the grants at once, asking nothing and at any
stdin, so one click on the line the gateway gives deletes a key, and an agent's own shell can remove any key by name; check
expects: test_keyring_gates_harden's "taking a key off lowers exposure, so it asks for no terminal", and the many tests that run
`intake.main(["remove", ...])` with no terminal and expect the key gone; spec says: it names the key, says it can't be undone and
keeps it unless the person types the key's name, and it refuses at no terminal, as every command that asks for a person's word
does.

Every test runs under a scratch HOME with invented values only.
"""
import argparse
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_intake as intake  # noqa: E402
from coreforged_mcp import cfmcp_cli  # noqa: E402
from test_keyring_gates_last import NO_ANSWER, at_a_console, file_backend, home, ring  # noqa: E402,F401  (fixtures)


def _said(capsys):
    seen = capsys.readouterr()
    return seen.out + seen.err


def _still_on_the_ring(at_a_console, capsys):
    """Whether k1 is still on the ring: its name typed at a console takes it off, and the run says so."""
    at_a_console(["k1"])
    return intake.main(["remove", "k1"]) == 0 and "removed 'k1' from the KeyRing store" in _said(capsys)


def test_remove_with_no_terminal_is_refused_and_removes_nothing(ring, at_a_console, capsys, monkeypatch):
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: False)
    assert intake.main(["remove", "k1"]) == 1
    said = _said(capsys)
    assert "Removing a key needs a person at a real terminal" in said and "and stdin here is not one" in said, said
    assert "Open PowerShell, cmd or macOS Terminal yourself" in said, said
    assert _still_on_the_ring(at_a_console, capsys)


def test_the_command_line_entry_refuses_at_no_terminal_too(ring, capsys, monkeypatch):
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: False)
    with pytest.raises(SystemExit) as stop:
        cfmcp_cli._cmd_keyring_remove(argparse.Namespace(name="k1"))
    assert stop.value.code == 1 and "real terminal" in _said(capsys)


def test_the_question_names_the_key_says_it_cannot_be_undone_and_enter_alone_keeps_it(ring, at_a_console, capsys):
    shown = at_a_console([""])
    assert intake.main(["remove", "k1"]) == 1
    assert "you stopped, so nothing was removed" in _said(capsys)
    assert len(shown) == 1
    prompt = shown[0]
    assert "'k1'" in prompt and "can't be undone" in prompt, prompt
    assert "type the key's name, k1, and press Enter" in prompt and "To keep it, press Enter alone" in prompt, prompt
    assert _still_on_the_ring(at_a_console, capsys)


@pytest.mark.parametrize("answer", ["y", "yes", "K1", "n", "k1 k1"])
def test_anything_but_the_keys_name_keeps_the_key(ring, at_a_console, capsys, answer):
    at_a_console([answer])
    assert intake.main(["remove", "k1"]) == 1
    assert "what you typed isn't 'k1', so nothing was removed" in _said(capsys)
    assert _still_on_the_ring(at_a_console, capsys)


def test_a_console_nobody_sits_at_keeps_the_key(ring, at_a_console, capsys):
    at_a_console([])  # no answer can be read
    assert intake.main(["remove", "k1"]) == 1
    assert NO_ANSWER + "nothing was removed" in _said(capsys)
    assert _still_on_the_ring(at_a_console, capsys)


def test_the_name_typed_removes_the_key_and_says_what_went(ring, at_a_console, capsys):
    shown = at_a_console(["k1"])
    assert intake.main(["remove", "k1"]) == 0
    said = _said(capsys)
    assert "removed 'k1' from the KeyRing store" in said and "removed its grants to: sparta" in said, said
    assert len(shown) == 1  # it was asked once


def test_a_name_that_is_not_exact_is_refused_before_anything_is_asked(ring, at_a_console, capsys):
    shown = at_a_console(["k*"])
    assert intake.main(["remove", "k*"]) == 1
    assert shown == [] and "name the secret exactly" in _said(capsys)
