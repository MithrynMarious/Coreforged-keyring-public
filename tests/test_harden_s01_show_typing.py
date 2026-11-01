"""DEC-004 (round 4c): the opt-in "show what you type" for the KeyRing's hidden prompts.

Covers the shared reader (coreforged_mcp.cfmcp_cli.read_secret), the keyring-add prompt
(cfkr_intake._prompt_hidden) and the CLI export-key refusal wiring. Hidden stays the default; the
visible path is opt-in and, at a non-terminal, refuses rather than hang or echo a secret into a log
(K-301). New file -- no existing test is touched.
"""
import getpass as _getpass
import sys
import types

import pytest

from coreforged_mcp import cfmcp_cli as si


# --- show_typing_enabled ---------------------------------------------------------------------------

def test_show_typing_off_by_default(monkeypatch):
    monkeypatch.delenv("COREFORGED_SHOW_TYPING", raising=False)
    assert si.show_typing_enabled() is False
    assert si.show_typing_enabled(None) is False
    assert si.show_typing_enabled(False) is False


def test_show_typing_flag_wins_over_env(monkeypatch):
    monkeypatch.delenv("COREFORGED_SHOW_TYPING", raising=False)
    assert si.show_typing_enabled(True) is True


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", " On "])
def test_show_typing_env_truthy(monkeypatch, value):
    monkeypatch.setenv("COREFORGED_SHOW_TYPING", value)
    assert si.show_typing_enabled() is True


@pytest.mark.parametrize("value", ["", "0", "no", "off", "maybe"])
def test_show_typing_env_falsy(monkeypatch, value):
    monkeypatch.setenv("COREFORGED_SHOW_TYPING", value)
    assert si.show_typing_enabled() is False


# --- read_secret: hidden is the default ------------------------------------------------------------

def test_read_secret_hidden_by_default(monkeypatch, capsys):
    monkeypatch.delenv("COREFORGED_SHOW_TYPING", raising=False)
    monkeypatch.setattr(_getpass, "getpass", lambda prompt="": "sealed")
    monkeypatch.setattr("builtins.input", lambda *a, **k: pytest.fail("input() called on the hidden path"))
    assert si.read_secret("pw: ") == "sealed"
    assert "shown on screen" not in capsys.readouterr().out


# --- read_secret: the visible path refuses at a non-terminal (no hang, no echo) --------------------

def test_read_secret_show_refuses_when_not_a_terminal(monkeypatch):
    monkeypatch.setattr(si, "stdin_is_terminal", lambda: False)
    monkeypatch.setattr("builtins.input",
                        lambda *a, **k: pytest.fail("input() called though stdin is not a terminal"))
    with pytest.raises(si.SecretInputError):
        si.read_secret("pw: ", show=True)


def test_read_secret_show_refuses_via_env_when_not_a_terminal(monkeypatch):
    monkeypatch.setenv("COREFORGED_SHOW_TYPING", "1")
    monkeypatch.setattr(si, "stdin_is_terminal", lambda: False)
    with pytest.raises(si.SecretInputError):
        si.read_secret("pw: ")


# --- read_secret: the visible path at a real terminal echoes and announces first -------------------

def test_read_secret_show_reads_and_announces_at_a_terminal(monkeypatch, capsys):
    monkeypatch.setattr(si, "stdin_is_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "typed-in-the-open")
    assert si.read_secret("pw: ", show=True) == "typed-in-the-open"
    assert "shown on screen" in capsys.readouterr().out


# --- stdin_is_terminal: a replaced/captured stdin is never a terminal ------------------------------

def test_stdin_is_terminal_false_when_stdin_replaced(monkeypatch):
    monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(fileno=lambda: 0))
    assert si.stdin_is_terminal() is False


# --- cfkr_intake._prompt_hidden: hidden default, opt-in show, refusal ------------------------------

def _intake():
    from coreforged_mcp.plugins.keyring import cfkr_intake
    return cfkr_intake


def test_intake_prompt_hidden_default(monkeypatch):
    intake = _intake()
    monkeypatch.delenv("COREFORGED_SHOW_TYPING", raising=False)
    monkeypatch.setattr(intake.getpass, "getpass", lambda prompt="": "hidden-value")
    monkeypatch.setattr("builtins.input", lambda *a, **k: pytest.fail("input() on the hidden path"))
    assert intake._prompt_hidden("github_pat", None) == "hidden-value"


def test_intake_prompt_show_reads_at_a_terminal(monkeypatch):
    intake = _intake()
    monkeypatch.setenv("COREFORGED_SHOW_TYPING", "1")
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "shown-value")
    assert intake._prompt_hidden("github_pat", None) == "shown-value"


def test_intake_prompt_show_refuses_when_not_a_terminal(monkeypatch):
    intake = _intake()
    monkeypatch.setenv("COREFORGED_SHOW_TYPING", "1")
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: False)
    monkeypatch.setattr("builtins.input",
                        lambda *a, **k: pytest.fail("input() though stdin is not a terminal"))
    with pytest.raises(intake.IntakeError):
        intake._prompt_hidden("github_pat", None)


# --- cfmcp_cli export-key: the visible refusal is wired through and --show is forwarded -------------

def test_cli_export_key_forwards_show_and_refuses(monkeypatch, capsys):
    seen = {}

    def fake_read_secret(prompt, *, show=None):
        seen["show"] = show
        raise si.SecretInputError("needs a real terminal")

    monkeypatch.setattr(si, "read_secret", fake_read_secret)
    monkeypatch.delenv("COREFORGED_KEY_PASSPHRASE", raising=False)
    args = types.SimpleNamespace(path="unused.key", show=True)
    assert si.cmd_export_key(args) == 1
    assert seen["show"] is True
    assert "terminal" in capsys.readouterr().out
