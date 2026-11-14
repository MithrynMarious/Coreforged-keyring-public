"""`init --client claude-desktop` writes the file the installed Claude Desktop reads, by an absolute path, and names the
file (EPIC-UNBOXING-228 S-33, from the Magistrate's walk 219).

A Windows Claude Desktop keeps its config in one of four layouts. Each test lays one out under a scratch APPDATA and
LOCALAPPDATA and asks which file init picks. The folder names are the ones Desktop's own log and walk 219 showed; every
file's contents are made up. The tests hold what the output names more than its sentences, whose wording waits for his
yes.

  classic          %APPDATA%\\Claude
  Store            %LOCALAPPDATA%\\Packages\\Claude_pzs8sxrjxfjjc\\LocalCache\\Roaming\\Claude
  Store, plain     the same package with no LocalCache\\Roaming\\Claude, which Desktop's log calls "Filesystem not
                   virtualized": it reads the classic folder
  Store, Claude-Data   %LOCALAPPDATA%\\Claude-Data\\claude_pzs8sxrjxfjjc, while the Store folder holds only a
                   .user-data-left.* marker (walk 219)
"""
import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from checkout_fixtures import child_env
from coreforged_mcp import cfmcp_cli as cli

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Claude Desktop's folders on Windows")

CONFIG = "claude_desktop_config.json"
PACKAGE = "Claude_pzs8sxrjxfjjc"
MARKER = ".user-data-left.1729999999"


def machine(tmp_path, monkeypatch) -> types.SimpleNamespace:
    """A scratch machine: APPDATA and LOCALAPPDATA in folders of its own, and this process in a project beside them."""
    roaming, local, project = tmp_path / "AppData" / "Roaming", tmp_path / "AppData" / "Local", tmp_path / "proj"
    for folder in (roaming, local, project):
        folder.mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.chdir(project)
    return types.SimpleNamespace(root=tmp_path, roaming=roaming, local=local, project=project)


def usual(m) -> Path:
    return m.roaming / "Claude"


def store(m, name: str = PACKAGE) -> Path:
    return m.local / "Packages" / name / "LocalCache" / "Roaming" / "Claude"


def claude_data(m, name: str = PACKAGE.lower()) -> Path:
    return m.local / "Claude-Data" / name


