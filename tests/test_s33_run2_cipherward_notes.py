# INTENT: code does print the repair line for a found launcher without the -P -m words, as the test means; check expects "-m" absent from the whole line, which fails on "coreforged-mcp" itself and so can never pass; spec says the line names only the command when a launcher was found (UNBOXING-228 S-33, run 2)
"""CipherWard's notes on the S-33 port (E-1725, UNBOXING-228 S-33, run 2), as tests.

- A wrapper such as coreforged-mcp.cmd is the buyer's own, not the bare name init used to write (finding 2).
- The fix ARGS_NOT_A_LIST prints says to keep the entry's env block, and still prints no value (finding 3).
- A number such as 1e400 would come back as Infinity, which Desktop's parser refuses: init refuses and leaves the file
  exactly as it was (finding 1, P6).
- Three drafts that were untrue or short: "as it is" for two files, the marker-only line, and the repair line.

Every file's contents are made up. The sentences are drafts for his yes, so the tests hold what each line names more than
its words.
"""
import json
import os
import sys
import types
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Claude Desktop's folders on Windows")

FAKE = "FAKE-NOT-A-SECRET-s33r2"
ARGS = types.SimpleNamespace(loadout=None, caller=None, print_only=False)
ABS = {"command": r"C:\abs\coreforged-mcp.exe", "args": ["run"]}
BARE = '{"command": "coreforged-mcp", "args": ["run"]}'


def _text(coreforged=BARE, extra=""):
    return '{\n  "mcpServers": {\n    "other": {"command": "npx"},\n    "coreforged": ' + coreforged + '\n  }' + extra + "\n}\n"


def _machine(tmp_path, monkeypatch):
    roaming, local, work = tmp_path / "roaming", tmp_path / "local", tmp_path / "work"
    for folder in (roaming, local, work):
        folder.mkdir()
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.chdir(work)
    return roaming, local


def _with_launcher(tmp_path, monkeypatch) -> Path:
    """A launcher in this Python's scripts folders, the first place init looks."""
    folder = tmp_path / "scripts"
    folder.mkdir()
    launcher = folder / cli._LAUNCHER_FILE
    launcher.write_text("", encoding="utf-8")
    launcher.chmod(0o755)
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [str(folder)], raising=False)
    return launcher


def _with_only_this_python(tmp_path, monkeypatch) -> None:
    """No launcher anywhere, and the package installed in this Python: init's fallback, this Python with -m."""
    monkeypatch.setenv("PATH", str(tmp_path / "nothing-here"))
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [], raising=False)
    monkeypatch.setattr(cli, "_runs_as_a_module", lambda: True, raising=False)


def _config(roaming: Path, text: str) -> Path:
    config = roaming / "Claude" / "claude_desktop_config.json"
    config.parent.mkdir(exist_ok=True)
    config.write_bytes(text.encode("utf-8"))
    return config


def _init(capsys, args=ARGS):
    code = cli._init_client("claude-desktop", args)
    said = capsys.readouterr()
    return types.SimpleNamespace(code=code, out=said.out, err=said.err, both=said.out + said.err)


# --- finding 2: a wrapper is not the bare launcher ------------------------------------------------------------------------

@pytest.mark.parametrize("command", ["coreforged-mcp", "coreforged-mcp.exe", "Coreforged-MCP.EXE"])
def test_the_bare_name_with_or_without_exe_is_the_bare_launcher(command):
    assert cli._bare_launcher(command)


@pytest.mark.parametrize("command", ["coreforged-mcp.cmd", "coreforged-mcp.bat", "Coreforged-MCP.PS1", "coreforged-mcp.py",
                                     "coreforged-mcp.exe.cmd", r"C:\tools\coreforged-mcp.exe", "uvx", "", None])
def test_a_wrapper_a_folder_or_another_command_is_not(command):
    assert not cli._bare_launcher(command)


def test_the_repair_leaves_a_cmd_wrapper_entry_alone():
    assert cli._with_absolute_command(_text('{"command": "coreforged-mcp.cmd", "args": ["run"]}'), dict(ABS)) is None


