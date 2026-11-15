# INTENT: code does print only the "command" and "args" that the args-not-a-list line says to change, so a buyer who pastes them keeps the rest of the entry, its env included; check expects the whole "coreforged" entry to be printed; spec says CipherWard's note 3 on E-1732 (UNBOXING-228 S-33, run 3)
"""CipherWard's G-1, G-5 and G-8 on the release candidate (EPIC-UNBOXING-228 S-33): which launcher Claude Desktop's entry
carries, how the `-m` fallback keeps Desktop's working directory off sys.path, and what init says of a bare entry it can't
repair.

G-1. On Windows shutil.which searches the working directory first unless NoDefaultCurrentDirectoryInExePath is set, and
     Claude Code's shell sets it, so a run from an agent hides the problem. A coreforged-mcp.exe planted in the folder init
     runs in, or one from a relative PATH entry, must never become Desktop's command. The running launcher comes first, then
     the launcher in this Python's own scripts folders (the default scheme's, then the user scheme's), then PATH.
G-5. The fallback starts `python -m coreforged_mcp.cfmcp_cli`, which puts Desktop's working directory first on sys.path: from
     Python 3.11 the entry says -P. -I would drop the user site-packages, where `pip install --user` puts the package.
G-8. A bare entry whose args aren't a list can't take the fallback's words in front of them: init says so and where to fix it,
     and never "already configured".
"""
import os
import shutil
import subprocess
import sys
import sysconfig

import pytest

from checkout_fixtures import child_env
from coreforged_mcp import cfmcp_cli as cli
from test_unboxing_s33_desktop_config import init, machine, usual, windows_only
from test_unboxing_s33_existing_entry import backups_of, entry_in, put_entry

REAL_WHICH = shutil.which  # taken at collection, before the stand-in launcher fixture patches it for each test
NAME = "coreforged-mcp.exe" if sys.platform == "win32" else "coreforged-mcp"


def plant(folder, name=NAME):
    """A launcher (an empty file the system would start) in ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    launcher = folder / name
    launcher.write_text("", encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


def no_launcher(monkeypatch, installed: bool) -> None:
    """PATH holds no launcher (one absolute folder that isn't there), this Python's scripts folders hold none, and the
    package is (or is not) installed in this Python for `-m` to start."""
    monkeypatch.setenv("PATH", os.path.join(os.path.abspath(os.sep), "no-launcher-on-this-path"))
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [], raising=False)
    monkeypatch.setattr(cli, "_runs_as_a_module", lambda: installed)


def with_launcher(monkeypatch, tmp_path):
    """A coreforged-mcp launcher that PATH finds, in a folder of its own, with none in this Python's scripts folders."""
    launcher = plant(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(launcher.parent))
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [], raising=False)
    return launcher


def as_run_by_python_dash_m(monkeypatch, *, path, variable, scripts=()):
    """init as `python -m coreforged_mcp.cfmcp_cli init` runs it: argv[0] is no launcher, shutil.which is the real one, PATH is
    ``path``, NoDefaultCurrentDirectoryInExePath is set or not, and this Python's scripts folders are ``scripts``."""
    monkeypatch.setattr(shutil, "which", REAL_WHICH)
    monkeypatch.setenv("PATH", str(path))
    if variable:
        monkeypatch.setenv("NoDefaultCurrentDirectoryInExePath", "1")
    else:
        monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.setattr(sys, "argv", ["cfmcp_cli.py", "init"])
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [str(folder) for folder in scripts], raising=False)
    monkeypatch.setattr(cli, "_runs_as_a_module", lambda: True)


def is_the_fallback(command, before) -> bool:
    return os.path.normcase(command) == os.path.normcase(os.path.abspath(sys.executable)) and "-m" in before


# --- G-1: the launcher Desktop's entry carries ------------------------------------------------------------------------------

@windows_only
@pytest.mark.parametrize("variable", [False, True], ids=["variable-unset", "variable-set"])
def test_a_launcher_planted_in_the_working_directory_never_becomes_desktops_command(tmp_path, monkeypatch, variable):
    planted = plant(tmp_path / "work")
    nothing = tmp_path / "bin-with-no-launcher"
    nothing.mkdir()
    monkeypatch.chdir(tmp_path / "work")
    as_run_by_python_dash_m(monkeypatch, path=nothing, variable=variable)
    command, before = cli._client_launch("claude-desktop")
    assert os.path.normcase(command) != os.path.normcase(str(planted))
    assert is_the_fallback(command, before)


@pytest.mark.parametrize("entry", ["bin-rel", "."], ids=["a-relative-folder", "dot"])
def test_a_launcher_from_a_relative_path_entry_is_refused(tmp_path, monkeypatch, entry):
    work = tmp_path / "work"
    plant(work / "bin-rel" if entry == "bin-rel" else work)
    monkeypatch.chdir(work)
    as_run_by_python_dash_m(monkeypatch, path=entry, variable=True)
    command, before = cli._client_launch("claude-desktop")
    assert is_the_fallback(command, before)


def test_a_path_entry_that_is_the_working_directory_is_refused(tmp_path, monkeypatch):
    work = tmp_path / "work"
    plant(work)
    monkeypatch.chdir(work)
    as_run_by_python_dash_m(monkeypatch, path=work, variable=True)
    command, before = cli._client_launch("claude-desktop")
    assert is_the_fallback(command, before)


