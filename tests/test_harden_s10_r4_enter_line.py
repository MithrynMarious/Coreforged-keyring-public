"""PRODUCTHARDEN-285 S-10 round 4 (DEC-025): a window the menu opens waits for Enter after its last line.

New file; no existing test is touched. Only a window the menu opened pauses: open_terminal adds the hidden
--wait-for-enter to the command it launches, while the command the menu shows when no window opens stays as it was. A
person's own terminal never pauses. Every launcher is stubbed, so nothing opens a window.
"""
import argparse

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_dock_request as request

A = "paid-media"
LINE = "Press Enter to close this window."


@pytest.fixture
def launched(monkeypatch):
    """What open_terminal launches, on whichever desktop the test runs, with no window opened."""
    seen = []
    monkeypatch.delenv("COREFORGED_NO_BROWSER", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(request.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(request.subprocess, "Popen", lambda argv, **kw: seen.append(" ".join(map(str, argv))))
    return seen


@pytest.fixture
def pressed(monkeypatch):
    """Each Enter the window waits for, answered at once."""
    seen = []
    monkeypatch.setattr(request, "input", lambda *prompt: seen.append(prompt) or "", raising=False)
    return seen


def test_a_window_the_menu_opens_waits_for_enter_and_the_command_it_shows_is_unchanged(launched):
    assert request.open_terminal(["dock", A]) == {"opened": True, "command": "coreforged-mcp dock paid-media"}
    assert len(launched) == 1 and "dock paid-media --wait-for-enter" in launched[0]


def test_with_no_window_the_menu_shows_the_command_as_it_was(monkeypatch):
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    assert request.open_terminal(["dock-allow", A]) == {"opened": False,
                                                         "command": "coreforged-mcp dock-allow paid-media"}


@pytest.mark.parametrize("product", [A, "s21-nope"])
def test_the_window_waits_for_enter_after_its_last_line_whatever_that_line_was(pressed, capsys, product):
    code = cli.cmd_dock_yes(argparse.Namespace(command="dock", product=product, wait_for_enter=True))
    out = capsys.readouterr()
    assert code == 1 and pressed == [()], "here no console answers, so its last line is an error"
    assert out.out.endswith(LINE + "\n") and "error:" in out.err


def test_even_after_an_error_nothing_expected_the_window_waits(pressed, capsys, monkeypatch):
    def broke(*args, **kwargs):
        raise RuntimeError("made up: s21 broke the window")

    monkeypatch.setattr(request, "ask_and_write", broke)
    assert cli.cmd_dock_yes(argparse.Namespace(command="dock", product=A, wait_for_enter=True)) == 1
    out = capsys.readouterr()
    assert pressed == [()] and out.out.endswith(LINE + "\n") and "s21 broke the window" in out.err


def test_a_persons_own_terminal_never_pauses(pressed, capsys):
    assert cli.cmd_dock_yes(argparse.Namespace(command="dock", product=A)) == 1
    assert pressed == [] and LINE not in capsys.readouterr().out


def test_the_flag_is_parsed_and_kept_out_of_each_commands_help():
    parser = argparse.ArgumentParser(prog="coreforged-mcp")
    sub = parser.add_subparsers(dest="command")
    cli._add_dock_commands(sub)
    assert parser.parse_args(["dock", A, "--wait-for-enter"]).wait_for_enter is True
    assert parser.parse_args(["dock-revoke", A]).wait_for_enter is False
    for kind in request.KINDS:
        assert "wait-for-enter" not in sub.choices[kind].format_help(), kind