@windows_only
def test_init_keeps_a_buyers_cmd_wrapper_and_never_calls_it_the_bare_name(tmp_path, monkeypatch, capsys):
    roaming, _ = _machine(tmp_path, monkeypatch)
    _with_launcher(tmp_path, monkeypatch)
    raw = _text('{"command": "coreforged-mcp.cmd", "args": ["run"]}')
    config = _config(roaming, raw)
    said = _init(capsys)
    assert said.code == 0 and "already configured" in said.out
    assert "bare name" not in said.both
    assert config.read_bytes() == raw.encode("utf-8") and os.listdir(config.parent) == [config.name], "no change, no copy"


@windows_only
def test_init_still_repairs_the_bare_exe_and_says_so(tmp_path, monkeypatch, capsys):
    roaming, _ = _machine(tmp_path, monkeypatch)
    launcher = _with_launcher(tmp_path, monkeypatch)
    config = _config(roaming, _text('{"command": "coreforged-mcp.exe", "args": ["run"]}'))
    said = _init(capsys)
    assert said.code == 0 and "bare name" in said.out and str(launcher) in said.out
    assert json.loads(config.read_text(encoding="utf-8"))["mcpServers"]["coreforged"]["command"] == str(launcher)


# --- finding 3: the fix for args that aren't a list keeps the env ---------------------------------------------------------

@windows_only
def test_the_args_that_arent_a_list_line_says_to_keep_the_env_block_and_prints_no_value(tmp_path, monkeypatch, capsys):
    roaming, _ = _machine(tmp_path, monkeypatch)
    _with_only_this_python(tmp_path, monkeypatch)
    raw = _text('{"command": "coreforged-mcp", "args": "run", "env": {"COREFORGED_CALLER": "%s"}}' % FAKE)
    config = _config(roaming, raw)
    said = _init(capsys)
    assert said.code == 1 and config.read_bytes() == raw.encode("utf-8")
    assert '"env"' in said.out and "keep" in said.out, "it says to keep the entry's env block"
    assert '"env": {' not in said.out, "and the entry it prints carries none"
    assert FAKE not in said.both, "no value of the entry's env is printed"


# --- finding 1, P6: a number that would come back as Infinity -------------------------------------------------------------

def test_the_rewrite_refuses_a_number_json_cannot_write_back():
    for bad in (float("inf"), float("-inf"), float("nan")):
        with pytest.raises(cli._NumberTooBig):
            cli._dumped({"n": bad}, "{}\n")
    assert issubclass(cli._NumberTooBig, cli._CannotMerge), "every writer that leaves a file it can't edit leaves this one"


def test_the_repair_refuses_a_file_that_holds_1e400_and_never_writes_infinity():
    with pytest.raises(cli._NumberTooBig):
        cli._with_absolute_command(_text(extra=',\n  "n": 1e400'), dict(ABS))


def test_the_other_rewrites_keep_every_value():
    out = cli._with_absolute_command(_text(extra=',\n  "n": 1e300, "k": {"a": 1, "a": 2}, "s": "\\u00e9"'), dict(ABS))
    data = json.loads(out)
    assert data["n"] == 1e300 and data["k"] == {"a": 2} and data["s"] == "\u00e9"
    assert data["mcpServers"]["coreforged"]["command"] == ABS["command"]


@windows_only
@pytest.mark.parametrize("coreforged", [BARE, None], ids=["repair", "add"])
def test_init_refuses_such_a_file_and_leaves_it_byte_for_byte(tmp_path, monkeypatch, capsys, coreforged):
    roaming, _ = _machine(tmp_path, monkeypatch)
    _with_launcher(tmp_path, monkeypatch)
    if coreforged:
        raw = _text(extra=',\n  "n": 1e400')
    else:
        raw = '{\n  "mcpServers": {\n    "other": {"command": "npx"}\n  },\n  "n": 1e400\n}\n'
    config = _config(roaming, raw)
    said = _init(capsys)
    assert said.code == 1
    assert str(config) in said.both and "number" in said.both, "it names the file and the reason"
    assert "Infinity" not in said.both
    assert config.read_bytes() == raw.encode("utf-8") and os.listdir(config.parent) == [config.name], "no change, no copy"


