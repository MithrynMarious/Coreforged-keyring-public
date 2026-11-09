"""An ARM64 Python on Windows hears the x64 note once, on the error stream, at the start of claim, status and run.

The note is a warning: each command goes on and does its work. Under any other Python those commands say nothing of
it, and no other command shows it. Each command's work is stubbed here, so the tests see only what main() says first.
"""
import sys
import sysconfig

import pytest

import coreforged_mcp
from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_python_build as build
from coreforged_mcp import cfmcp_welcome as welcome


def run_main(monkeypatch, capsys, command, platform):
    ran = []
    monkeypatch.setattr(sysconfig, "get_platform", lambda: platform)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", command])
    monkeypatch.setattr(coreforged_mcp, "_route", getattr(coreforged_mcp, "_route", None), raising=False)
    monkeypatch.setattr(welcome, "show_welcome", lambda quiet=False: None)
    for name in ("cmd_claim", "cmd_status", "cmd_run", "cmd_health"):
        monkeypatch.setattr(cli, name, lambda args, name=name: ran.append(name))
    cli.main()
    return ran, capsys.readouterr()


@pytest.mark.parametrize("command", ["claim", "status", "run"])
def test_an_arm64_python_on_windows_hears_the_note_once_at_the_start_and_the_command_goes_on(monkeypatch, capsys,
                                                                                            command):
    ran, said = run_main(monkeypatch, capsys, command, "win-arm64")
    note = build.x64_note()
    assert note and said.err.count(note) == 1
    assert note not in said.out, "the note goes to the error stream, never to the answer an agent reads"
    assert ran == [f"cmd_{command}"]


@pytest.mark.parametrize("platform", ["win-amd64", "macosx-11.0-arm64", "linux-aarch64"])
@pytest.mark.parametrize("command", ["claim", "status", "run"])
def test_any_other_python_hears_nothing_of_it(monkeypatch, capsys, command, platform):
    ran, said = run_main(monkeypatch, capsys, command, platform)
    assert "ARM64" not in said.err and "ARM64" not in said.out
    assert ran == [f"cmd_{command}"]


def test_no_other_command_shows_it(monkeypatch, capsys):
    ran, said = run_main(monkeypatch, capsys, "health", "win-arm64")
    assert "ARM64" not in said.err and "ARM64" not in said.out
    assert ran == ["cmd_health"]
