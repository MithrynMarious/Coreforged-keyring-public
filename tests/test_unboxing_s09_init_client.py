# INTENT: code does look for the launcher by its file name in this Python's scripts folders first and then in each absolute PATH entry, so a Python that has coreforged-mcp installed finds its own launcher before the one on PATH; check expects the launcher on PATH exactly, which only holds on a machine without the package installed in this Python; spec says CipherWard's P-1: the child stubs its own scripts folders out, so the check pins the PATH launcher exactly on either kind of machine
"""`coreforged-mcp init --client <name>` writes the coreforged entry where each client reads it (EPIC-UNBOXING-228 S-09).

Each client's file and shape come from its own documentation, all six read on 2026-10-13 (Claude Desktop's in the
2026-07-28 version of MCP's page on connecting local servers). cfmcp_cli.py links each client's page beside the table
it keeps. These tests run init as a child in a scratch project, under a scratch home
with APPDATA, LOCALAPPDATA, CODEX_HOME and XDG_CONFIG_HOME pointed into it, and read back what it wrote. Every value
here is made up. The tests hold what the output names more than its sentences, whose wording was approved on
2026-10-13.
"""
import json
import os
import stat
import subprocess
import sys

import pytest

from checkout_fixtures import child_env
from terminal_fixtures import HASH_SEED, first_run_done, home_of, project_of, run_cli

CLIENTS = ("claude-code", "claude-desktop", "zed", "cursor", "vscode", "codex")
ENTRY = {"command": "coreforged-mcp", "args": ["run"],
         "env": {"COREFORGED_LOADOUT": "analytics", "COREFORGED_CALLER": "dam"}}
# client: (its file under the project, the key its servers sit under)
PROJECT_FILES = {
    "claude-code": (".mcp.json", "mcpServers"),
    "cursor": (".cursor/mcp.json", "mcpServers"),
    "vscode": (".vscode/mcp.json", "servers"),
    "zed": (".zed/settings.json", "context_servers"),
}


def _machine(tmp_path, welcomed=True):
    """A scratch home and project, and the variables that point each client's machine-wide folder into that home. A
    machine that isn't ``welcomed`` hasn't had its first run yet."""
    home, project = home_of(tmp_path), project_of(tmp_path)
    if welcomed:
        first_run_done(home)
    env = {"APPDATA": str(home / "AppData" / "Roaming"), "LOCALAPPDATA": str(home / "AppData" / "Local"),
           "CODEX_HOME": str(home / ".codex"), "XDG_CONFIG_HOME": str(home / ".config")}
    return home, project, env


def _desktop_config(home):
    if sys.platform == "win32":
        return home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return home / ".config" / "Claude" / "claude_desktop_config.json"


def _config_of(client, home, project):
    if client in PROJECT_FILES:
        return project / PROJECT_FILES[client][0]
    if client == "codex":
        return home / ".codex" / "config.toml"
    return _desktop_config(home)


def _fake_coreforged_mcp(tmp_path):
    """A stand-in coreforged-mcp launcher in a folder of its own, to put first on PATH."""
    folder = tmp_path / "bin"
    folder.mkdir()
    launcher = folder / ("coreforged-mcp.exe" if sys.platform == "win32" else "coreforged-mcp")
    launcher.write_text("", encoding="utf-8")
    launcher.chmod(0o755)
    return folder, launcher


# --- each client's own file, in its own shape ----------------------------------------------------------------------

@pytest.mark.parametrize("client", sorted(PROJECT_FILES))
def test_init_client_writes_the_entry_into_the_clients_own_project_file(tmp_path, client):
    home, project, env = _machine(tmp_path)
    ran = run_cli(home, project, "init", "--client", client, "--loadout", "analytics", **env)
    assert ran.returncode == 0, ran.stderr
    name, key = PROJECT_FILES[client]
    expected = {"type": "stdio", **ENTRY} if client == "vscode" else ENTRY
    assert json.loads((project / name).read_text(encoding="utf-8")) == {key: {"coreforged": expected}}
    assert str(project / name) in ran.stdout