@windows_only
def test_a_caller_over_such_a_file_leaves_it_byte_for_byte_too(tmp_path, monkeypatch, capsys):
    roaming, _ = _machine(tmp_path, monkeypatch)
    launcher = _with_launcher(tmp_path, monkeypatch)
    raw = _text(coreforged=json.dumps({"command": str(launcher), "args": ["run"]}), extra=',\n  "n": 1e400')
    config = _config(roaming, raw)
    said = _init(capsys, types.SimpleNamespace(loadout=None, caller="team", print_only=False))
    assert said.code == 1
    assert config.read_bytes() == raw.encode("utf-8") and os.listdir(config.parent) == [config.name]
    assert "Infinity" not in said.both


# --- the drafts that were untrue or short ---------------------------------------------------------------------------------

def _desktop_folders(roaming: Path, local: Path, passed_over: int) -> None:
    """Claude-Data holds the file init picks; ``passed_over`` of the Store and classic folders hold configs it passes."""
    (local / "Claude-Data" / "claude_pzs8sxrjxfjjc").mkdir(parents=True)
    store = local / "Packages" / "Claude_pzs8sxrjxfjjc" / "LocalCache" / "Roaming" / "Claude"
    store.mkdir(parents=True)
    classic = roaming / "Claude"
    classic.mkdir()
    for folder in (store, classic)[:passed_over] if passed_over < 2 else (store, classic):
        (folder / "claude_desktop_config.json").write_text("{}\n", encoding="utf-8")


@windows_only
@pytest.mark.parametrize("passed_over, phrase", [(1, "as it is"), (2, "as they are")])
def test_the_which_file_line_says_as_it_is_for_one_file_and_as_they_are_for_two(tmp_path, monkeypatch, capsys, passed_over,
                                                                              phrase):
    roaming, local = _machine(tmp_path, monkeypatch)
    _with_launcher(tmp_path, monkeypatch)
    _desktop_folders(roaming, local, passed_over)
    said = _init(capsys)
    line = next(line for line in said.out.splitlines() if "more than one config file" in line)
    assert said.code == 0 and line.endswith(f"{phrase}."), line
    other = "as they are" if passed_over == 1 else "as it is"
    assert other not in line


@windows_only
def test_the_marker_only_line_says_how_to_find_the_file_desktop_reads(tmp_path, monkeypatch, capsys):
    roaming, _ = _machine(tmp_path, monkeypatch)
    _with_launcher(tmp_path, monkeypatch)
    folder = roaming / "Claude"
    folder.mkdir()
    (folder / ".user-data-left.1").write_text("made up\n", encoding="utf-8")
    said = _init(capsys)
    assert said.code == 1 and "init wrote nothing" in said.out
    assert "Settings" in said.out and "Developer" in said.out and "Edit Config" in said.out
    assert os.listdir(folder) == [".user-data-left.1"]


@windows_only
def test_the_repair_line_names_only_the_command_when_a_launcher_was_found(tmp_path, monkeypatch, capsys):
    roaming, _ = _machine(tmp_path, monkeypatch)
    launcher = _with_launcher(tmp_path, monkeypatch)
    _config(roaming, _text())
    said = _init(capsys)
    line = next(line for line in said.out.splitlines() if "bare name" in line)
    assert str(launcher) in line and "in front of" not in line and " -m " not in line


@windows_only
def test_the_repair_line_names_the_words_it_puts_in_front_of_the_args_when_it_falls_back_to_dash_m(tmp_path, monkeypatch,
                                                                                                 capsys):
    roaming, _ = _machine(tmp_path, monkeypatch)
    _with_only_this_python(tmp_path, monkeypatch)
    config = _config(roaming, _text())
    said = _init(capsys)
    line = next(line for line in said.out.splitlines() if "bare name" in line)
    words = " ".join([*(["-P"] if sys.version_info >= (3, 11) else []), "-m", cli._CLI_MODULE])
    assert said.code == 0 and f"in front of its args" in line and words in line, line
    entry = json.loads(config.read_text(encoding="utf-8"))["mcpServers"]["coreforged"]
    assert " ".join(entry["args"][:-1]) == words, "and that is what it put there"
