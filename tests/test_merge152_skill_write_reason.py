"""install-plugin's skills: a skill the disk refuses after the plugin is in place. The install still ends well, with
exit 0, and each skill that wasn't installed is said, with why, in plain words: no traceback, no path under the home
folder, and its name only when it is a plain name, so no skill file can word the line.

The fault is raised where the skill's file is opened for writing, whatever the writer calls it: SKILL.md itself, or a
temporary file beside it that is then moved into place.

Safety: "~" points at a scratch home under tmp_path, and every fault is raised by the test, never by the disk.
"""
from __future__ import annotations

import builtins
import errno
import importlib.util
import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
PLUGIN = "m152-plugin"


@pytest.fixture
def home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".coreforged" / "plugins").mkdir(parents=True)
    (home / ".claude" / "skills").mkdir(parents=True)
    real = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser",
                        lambda p: str(home) + p[1:] if p == "~" or p.startswith(("~/", "~\\")) else real(p))
    return home


def _cli():
    spec = importlib.util.spec_from_file_location("_m152_reason_cli", SRC / "cfmcp_cli.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _zip(tmp_path, names):
    path = tmp_path / "m152.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("plugin/plugin.json", json.dumps({
            "name": PLUGIN, "version": "0.1.0", "type": "native", "module": "server", "mcp_attr": "mcp",
            "default": False, "license_required": False}))
        zf.writestr("plugin/server.py", "# m152\n")
        for number, name in enumerate(names):
            zf.writestr(f"skills/s{number}.md", f"---\nname: {name}\ndescription: m152\n---\nm152\n")
    return path


def _refuse_writes(monkeypatch, error, folder=None):
    """Every open for writing of a skill's file, or only of the one in ``folder``, raises ``error``."""
    real_open = builtins.open

    def refusing(file, mode="r", *args, **kwargs):
        if isinstance(file, (str, os.PathLike)) and any(flag in mode for flag in "wxa+"):
            path = os.fspath(file)
            if os.path.basename(path).startswith("SKILL.md") and (
                    folder is None or os.path.basename(os.path.dirname(path)) == folder):
                raise error
        return real_open(file, mode, *args, **kwargs)
    monkeypatch.setattr(builtins, "open", refusing)


def _install(cli, monkeypatch, zip_path) -> int:
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "install-plugin", str(zip_path)])
    try:
        cli.main()
    except SystemExit as exited:
        return exited.code if isinstance(exited.code, int) else (1 if exited.code else 0)
    return 0


REFUSALS = {
    "permission": (PermissionError(errno.EACCES, "Permission denied"), "permission denied"),
    "full": (OSError(errno.ENOSPC, "No space left on device"), "full"),
    "other": (OSError(errno.EIO, "Input/output error"), "refused"),
}


@pytest.mark.parametrize("kind", list(REFUSALS))
def test_a_skill_the_disk_refuses_is_named_with_its_reason_and_the_install_ends_well(home, tmp_path, monkeypatch,
                                                                                       capsys, kind):
    error, reason = REFUSALS[kind]
    cli = _cli()
    _refuse_writes(monkeypatch, error)
    code = _install(cli, monkeypatch, _zip(tmp_path, ["m152-skill"]))
    out, err = capsys.readouterr()
    said = out + err
    assert code == 0, said
    assert (home / ".coreforged" / "plugins" / PLUGIN).is_dir(), said
    named = [line for line in said.splitlines() if "'m152-skill'" in line]
    assert named and any(reason in line.lower() for line in named), said
    assert "Traceback" not in said and "Errno" not in said, said
    assert str(home) not in said, said
    assert os.listdir(home / ".claude" / "skills") == [], said


def test_only_the_skill_the_disk_refuses_is_named_as_not_installed(home, tmp_path, monkeypatch, capsys):
    cli = _cli()
    _refuse_writes(monkeypatch, PermissionError(errno.EACCES, "Permission denied"), folder="m152-refused")
    code = _install(cli, monkeypatch, _zip(tmp_path, ["m152-kept", "m152-refused"]))
    out, err = capsys.readouterr()
    said = out + err
    assert code == 0, said
    named = [line for line in said.splitlines() if "'m152-refused'" in line]
    assert named and any("permission denied" in line.lower() for line in named), said
    assert not [line for line in said.splitlines() if "'m152-kept'" in line and "permission" in line.lower()], said
    assert os.listdir(home / ".claude" / "skills") == ["m152-kept"], said


def test_a_refused_skill_whose_name_isnt_plain_is_said_but_never_named(home, tmp_path, monkeypatch, capsys):
    cli = _cli()
    _refuse_writes(monkeypatch, PermissionError(errno.EACCES, "Permission denied"))
    code = _install(cli, monkeypatch, _zip(tmp_path, ["m152 spaced"]))
    out, err = capsys.readouterr()
    said = out + err
    assert code == 0, said
    assert "m152 spaced" not in said, said
    assert any("permission denied" in line.lower() for line in said.splitlines()), said


def test_a_skill_named_as_the_fixed_word_is_said_but_never_named(home, tmp_path, monkeypatch, capsys):
    cli = _cli()
    code = _install(cli, monkeypatch, _zip(tmp_path, ["this product"]))
    out, err = capsys.readouterr()
    said = out + err
    assert code == 0, said
    assert "'this product'" not in said, said
    assert any("skill" in line.lower() and "name" in line.lower() for line in said.splitlines()), said
    assert os.listdir(home / ".claude" / "skills") == [], said