def test_init_client_claude_desktop_writes_its_app_config_with_the_launchers_absolute_path(tmp_path):
    """Claude Desktop is an app, and an app's PATH may not have the folder coreforged-mcp is in."""
    home, project, env = _machine(tmp_path)
    folder, launcher = _fake_coreforged_mcp(tmp_path)
    # CipherWard's P-1: the child's own scripts folders are stubbed out, so what it finds is the launcher on PATH, on a machine
    # with coreforged-mcp installed in this Python as on one without.
    start = "import coreforged_mcp.cfmcp_cli as cli; cli._own_scripts_folders = lambda: []; cli.main()"
    ran = subprocess.run([sys.executable, "-c", start, "init", "--client", "claude-desktop", "--loadout", "analytics"],
                         cwd=str(project), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
                         env=child_env(home, PYTHONIOENCODING="utf-8", PYTHONHASHSEED=HASH_SEED,
                                       PATH=str(folder) + os.pathsep + os.environ.get("PATH", ""), **env))
    assert ran.returncode == 0, ran.stderr
    entry = json.loads(_desktop_config(home).read_text(encoding="utf-8"))["mcpServers"]["coreforged"]
    assert os.path.normcase(entry["command"]) == os.path.normcase(str(launcher))
    assert {key: value for key, value in entry.items() if key != "command"} == {"args": ["run"], "env": ENTRY["env"]}
    assert "whole machine" in ran.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="the Microsoft Store build of Claude Desktop is Windows only")
def test_init_client_claude_desktop_uses_the_store_builds_folder_when_the_usual_file_is_missing(tmp_path):
    home, project, env = _machine(tmp_path)
    store = home / "AppData" / "Local" / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
    store.mkdir(parents=True)
    ran = run_cli(home, project, "init", "--client", "claude-desktop", **env)
    assert ran.returncode == 0, ran.stderr
    assert "coreforged" in json.loads((store / "claude_desktop_config.json").read_text(encoding="utf-8"))["mcpServers"]
    assert not _desktop_config(home).exists()


def test_init_client_codex_appends_its_table_to_the_config_in_codex_home(tmp_path):
    tomllib = pytest.importorskip("tomllib")
    home, project, env = _machine(tmp_path)
    config = home / ".codex" / "config.toml"
    config.parent.mkdir(parents=True)
    before = 'model = "made-up"\n\n[mcp_servers.other]\ncommand = "other-server"\n'
    config.write_text(before, encoding="utf-8", newline="")
    ran = run_cli(home, project, "init", "--client", "codex", "--loadout", "analytics", **env)
    assert ran.returncode == 0, ran.stderr
    text = config.read_text(encoding="utf-8")
    assert text.startswith(before), "what was there stays as it was"
    data = tomllib.loads(text)
    assert data["model"] == "made-up" and data["mcp_servers"]["other"] == {"command": "other-server"}
    assert data["mcp_servers"]["coreforged"] == ENTRY
    assert "whole machine" in ran.stdout and len(list(config.parent.glob("config.toml.coreforged-*.bak"))) == 1


def test_init_client_zed_says_the_folder_must_be_trusted(tmp_path):
    """Zed starts a project's servers only once the buyer trusts its folder (Restricted Mode)."""
    home, project, env = _machine(tmp_path)
    ran = run_cli(home, project, "init", "--client", "zed", **env)
    assert ran.returncode == 0, ran.stderr
    assert "Restricted Mode" in ran.stdout


# --- merging, backups, and the files it won't touch ----------------------------------------------------------------

