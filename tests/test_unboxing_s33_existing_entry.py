"""`init --client claude-desktop` over a file that already has a coreforged entry (EPIC-UNBOXING-228 S-33, Gauge's F2, F3).

The first init on walk 219's machine wrote the bare `coreforged-mcp`. Running init again must repair that entry where
Desktop reads it, and say so; an entry that is already absolute, or that starts something else, is the buyer's and stays.
The line that says which file was chosen also prints when init writes a caller or a loadout into an existing entry. The
helpers are the ones test_unboxing_s33_desktop_config.py lays its machines out with.
"""
import json
import os
import sys
from pathlib import Path

import pytest

from test_unboxing_s33_desktop_config import (CONFIG, MARKER, claude_data, init, machine, no_launcher, put, store, usual,
                                              windows_only, with_launcher)


def put_entry(folder: Path, entry: dict) -> Path:
    """``folder``'s config holding a coreforged entry beside another server, as an earlier init left it."""
    folder.mkdir(parents=True, exist_ok=True)
    config = folder / CONFIG
    config.write_text(json.dumps({"mcpServers": {"other": {"command": "other-server"}, "coreforged": entry}}, indent=2)
                      + "\n", encoding="utf-8")
    return config


def entry_in(config: Path) -> dict:
    return json.loads(config.read_text(encoding="utf-8"))["mcpServers"]["coreforged"]


def backups_of(config: Path) -> list:
    return sorted(config.parent.glob(config.name + ".coreforged-*.bak"))


# --- a bare entry is made absolute, anything else is the buyer's ----------------------------------------------------------

@windows_only
def test_init_makes_an_existing_bare_entry_absolute_and_says_so(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    launcher = with_launcher(monkeypatch, tmp_path)
    config = put_entry(usual(m), {"command": "coreforged-mcp", "args": ["run"]})
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    entry = entry_in(config)
    assert os.path.normcase(entry["command"]) == os.path.normcase(str(launcher)) and entry["args"] == ["run"]
    assert json.loads(config.read_text(encoding="utf-8"))["mcpServers"]["other"] == {"command": "other-server"}
    assert any(str(config) in line for line in ran.out.splitlines()), "it names the file"
    assert str(launcher) in ran.out, "and the command it set"
    assert "already configured" not in ran.out and len(backups_of(config)) == 1


@windows_only
def test_init_gives_an_existing_bare_entry_this_python_and_dash_m_when_that_is_all_there_is(tmp_path, monkeypatch,
                                                                                         capsys):
    m = machine(tmp_path, monkeypatch)
    no_launcher(monkeypatch, installed=True)
    config = put_entry(usual(m), {"command": "coreforged-mcp", "args": ["run", "--loadout", "analytics"],
                                  "env": {"A": "1"}})
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    entry = entry_in(config)
    assert os.path.normcase(entry["command"]) == os.path.normcase(os.path.abspath(sys.executable))
    dash_p = ["-P"] if sys.version_info >= (3, 11) else []  # G-5: Python 3.11 and newer keep Desktop's folder off sys.path
    assert entry["args"] == [*dash_p, "-m", "coreforged_mcp.cfmcp_cli", "run", "--loadout", "analytics"]
    assert entry["env"] == {"A": "1"}


@windows_only
def test_init_leaves_an_existing_absolute_entry_as_it_is(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    with_launcher(monkeypatch, tmp_path)
    config = put_entry(usual(m), {"command": str(tmp_path / "pipx" / "coreforged-mcp.exe"), "args": ["run"]})
    before = config.read_bytes()
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    assert "already configured" in ran.out and str(config) in ran.out
    assert config.read_bytes() == before and not backups_of(config)


@windows_only
@pytest.mark.parametrize("command", ["uvx", "python"])
def test_init_leaves_an_existing_entry_that_starts_something_else_as_it_is(tmp_path, monkeypatch, capsys, command):
    """The entry is the buyer's: a relative command that isn't the bare coreforged-mcp init used to write was chosen."""
    m = machine(tmp_path, monkeypatch)
    with_launcher(monkeypatch, tmp_path)
    config = put_entry(usual(m), {"command": command, "args": ["coreforged-mcp", "run"]})
    before = config.read_bytes()
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    assert "already configured" in ran.out and config.read_bytes() == before and not backups_of(config)


# --- the line that says which file was chosen also prints when an existing entry is changed -------------------------------

def two_configs_holding_an_entry(m, launcher):
    """Claude-Data and the classic folder each hold a coreforged entry: init chooses the first and passes over the second."""
    put(store(m), MARKER)
    left = put_entry(usual(m), {"command": str(launcher), "args": ["run"]})
    want = put_entry(claude_data(m), {"command": str(launcher), "args": ["run"]})
    return want, left


@windows_only
@pytest.mark.parametrize("flags", [("--caller", "agent-one"), ("--loadout", "analytics")], ids=["--caller", "--loadout"])
def test_the_which_file_line_also_prints_when_a_caller_or_a_loadout_is_written_into_an_existing_entry(
        tmp_path, monkeypatch, capsys, flags):
    m = machine(tmp_path, monkeypatch)
    want, left = two_configs_holding_an_entry(m, with_launcher(monkeypatch, tmp_path))
    ran = init(monkeypatch, capsys, "--client", "claude-desktop", *flags)
    assert ran.code == 0, ran.err
    assert len(backups_of(want)) == 1, "the entry was written, which is what this is about"
    lines = [line for line in ran.out.splitlines() if str(left) in line]
    assert len(lines) == 1 and str(want) in lines[0], ran.out


@windows_only
def test_the_which_file_line_also_prints_when_a_bare_command_is_made_absolute(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    launcher = with_launcher(monkeypatch, tmp_path)
    put(store(m), MARKER)
    left = put_entry(usual(m), {"command": str(launcher), "args": ["run"]})
    want = put_entry(claude_data(m), {"command": "coreforged-mcp", "args": ["run"]})
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    assert os.path.normcase(entry_in(want)["command"]) == os.path.normcase(str(launcher))
    lines = [line for line in ran.out.splitlines() if str(left) in line]
    assert len(lines) == 1 and str(want) in lines[0], ran.out
