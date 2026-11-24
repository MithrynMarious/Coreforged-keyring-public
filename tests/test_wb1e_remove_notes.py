"""wb1d's notes: the real boundary of the question, a question that stdout would hide, and a host in a command.

INTENT: code does: says the typed answer "cannot" be passed by a console nobody sits at, that a console nobody sits at "can't pass",
that an agent's shell gives no terminal "so nothing is removed", and that an agent's shell "cannot run" sign-control, as if they
held against code the agent writes; writes the question with input(), to stdout, so a console shared with an AI's shell may never
show it; and puts an AI-supplied URL's host into `coreforged-mcp allow-domain HOST` unchecked; check expects: none pins these (the
removal tests supply the seams _stdin_is_terminal and _console_answer and never reach input()); spec says: each of CipherWard's
R1, R2 and R5 on wb1d: state the real boundary (the question stops a command run with no person at a real terminal and not code that
runs as the owner), show the question on the console the answer comes from, give a host a command only as a plain word, and pin
the two copies of the plain-word rule to one pattern.

Every test runs under a scratch HOME with invented values only.
"""
import io
import re
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_allowlist as allowlist  # noqa: E402
import cfkr_held_names as held_names  # noqa: E402
import cfkr_intake as intake  # noqa: E402
from coreforged_mcp import cfmcp_cli, cfmcp_gate, cfmcp_terminal  # noqa: E402
from test_keyring_gates_last import file_backend, home, ring  # noqa: E402,F401  (the KeyRing fixtures these tests share)


def _said(thing):
    return " ".join((thing.__doc__ or "").split())


# --- R5: the plain-word rule has two copies, and they are one pattern ---

def _same_rule(a, b):
    return (a.pattern, a.flags) == (b.pattern, b.flags)


def test_the_two_plain_word_rules_are_one_pattern_with_the_same_flags():
    assert _same_rule(cfmcp_gate._PLAIN_WORD, held_names._PLAIN_NAME), (cfmcp_gate._PLAIN_WORD, held_names._PLAIN_NAME)


def test_the_comparison_notices_an_edit_to_one_copy_alone():
    assert not _same_rule(cfmcp_gate._PLAIN_WORD, re.compile(held_names._PLAIN_NAME.pattern + "x"))
    assert not _same_rule(cfmcp_gate._PLAIN_WORD, re.compile(held_names._PLAIN_NAME.pattern, re.IGNORECASE))
    assert not _same_rule(re.compile(cfmcp_gate._PLAIN_WORD.pattern.replace("_.-", "_.")), held_names._PLAIN_NAME)


# --- R2: a host from a URL the AI supplied goes into a command only as a plain word ---

def test_a_host_with_shell_syntax_gets_no_command():
    said = allowlist.check_domain("https://a$(id)b.example/x")
    assert said is not None and "allow-domain" not in said and "no command is given" in said, said


@pytest.mark.parametrize("host", ["a`id`.example", "a;b.example", "a|b.example", "a&b.example", "a'b.example", "a<b.example",
                                  "a>b.example", "a!b.example"])
def test_no_host_that_is_not_plain_is_offered_a_command(host):
    said = allowlist.check_domain(f"https://{host}/x")
    assert said is None or "allow-domain" not in said, said


@pytest.mark.parametrize("host", ["api.example.com", "my-host.example.co.uk", "xn--bcher-kva.example", "a_b.example"])
def test_a_plain_host_still_gets_its_command(host):
    assert allowlist.check_domain(f"https://{host}/x").endswith(f"Add it with: coreforged-mcp allow-domain {host}")


# --- R1: the docstrings say where the question stops a command, and where it doesn't ---

def test_the_docstrings_state_the_real_boundary():
    for thing in (intake._stdin_is_terminal, intake._console_answer, intake._ask_typed, intake.cmd_remove, cfmcp_terminal._at_a_terminal,
                  cfmcp_terminal.run_gate, cfmcp_cli.cmd_paid_media):
        assert "code that runs as the owner" in _said(thing).lower(), thing.__name__
    assert "no person at a real terminal" in _said(intake._ask_typed)
    assert "no person at a real terminal" in _said(cfmcp_terminal.run_gate)