@pytest.mark.parametrize("client", ["cursor", "vscode"])
def test_init_client_merges_and_keeps_a_backup_of_the_file_it_changed(tmp_path, client):
    home, project, env = _machine(tmp_path)
    name, key = PROJECT_FILES[client]
    path = project / name
    path.parent.mkdir(parents=True)
    original = json.dumps({key: {"other": {"command": "other-server"}}, "inputs": []}, indent=4)
    path.write_text(original, encoding="utf-8")
    ran = run_cli(home, project, "init", "--client", client, **env)
    assert ran.returncode == 0, ran.stderr
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data[key]["other"] == {"command": "other-server"} and data["inputs"] == []
    assert data[key]["coreforged"]["args"] == ["run"]
    backups = list((home / ".coreforged" / "backups" / client).glob(path.name + ".coreforged-*.bak"))
    assert not list(path.parent.glob("*.bak")), "the copy is kept under the home, not beside the file"
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == original
    assert str(backups[0]) in ran.stdout


@pytest.mark.parametrize("client", ["cursor", "codex"])
def test_init_client_leaves_a_file_that_already_has_the_entry_alone(tmp_path, client):
    home, project, env = _machine(tmp_path)
    path = _config_of(client, home, project)
    path.parent.mkdir(parents=True)
    if client == "codex":
        original = ('[mcp_servers.coreforged]\ncommand = "coreforged-mcp"\nargs = ["run"]\n\n'
                    '[mcp_servers.coreforged.env]\nCOREFORGED_LOADOUT = "paid-media"\nCOREFORGED_CALLER = "pmm"\n')
    else:
        original = json.dumps({"mcpServers": {"coreforged": {"command": "coreforged-mcp", "args": ["run"], "env": {
            "COREFORGED_LOADOUT": "paid-media", "COREFORGED_CALLER": "pmm"}}}})
    path.write_text(original, encoding="utf-8", newline="")
    ran = run_cli(home, project, "init", "--client", client, "--loadout", "analytics", **env)
    assert ran.returncode == 0, ran.stderr
    assert path.read_text(encoding="utf-8") == original and not list(path.parent.glob("*.bak"))
    assert "already configured" in ran.stdout and str(path) in ran.stdout


@pytest.mark.parametrize("client", ["zed", "vscode"])
def test_init_client_prints_the_entry_for_a_file_with_comments_and_leaves_it_alone(tmp_path, client):
    """Zed's settings.json and VS Code's mcp.json may hold comments, which plain JSON can't carry back."""
    home, project, env = _machine(tmp_path)
    name, key = PROJECT_FILES[client]
    path = project / name
    path.parent.mkdir(parents=True)
    original = '{\n  // the buyer\'s own note\n  "theme": "One Dark",\n}\n'
    path.write_text(original, encoding="utf-8", newline="")
    ran = run_cli(home, project, "init", "--client", client, "--loadout", "analytics", **env)
    assert ran.returncode == 1
    assert path.read_text(encoding="utf-8") == original and not list(path.parent.glob("*.bak"))
    assert str(path) in ran.stdout and f'"{key}"' in ran.stdout
    assert '"coreforged": {' in ran.stdout and '"COREFORGED_CALLER": "dam"' in ran.stdout


def test_init_client_codex_prints_its_table_for_a_config_it_cannot_read(tmp_path):
    home, project, env = _machine(tmp_path)
    config = home / ".codex" / "config.toml"
    config.parent.mkdir(parents=True)
    original = "this isn't = = toml\n"
    config.write_text(original, encoding="utf-8", newline="")
    ran = run_cli(home, project, "init", "--client", "codex", **env)
    assert ran.returncode == 1
    assert config.read_text(encoding="utf-8") == original and not list(config.parent.glob("*.bak"))
    assert str(config) in ran.stdout and "[mcp_servers.coreforged]" in ran.stdout


