"""CipherWard's recheck of the S-33 port (E-1732, UNBOXING-228 S-33, run 3), as tests.

- With --caller or --loadout, an existing entry beside a number such as 1e400 is refused with INIT_NUMBER_TOO_BIG, the
  reason it has and not the can't-edit one, and the file is left byte for byte with no copy (note 2).
- The fix ARGS_NOT_A_LIST prints is only the "command" and "args" its line says to change, so a buyer who pastes it keeps
  the entry's env (note 3).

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

FAKE = "FAKE-NOT-A-SECRET-s33r3"
PLAIN = types.SimpleNamespace(loadout=None, caller=None, print_only=False)


def _text(coreforged, extra=""):
    return '{\n  "mcpServers": {\n    "other": {"command": "npx"},\n    "coreforged": ' + coreforged + "\n  }" + extra + "\n}\n"


def _machine(tmp_path, monkeypatch):
    roaming, local, work = tmp_path / "roaming", tmp_path / "local", tmp_path / "work"
    for folder in (roaming, local, work):
        folder.mkdir()
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.chdir(work)
    return roaming


def _with_launcher(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "scripts"
    folder.mkdir()
    launcher = folder / cli._LAUNCHER_FILE
    launcher.write_text("", encoding="utf-8")
    launcher.chmod(0o755)
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [str(folder)], raising=False)
    return launcher


def _config(roaming: Path, text: str) -> Path:
    config = roaming / "Claude" / "claude_desktop_config.json"
    config.parent.mkdir(exist_ok=True)
    config.write_bytes(text.encode("utf-8"))
    return config


def _init(capsys, args=PLAIN):
    code = cli._init_client("claude-desktop", args)
    said = capsys.readouterr()
    return types.SimpleNamespace(code=code, out=said.out, err=said.err, both=said.out + said.err)


@windows_only
@pytest.mark.parametrize("args", [types.SimpleNamespace(loadout=None, caller="team", print_only=False),
                                  types.SimpleNamespace(loadout="analytics", caller=None, print_only=False)],
                         ids=["caller", "loadout"])
def test_a_caller_or_a_loadout_beside_a_huge_number_gets_the_number_line_and_no_copy(tmp_path, monkeypatch, capsys, args):
    roaming = _machine(tmp_path, monkeypatch)
    launcher = _with_launcher(tmp_path, monkeypatch)
    raw = _text(json.dumps({"command": str(launcher), "args": ["run"]}), extra=',\n  "n": 1e400')
    config = _config(roaming, raw)
    said = _init(capsys, args)
    assert said.code == 1
    assert cli.INIT_NUMBER_TOO_BIG.format(path=str(config)) in said.err, "it gives the reason it has: the number"
    assert config.read_bytes() == raw.encode("utf-8") and os.listdir(config.parent) == [config.name], "no change, no copy"
    assert "Infinity" not in said.both


@windows_only
def test_the_args_fix_prints_only_the_command_and_args_it_says_to_change(tmp_path, monkeypatch, capsys):
    roaming = _machine(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", str(tmp_path / "nothing-here"))
    monkeypatch.setattr(cli, "_own_scripts_folders", lambda: [], raising=False)
    monkeypatch.setattr(cli, "_runs_as_a_module", lambda: True, raising=False)
    raw = _text('{"command": "coreforged-mcp", "args": "run", "env": {"COREFORGED_CALLER": "%s"}}' % FAKE)
    config = _config(roaming, raw)
    said = _init(capsys)
    assert said.code == 1 and config.read_bytes() == raw.encode("utf-8")
    assert '"coreforged": {' not in said.out, "not the whole entry, which a buyer would paste over its env"
    printed = json.loads("{" + said.out[said.out.rindex('"command": '):] + "}")
    assert sorted(printed) == ["args", "command"]
    assert os.path.normcase(printed["command"]) == os.path.normcase(os.path.abspath(sys.executable))
    assert printed["args"] == [*(["-P"] if sys.version_info >= (3, 11) else []), "-m", cli._CLI_MODULE, "run"]
    assert '"env"' in said.out and "keep" in said.out, "the line still says to keep the env block"
    assert FAKE not in said.both, "and no value of the entry's env is printed"