def put(folder: Path, *names: str) -> Path:
    """``folder`` holding a file of each of ``names``, and the path its config has there, whether or not it was made."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_text("{}\n" if name == CONFIG else "made up\n", encoding="utf-8")
    return folder / CONFIG


def picked() -> Path:
    return Path(cli._claude_desktop_config())


def init(monkeypatch, capsys, *argv: str) -> types.SimpleNamespace:
    """`coreforged-mcp init <argv>` in this process, as the console script runs it: its exit status and what it printed."""
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "init", *argv])
    capsys.readouterr()
    try:
        cli.main()
        code = 0
    except SystemExit as exit_:
        code = exit_.code
    said = capsys.readouterr()
    return types.SimpleNamespace(code=code, out=said.out, err=said.err)


def with_launcher(monkeypatch, tmp_path) -> Path:
    """A coreforged-mcp launcher that PATH finds, in a folder of its own, with none in this Python's scripts folders. The
    lookup asks no shutil.which: it looks for the launcher's file name in each folder (CipherWard's R-1)."""
    launcher = tmp_path / "bin" / cli._LAUNCHER_FILE
    launcher.parent.mkdir()
    launcher.write_text("", encoding="utf-8")
    monkeypatch.setenv("PATH", str(launcher.parent))
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [], raising=False)
    return launcher


def no_launcher(monkeypatch, installed: bool) -> None:
    """PATH finds no launcher (one absolute folder that isn't there), this Python's scripts folders hold none, and the
    package is (or is not) installed in this Python for `-m` to start."""
    monkeypatch.setenv("PATH", os.path.join(os.path.abspath(os.sep), "no-launcher-on-this-path"))
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [], raising=False)
    monkeypatch.setattr(cli, "_runs_as_a_module", lambda: installed, raising=False)


def desktop_entry(m) -> dict:
    return json.loads((usual(m) / CONFIG).read_text(encoding="utf-8"))["mcpServers"]["coreforged"]


# --- the four layouts: init picks the file the installed Desktop reads ---------------------------------------------------

@windows_only
def test_classic_layout_picks_the_classic_file(tmp_path, monkeypatch):
    m = machine(tmp_path, monkeypatch)
    want = put(usual(m), CONFIG, "window-state.json")
    assert picked() == want


@windows_only
@pytest.mark.parametrize("classic_left_behind", [False, True], ids=["alone", "a classic file left behind"])
def test_store_layout_picks_the_package_folder_whether_or_not_a_classic_file_is_there(tmp_path, monkeypatch,
                                                                                      classic_left_behind):
    m = machine(tmp_path, monkeypatch)
    want = put(store(m), CONFIG, "window-state.json")
    if classic_left_behind:
        put(usual(m), CONFIG)
    assert picked() == want


@windows_only
def test_store_layout_that_is_not_virtualized_picks_the_classic_file(tmp_path, monkeypatch):
    """The Magistrate's x64 workstation: LocalCache\\Roaming holds other apps' folders but no Claude, and Claude-Data is
    an empty folder with no package in it. Desktop's log says it reads the classic folder."""
    m = machine(tmp_path, monkeypatch)
    for name in ("Claude-3p", "Claude-NativeHost", "Microsoft"):
        (store(m).parent / name).mkdir(parents=True)
    (m.local / "Claude-Data").mkdir()
    want = put(usual(m), CONFIG, "window-state.json")
    assert picked() == want


@windows_only
@pytest.mark.parametrize("classic_too", [False, True], ids=["alone", "a classic file left behind"])
def test_claude_data_layout_picks_the_claude_data_file_over_the_store_folder_holding_a_marker(tmp_path, monkeypatch,
                                                                                            classic_too):
    """Walk 219: Desktop read Claude-Data, and the Store folder held only a .user-data-left.* marker."""
    m = machine(tmp_path, monkeypatch)
    put(store(m), MARKER)
    want = put(claude_data(m), CONFIG, "window-state.json")
    if classic_too:
        put(usual(m), CONFIG)
    assert picked() == want


@windows_only
@pytest.mark.parametrize("layout", ["claude-data", "store"])
@pytest.mark.parametrize("name", ["claude_pzs8sxrjxfjjc", "CLAUDE_PZS8SXRJXFJJC"])
def test_the_package_folder_is_matched_without_regard_to_case_and_keeps_its_name_on_disk(tmp_path, monkeypatch, layout,
                                                                                        name):
    """The walk showed claude_pzs8sxrjxfjjc under Claude-Data and Claude_pzs8sxrjxfjjc under Packages."""
    m = machine(tmp_path, monkeypatch)
    want = put(claude_data(m, name) if layout == "claude-data" else store(m, name), CONFIG)
    chosen = picked()
    assert chosen == want
    assert name in chosen.parts, f"{chosen} should keep the folder's name as it is on disk"


# --- a folder that holds only .user-data-left.* markers is never chosen ---------------------------------------------------

@windows_only
@pytest.mark.parametrize("where, classic_file", [("store", False), ("store", True), ("claude-data", True)],
                         ids=["Store, no classic file", "Store, a classic file", "Claude-Data, a classic file"])
def test_a_folder_holding_only_markers_is_never_chosen(tmp_path, monkeypatch, where, classic_file):
    m = machine(tmp_path, monkeypatch)
    put(store(m) if where == "store" else claude_data(m), MARKER, MARKER.upper().replace("USER", "user") + "-2")
    if classic_file:
        put(usual(m), CONFIG)
    assert picked() == usual(m) / CONFIG


@windows_only
def test_a_folder_holding_a_marker_and_a_real_file_is_still_chosen(tmp_path, monkeypatch):
    m = machine(tmp_path, monkeypatch)
    want = put(store(m), MARKER, "window-state.json")
    assert picked() == want


@windows_only
def test_init_writes_nothing_when_the_only_folder_it_has_holds_only_markers(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    with_launcher(monkeypatch, tmp_path)
    put(usual(m), MARKER)
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 1
    assert not list(m.root.rglob(CONFIG)), "init wrote a config Desktop would not read"
    assert '"coreforged"' in ran.out, "the entry is printed for the buyer to add where Desktop reads"


# --- init names the file it wrote, and says which it chose when it passed over another --------------------------------

@windows_only
def test_init_names_the_file_it_wrote(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    with_launcher(monkeypatch, tmp_path)
    put(store(m), MARKER)
    want = put(claude_data(m), "window-state.json")
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    assert "coreforged" in json.loads(want.read_text(encoding="utf-8"))["mcpServers"]
    assert any(str(want) in line for line in ran.out.splitlines()), ran.out
    assert not (store(m) / CONFIG).exists()


@windows_only
def test_init_says_in_one_line_which_file_it_chose_when_it_passed_over_another_config(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    with_launcher(monkeypatch, tmp_path)
    put(store(m), MARKER)
    left = put(usual(m), CONFIG)
    want = put(claude_data(m), CONFIG)
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    lines = [line for line in ran.out.splitlines() if str(left) in line]
    assert len(lines) == 1 and str(want) in lines[0], ran.out
    assert json.loads(left.read_text(encoding="utf-8")) == {}, "the file it passed over is as it was"


@windows_only
def test_init_says_nothing_of_a_choice_when_it_passed_over_no_config(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    with_launcher(monkeypatch, tmp_path)
    put(store(m), MARKER)
    want = put(claude_data(m), CONFIG)
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    assert [line for line in ran.out.splitlines() if str(want) in line] and str(store(m)) not in ran.out, ran.out


# --- Desktop's entry always carries an absolute command, never the bare name ------------------------------------------------

@windows_only
def test_desktops_entry_carries_the_launcher_path_that_path_finds(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    launcher = with_launcher(monkeypatch, tmp_path)
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    entry = desktop_entry(m)
    assert os.path.normcase(entry["command"]) == os.path.normcase(str(launcher)) and entry["args"] == ["run"]


@windows_only
def test_without_a_launcher_desktop_gets_this_python_running_the_module(tmp_path, monkeypatch, capsys):
    m = machine(tmp_path, monkeypatch)
    no_launcher(monkeypatch, installed=True)
    ran = init(monkeypatch, capsys, "--client", "claude-desktop")
    assert ran.code == 0, ran.err
    entry = desktop_entry(m)
    assert os.path.normcase(entry["command"]) == os.path.normcase(os.path.abspath(sys.executable))
    dash_p = ["-P"] if sys.version_info >= (3, 11) else []  # G-5: Python 3.11 and newer keep Desktop's folder off sys.path
    assert entry["args"] == [*dash_p, "-m", "coreforged_mcp.cfmcp_cli", "run"]


@windows_only
@pytest.mark.parametrize("flags", [(), ("--print",)], ids=["written", "printed"])
def test_with_neither_a_launcher_nor_an_installed_package_init_never_gives_desktop_the_bare_name(tmp_path, monkeypatch,
                                                                                                capsys, flags):
    m = machine(tmp_path, monkeypatch)
    no_launcher(monkeypatch, installed=False)
    ran = init(monkeypatch, capsys, "--client", "claude-desktop", *flags)
    assert ran.code == 1 and ran.err.strip(), "init says plainly that it wrote no Desktop entry"
    assert not list(m.root.rglob(CONFIG))
    assert '"command"' not in ran.out + ran.err, "no entry, with the bare name or any other, is shown or written"


def test_the_other_clients_keep_the_bare_name():
    for client in cli.CLIENTS:
        if client != "claude-desktop":
            assert cli._client_entry(client, {})["command"] == "coreforged-mcp", client


def test_the_command_init_writes_for_the_fallback_really_starts_the_cli(tmp_path, monkeypatch):
    """The package has no __main__.py, so `-m coreforged_mcp` can't run it: the module with the __main__ guard is the one."""
    no_launcher(monkeypatch, installed=True)
    entry = cli._client_entry("claude-desktop", {})
    assert os.path.isabs(entry["command"]), "a bare name would be started through PATH, and pass for the wrong reason"
    ran = subprocess.run([entry["command"], *entry["args"][:-1], "--help"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=120, env=child_env(PYTHONIOENCODING="utf-8"))
    assert ran.returncode == 0 and "usage" in ran.stdout.lower(), ran.stderr


@windows_only
def test_a_child_init_with_no_launcher_on_path_never_writes_the_bare_name(tmp_path):
    """The whole path in a child Python: whether this machine installed the package or not, the command is a full path
    or nothing is written."""
    from terminal_fixtures import first_run_done, home_of, project_of, run_cli
    home, project = home_of(tmp_path), project_of(tmp_path)
    first_run_done(home)
    nothing_here = tmp_path / "nothing-here"
    nothing_here.mkdir()
    roaming = home / "AppData" / "Roaming"
    ran = run_cli(home, project, "init", "--client", "claude-desktop", PATH=str(nothing_here), APPDATA=str(roaming),
                  LOCALAPPDATA=str(home / "AppData" / "Local"))
    config = roaming / "Claude" / CONFIG
    if ran.returncode == 0:
        command = json.loads(config.read_text(encoding="utf-8"))["mcpServers"]["coreforged"]["command"]
        assert os.path.isabs(command) and command != "coreforged-mcp"
    else:
        assert not config.exists() and ran.stderr.strip()