@pytest.mark.parametrize("client", ["cursor", "codex"])
def test_init_client_says_a_folder_in_the_files_place_couldnt_be_opened_and_prints_the_entry(tmp_path, client):
    """A file init can't open (no permission, or a folder in its place) is left as it is, and init says it couldn't
    be opened rather than that it isn't JSON or TOML."""
    home, project, env = _machine(tmp_path)
    path = _config_of(client, home, project)
    path.mkdir(parents=True)
    ran = run_cli(home, project, "init", "--client", client, **env)
    assert ran.returncode == 1
    assert path.is_dir() and not any(path.iterdir()) and not list(path.parent.glob("*.bak"))
    assert str(path) in ran.stdout and "couldn't be opened" in ran.stdout
    assert "plain JSON" not in ran.stdout and "as TOML" not in ran.stdout
    if client == "codex":
        assert "add this table to it:" in ran.stdout and "[mcp_servers.coreforged]" in ran.stdout
    else:
        assert 'add this inside its "mcpServers" object:' in ran.stdout and '"coreforged": {' in ran.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace a read-only file")
@pytest.mark.parametrize("client", ["cursor", "codex"])
def test_init_client_says_a_read_only_file_couldnt_be_written_to_and_leaves_nothing_beside_it(tmp_path, client):
    """A file init can read but not replace is left as it is, with no temporary file or backup beside it, and init
    says it couldn't be written to, then prints the entry."""
    home, project, env = _machine(tmp_path)
    path = _config_of(client, home, project)
    path.parent.mkdir(parents=True)
    original = 'model = "made-up"\n' if client == "codex" else '{\n  "mcpServers": {}\n}\n'
    path.write_text(original, encoding="utf-8", newline="")
    path.chmod(stat.S_IREAD)
    try:
        ran = run_cli(home, project, "init", "--client", client, **env)
    finally:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert ran.returncode == 1 and "Traceback" not in ran.stderr, ran.stderr
    assert path.read_text(encoding="utf-8") == original
    assert sorted(child.name for child in path.parent.iterdir()) == [path.name], "no temporary file or backup"
    assert str(path) in ran.stdout and "couldn't be written to" in ran.stdout
    if client == "codex":
        assert "add this table to it:" in ran.stdout and "[mcp_servers.coreforged]" in ran.stdout
    else:
        assert 'add this inside its "mcpServers" object:' in ran.stdout and '"coreforged": {' in ran.stdout


# --- --print, and init with no --client ----------------------------------------------------------------------------

@pytest.mark.parametrize("client", CLIENTS)
def test_init_print_shows_the_entry_and_its_file_and_writes_nothing(tmp_path, client):
    home, project, env = _machine(tmp_path)
    before = sorted(str(path) for path in tmp_path.rglob("*"))
    ran = run_cli(home, project, "init", "--client", client, "--print", "--loadout", "analytics", **env)
    assert ran.returncode == 0, ran.stderr
    assert sorted(str(path) for path in tmp_path.rglob("*")) == before, "nothing was written"
    assert str(_config_of(client, home, project)) in ran.stdout
    assert "coreforged" in ran.stdout and '"dam"' in ran.stdout


def test_init_print_on_a_first_ever_run_prints_only_the_entry_and_leaves_no_marker(tmp_path):
    """An agent reads --print's stdout, so the first-run welcome stays out of it, and --print writes nothing, the
    welcome's marker included. The welcome waits for the next command the buyer runs."""
    home, project, env = _machine(tmp_path, welcomed=False)
    before = sorted(str(path) for path in tmp_path.rglob("*"))
    ran = run_cli(home, project, "init", "--client", "cursor", "--print", **env)
    assert ran.returncode == 0, ran.stderr
    assert sorted(str(path) for path in tmp_path.rglob("*")) == before, "nothing was written, the marker included"
    first, *rest = ran.stdout.splitlines()
    assert first.endswith(str(project / ".cursor" / "mcp.json") + ":")
    assert json.loads("\n".join(rest)) == {"mcpServers": {"coreforged": {"command": "coreforged-mcp", "args": ["run"]}}}