def test_no_docstring_claims_more_than_that():
    assert "a typed answer cannot" not in _said(intake._ask_typed)
    assert "so it can't pass" not in _said(intake._console_answer)
    assert "so nothing is asked and nothing is removed" not in _said(intake.cmd_remove)
    assert "cannot run it" not in _said(intake.cmd_sign_control)
    assert "never an agent's shell" not in _said(cfmcp_cli.cmd_paid_media)
    assert "neither is ever asked" not in _said(cfmcp_terminal._at_a_terminal)


# --- R1: a question that stdout would hide is written to the console the answer comes from ---

class _Console:
    """The console the answer comes from, open for writing."""

    def __init__(self):
        self.text = ""

    def write(self, text):
        self.text += text

    def flush(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def stdout_hides_the_console(monkeypatch):
    """A person at the console, with stdout a pipe: the seams say so, and input() fails the test if the question goes through it."""
    console = _Console()
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(cfmcp_terminal, "_dropped_before_asking", lambda: None)
    monkeypatch.setattr(intake, "_stdout_hides_the_console", lambda: True)
    monkeypatch.setattr(intake, "_console_writer", lambda: console)
    monkeypatch.setattr("builtins.input", lambda *a, **k: pytest.fail("the question went through input(), to stdout"))
    return console


def test_when_stdout_hides_the_console_the_question_is_written_to_the_console(stdout_hides_the_console, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("k1\n"))
    assert intake._console_answer("Type k1: ") == "k1"
    assert stdout_hides_the_console.text == "Type k1: " and capsys.readouterr().out == ""


def test_enter_alone_is_an_empty_answer_and_the_end_of_input_is_none(stdout_hides_the_console, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))
    assert intake._console_answer("Type k1: ") == ""
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert intake._console_answer("Type k1: ") is None


def test_with_no_console_to_write_to_nothing_is_asked_and_stdin_is_not_read(stdout_hides_the_console, monkeypatch):
    class Unreadable(io.StringIO):
        def readline(self, *args):
            raise AssertionError("stdin was read though the question was never shown")

    monkeypatch.setattr(intake, "_console_writer", lambda: None)
    monkeypatch.setattr(sys, "stdin", Unreadable("k1\n"))
    assert intake._console_answer("Type k1: ") is None


def test_when_stdout_is_the_console_the_question_goes_through_input_as_before(monkeypatch):
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(cfmcp_terminal, "_dropped_before_asking", lambda: None)
    monkeypatch.setattr(intake, "_stdout_hides_the_console", lambda: False)
    monkeypatch.setattr(intake, "_console_writer", lambda: pytest.fail("the console was opened though stdout shows the question"))
    seen = []
    monkeypatch.setattr("builtins.input", lambda prompt="": seen.append(prompt) or "k1")
    assert intake._console_answer("Type k1: ") == "k1" and seen == ["Type k1: "]


def test_stdout_hides_the_console_only_when_it_is_the_processs_own_and_no_terminal(monkeypatch):
    monkeypatch.setattr(sys, "stdin", sys.__stdin__)
    monkeypatch.setattr(sys, "stdout", sys.__stdout__)
    monkeypatch.setattr(intake, "_isatty", lambda fd: False)
    assert intake._stdout_hides_the_console() is True
    monkeypatch.setattr(intake, "_isatty", lambda fd: True)
    assert intake._stdout_hides_the_console() is False
    monkeypatch.setattr(intake, "_isatty", lambda fd: False)
    monkeypatch.setattr(sys, "stdout", io.StringIO())  # a replaced stdout, as a test's capture is
    assert intake._stdout_hides_the_console() is False


def test_a_removal_with_stdout_hidden_shows_its_question_on_the_console_and_takes_the_name_typed_there(
        ring, stdout_hides_the_console, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("k1\n"))
    assert intake.main(["remove", "k1"]) == 0
    shown = stdout_hides_the_console.text
    assert "type the key's name, k1, and press Enter" in shown and "can't be undone" in shown, shown
    assert "can't be undone" not in capsys.readouterr().out