def test_a_launcher_on_an_absolute_path_entry_elsewhere_is_taken(tmp_path, monkeypatch):
    (tmp_path / "work").mkdir()
    real = plant(tmp_path / "real-bin")
    monkeypatch.chdir(tmp_path / "work")
    as_run_by_python_dash_m(monkeypatch, path=real.parent, variable=True)
    command, before = cli._client_launch("claude-desktop")
    assert os.path.normcase(command) == os.path.normcase(str(real)) and before == []


def test_the_running_launcher_comes_first_then_this_pythons_scripts_folders_then_path(tmp_path, monkeypatch):
    (tmp_path / "work").mkdir()
    default_scripts, user_scripts = tmp_path / "scripts-default", tmp_path / "scripts-user"
    default_scripts.mkdir()
    on_path = plant(tmp_path / "on-path")
    monkeypatch.chdir(tmp_path / "work")
    as_run_by_python_dash_m(monkeypatch, path=on_path.parent, variable=True, scripts=[default_scripts, user_scripts])

    def launcher() -> str:
        return os.path.normcase(cli._client_launch("claude-desktop")[0])

    assert launcher() == os.path.normcase(str(on_path)), "no scripts folder has one: PATH's is taken"
    in_user = plant(user_scripts)
    assert launcher() == os.path.normcase(str(in_user)), "the user scheme's folder, where `pip install --user` puts it"
    in_default = plant(default_scripts)
    assert launcher() == os.path.normcase(str(in_default)), "the default scheme's folder comes before the user scheme's"
    running = plant(tmp_path / "pipx")
    monkeypatch.setattr(sys, "argv", [str(running), "init"])
    assert launcher() == os.path.normcase(str(running)), "the launcher that is running comes before all of them"


def test_this_pythons_scripts_folders_are_the_default_schemes_then_the_user_schemes():
    folders = cli._own_scripts_folders()
    assert folders[0] == sysconfig.get_path("scripts")
    assert sysconfig.get_path("scripts", sysconfig.get_preferred_scheme("user")) in folders
    assert len(folders) == len(set(folders))


# --- G-5: the fallback keeps Desktop's working directory off sys.path -------------------------------------------------------

@pytest.mark.parametrize("version, flags", [((3, 10, 14), []), ((3, 11, 0), ["-P"]), ((3, 14, 0), ["-P"])],
                         ids=["3.10-has-no-option", "3.11", "3.14"])
def test_the_safe_path_option_is_added_only_where_python_has_it(version, flags):
    assert cli._safe_path_flags(version) == flags


def test_the_fallback_entry_for_this_python_says_dash_P_when_it_can(monkeypatch):
    no_launcher(monkeypatch, installed=True)
    entry = cli._client_entry("claude-desktop", {})
    assert entry["args"] == [*(["-P"] if sys.version_info >= (3, 11) else []), "-m", cli._CLI_MODULE, "run"]


@pytest.mark.skipif(sys.version_info < (3, 11), reason="-P is Python 3.11's")
def test_the_fallback_entry_ignores_a_module_that_sits_in_desktops_working_directory(tmp_path, monkeypatch):
    """Run as Desktop runs it, from a folder that holds a coreforged_mcp of its own: the real one starts."""
    shadow = tmp_path / "desktops-folder" / "coreforged_mcp"
    shadow.mkdir(parents=True)
    (shadow / "__init__.py").write_text("raise SystemExit('SHADOWED')\n", encoding="utf-8")
    no_launcher(monkeypatch, installed=True)
    entry = cli._client_entry("claude-desktop", {})
    ran = subprocess.run([entry["command"], *entry["args"][:-1], "--help"], cwd=str(shadow.parent), capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=120,
                         env=child_env(PYTHONIOENCODING="utf-8"))
    assert "SHADOWED" not in ran.stdout + ran.stderr
    assert ran.returncode == 0 and "usage" in ran.stdout.lower(), ran.stderr


# --- G-8: a bare entry whose args aren't a list -------------------------------------------------------------------------------

@windows_only
def test_a_bare_entry_whose_args_are_not_a_list_is_not_called_already_configured(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    no_launcher(monkeypatch, installed=True)  # the fallback puts its words in front of the args, so they must be a list
    config = put_entry(usual(m), {"command": "coreforged-mcp", "args": "run"})
    before = config.read_bytes()
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    said = ran.out + ran.err
    assert "already configured" not in said
    assert ran.code == 1 and config.read_bytes() == before and not backups_of(config), "left as it is, and said so"
    assert str(config) in said and "args" in said, "it names the file and what is wrong in it"
    assert "Settings, then Developer, then Edit Config" in said, "and where to fix it"
    assert '"command"' in said and '"args"' in said and '"run"' in said, "and shows what to put there"
    assert '"coreforged": {' not in said, "and only that: the whole entry pasted over the old one would lose its env"


@windows_only
def test_with_a_launcher_the_command_alone_is_repaired_whatever_the_args_are(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    launcher = with_launcher(monkeypatch, tmp_path)
    config = put_entry(usual(m), {"command": "coreforged-mcp", "args": "run"})
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    entry = entry_in(config)
    assert os.path.normcase(entry["command"]) == os.path.normcase(str(launcher)) and entry["args"] == "run"