def test_plain_init_writes_mcp_json_as_before_and_names_the_clients(tmp_path):
    home, project, env = _machine(tmp_path)
    ran = run_cli(home, project, "init", "--loadout", "analytics", **env)
    assert ran.returncode == 0, ran.stderr
    assert json.loads((project / ".mcp.json").read_text(encoding="utf-8")) == {"mcpServers": {"coreforged": ENTRY}}
    assert "--client" in ran.stdout and all(client in ran.stdout for client in CLIENTS)
    assert "tools" in ran.stdout and "call" in ran.stdout


def test_plain_init_on_a_first_run_whose_marker_cant_be_written_still_writes_mcp_json(tmp_path):
    """An agent kept to its project can't write the home folder, where the welcome's marker goes. Plain init still
    writes .mcp.json and exits 0, where it used to stop with a traceback, and the welcome shows again next time."""
    home, project = tmp_path / "home", project_of(tmp_path)
    home.mkdir()
    (home / ".coreforged").write_text("", encoding="utf-8")  # a file where the marker's folder would be made
    ran = run_cli(home, project, "init", "--loadout", "analytics")
    assert ran.returncode == 0 and "Traceback" not in ran.stderr, ran.stderr
    assert json.loads((project / ".mcp.json").read_text(encoding="utf-8")) == {"mcpServers": {"coreforged": ENTRY}}


# --- a merge changes no more of the file than the entry needs ---------------------------------------------------------

def _merged_bytes(tmp_path, original):
    """Merge the entry into a Cursor file that holds ``original`` (bytes), and return the file's bytes after."""
    home, project, env = _machine(tmp_path)
    path = project / ".cursor" / "mcp.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(original)
    ran = run_cli(home, project, "init", "--client", "cursor", **env)
    assert ran.returncode == 0, ran.stderr
    return path.read_bytes()


def test_a_merge_keeps_a_bom(tmp_path):
    after = _merged_bytes(tmp_path, b'\xef\xbb\xbf{\n  "mcpServers": {}\n}')
    assert after.startswith(b"\xef\xbb\xbf{") and "coreforged" in json.loads(after.decode("utf-8-sig"))["mcpServers"]


@pytest.mark.parametrize("ending", [b"\n", b"\r\n", b""], ids=["LF", "CRLF", "none"])
def test_a_merge_keeps_the_files_line_endings_and_its_final_newline(tmp_path, ending):
    newline = ending or b"\n"
    after = _merged_bytes(tmp_path, b"{" + newline + b'  "mcpServers": {}' + newline + b"}" + ending)
    assert after.endswith(b"}" + ending)
    if newline == b"\r\n":
        assert b"\n" not in after.replace(b"\r\n", b""), "every line ends as the file's did"


def test_a_merge_writes_non_ascii_as_itself(tmp_path):
    after = _merged_bytes(tmp_path, '{\n  "title": "Café ☕",\n  "mcpServers": {}\n}'.encode("utf-8"))
    assert "Café ☕".encode("utf-8") in after and b"\\u" not in after


def test_a_merge_keeps_a_lone_surrogate_as_an_escape(tmp_path):
    lone = json.dumps(chr(0xD800))  # its escape, quoted: JSON can hold it, but no UTF-8 can hold it as itself
    after = _merged_bytes(tmp_path, ('{\n  "title": ' + lone + ',\n  "mcpServers": {}\n}').encode("ascii"))
    assert lone.encode("ascii") in after and "coreforged" in json.loads(after)["mcpServers"]


@pytest.mark.parametrize("unit", ["    ", "\t", " "], ids=["four spaces", "tab", "one space"])
def test_a_merge_keeps_the_files_indent(tmp_path, unit):
    original = json.dumps({"mcpServers": {"other": {"command": "other-server"}}}, indent=unit)
    after = _merged_bytes(tmp_path, original.encode("utf-8")).decode("utf-8")
    assert after == json.dumps(json.loads(after), indent=unit)


def test_a_merge_into_a_file_with_no_indent_uses_two_spaces(tmp_path):
    after = _merged_bytes(tmp_path, b'{"mcpServers": {"other": {"command": "other-server"}}}').decode("utf-8")
    assert after == json.dumps(json.loads(after), indent=2)
