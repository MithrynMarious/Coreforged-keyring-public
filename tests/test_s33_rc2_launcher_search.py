"""CipherWard's re-check of the release candidate (EPIC-UNBOXING-228 S-33): R-1, R-2 and R-3.

R-1. On Windows shutil.which searches the working directory first even when it is given path=, so a launcher planted there
     still decided which command Desktop got, and hid the real one. The lookup asks which() for nothing now: it looks for the
     launcher by its own file name in this Python's scripts folders, then in each absolute PATH entry.
R-2. The working directory is refused by what it is, not by how it is spelled: a junction to it, its 8.3 short name and its
     extended-length path are refused too.
R-3. The repair of a bare entry never takes a planted launcher, and G-8's answer never prints the existing entry's env.
"""
import os
import shutil
import sys

import pytest

from coreforged_mcp import cfmcp_cli as cli
from test_unboxing_s33_desktop_config import init, machine, usual, windows_only
from test_unboxing_s33_existing_entry import entry_in, put_entry

REAL_WHICH = shutil.which  # taken at collection, before the stand-in launcher fixture patches it for each test
NAME = "coreforged-mcp.exe" if sys.platform == "win32" else "coreforged-mcp"


def plant(folder):
    """A launcher (an empty file the system would start) in ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    launcher = folder / NAME
    launcher.write_text("", encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


def as_run_by_python_dash_m(monkeypatch, *, path, variable, scripts=()):
    """init as `python -m coreforged_mcp.cfmcp_cli init` runs it: argv[0] is no launcher, PATH is ``path``,
    NoDefaultCurrentDirectoryInExePath is set or not, and this Python's scripts folders are ``scripts``."""
    monkeypatch.setattr(shutil, "which", REAL_WHICH)
    monkeypatch.setenv("PATH", str(path))
    if variable:
        monkeypatch.setenv("NoDefaultCurrentDirectoryInExePath", "1")
    else:
        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.setattr(sys, "argv", ["cfmcp_cli.py", "init"])
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [str(folder) for folder in scripts], raising=False)
    monkeypatch.setattr(cli, "_runs_as_a_module", lambda: True)


def same(a, b) -> bool:
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def is_the_fallback(command, before) -> bool:
    return same(command, os.path.abspath(sys.executable)) and "-m" in before


# --- R-1: a planted launcher can't decide the outcome -------------------------------------------------------------------

@windows_only
@pytest.mark.parametrize("variable", [False, True], ids=["variable-unset", "variable-set"])
def test_a_planted_launcher_in_the_working_directory_cannot_hide_the_real_one_on_path(tmp_path, monkeypatch, variable):
    plant(tmp_path / "work")
    real = plant(tmp_path / "real-bin")
    monkeypatch.chdir(tmp_path / "work")
    as_run_by_python_dash_m(monkeypatch, path=real.parent, variable=variable)
    command, before = cli._client_launch("claude-desktop")
    assert same(command, real) and before == []


@windows_only
@pytest.mark.parametrize("variable", [False, True], ids=["variable-unset", "variable-set"])
def test_a_planted_launcher_in_the_working_directory_cannot_hide_the_one_in_this_pythons_scripts_folder(
        tmp_path, monkeypatch, variable):
    plant(tmp_path / "work")
    real = plant(tmp_path / "scripts")
    nothing = tmp_path / "bin-with-no-launcher"
    nothing.mkdir()
    monkeypatch.chdir(tmp_path / "work")
    as_run_by_python_dash_m(monkeypatch, path=nothing, variable=variable, scripts=[real.parent])
    command, before = cli._client_launch("claude-desktop")
    assert same(command, real) and before == []


# --- R-2: the working directory is refused however it is spelled --------------------------------------------------------

def spelling_of(work, how, tmp_path):
    """A path to ``work`` that comparing strings doesn't see through; None where this machine can't make one."""
    if how == "junction":
        import _winapi
        link = tmp_path / "junction-to-work"
        try:
            _winapi.CreateJunction(str(work), str(link))
        except OSError:
            return None
        return str(link)
    if how == "extended-length":
        return chr(92) * 2 + "?" + chr(92) + str(work)
    import ctypes
    short = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(work), short, 1024)
    return short.value if short.value and not same(short.value, work) else None


@windows_only
@pytest.mark.parametrize("how", ["junction", "extended-length", "8.3-short-name"])
def test_a_path_entry_that_is_another_spelling_of_the_working_directory_is_refused(tmp_path, monkeypatch, how):
    work = tmp_path / "work"
    plant(work)
    monkeypatch.chdir(work)
    spelling = spelling_of(work, how, tmp_path)
    if spelling is None:
        pytest.skip(f"this machine can't make a {how} spelling here")
    as_run_by_python_dash_m(monkeypatch, path=spelling, variable=True)
    command, before = cli._client_launch("claude-desktop")
    assert is_the_fallback(command, before)


# --- R-3: the repair with a planted launcher, and G-8 never prints the existing env ----------------------------------------

@windows_only
def test_the_repair_of_a_bare_entry_never_takes_a_planted_launcher(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    planted = plant(m.project)
    nothing = tmp_path / "bin-with-no-launcher"
    nothing.mkdir()
    config = put_entry(usual(m), {"command": "coreforged-mcp", "args": ["run"], "env": {"A": "1"}})
    as_run_by_python_dash_m(monkeypatch, path=nothing, variable=False)
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    entry = entry_in(config)
    assert same(entry["command"], os.path.abspath(sys.executable)), "this Python, not the planted file"
    assert entry["args"] == [*(["-P"] if sys.version_info >= (3, 11) else []), "-m", cli._CLI_MODULE, "run"]
    assert entry["env"] == {"A": "1"} and str(planted).lower() not in config.read_text(encoding="utf-8").lower()


@windows_only
def test_the_repair_of_a_bare_entry_takes_the_real_launcher_over_a_planted_one(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    plant(m.project)
    real = plant(tmp_path / "real-bin")
    config = put_entry(usual(m), {"command": "coreforged-mcp", "args": ["run"], "env": {"A": "1"}})
    as_run_by_python_dash_m(monkeypatch, path=real.parent, variable=False)
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    entry = entry_in(config)
    assert same(entry["command"], real) and entry["args"] == ["run"] and entry["env"] == {"A": "1"}


@windows_only
def test_a_bare_entry_with_args_that_are_not_a_list_never_has_its_env_printed(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    nothing = tmp_path / "bin-with-no-launcher"
    nothing.mkdir()
    secret = "tok-8f3a9c1e-not-for-the-terminal"
    put_entry(usual(m), {"command": "coreforged-mcp", "args": "run", "env": {"ANALYTICS_TOKEN": secret}})
    as_run_by_python_dash_m(monkeypatch, path=nothing, variable=True)
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    said = ran.out + ran.err
    assert ran.code == 1 and "Edit Config" in said, "it is G-8's answer"
    assert secret not in said and "ANALYTICS_TOKEN" not in said
