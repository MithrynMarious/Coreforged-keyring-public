"""init keeps its copy of a project-folder file under ~/.coreforged/backups, and writes a linked file through its link.

A project's own file (.mcp.json, .cursor/mcp.json, .vscode/mcp.json or .zed/settings.json) can hold keys and sit in a
repo, where `git add .` would pick up a copy kept beside it. So that copy goes under the owner's
~/.coreforged/backups/<client>, in folders made for their owner alone. Claude Desktop's and Codex's files keep their
copy beside them, as before. A config file that is a link stays a link: init writes the file it points to, and keeps
that file's copy under ~/.coreforged/backups too, since a linked file can be anywhere, such as a repo of dotfiles.
Every name here is made up.
"""
import json
import os
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli

from test_s21_init_caller_existing import OTHER, _config, _key, init, project, put

assert project  # the fixture, which pytest finds here by its name
TOML = 'model = "made-up"\n\n[mcp_servers.other]\ncommand = "other-server"\n'


def kept(client: str) -> list[Path]:
    """The copies init kept under ~/.coreforged/backups for ``client``."""
    return sorted((Path(os.path.expanduser("~")) / ".coreforged" / "backups" / client).glob("*.coreforged-*.bak"))


def without_coreforged(client: str, project: Path) -> tuple[Path, bytes]:
    """The client's file, holding the other server and no coreforged entry, so init adds one and keeps a copy."""
    text = TOML if client == "codex" else json.dumps({"theme": "made-up", _key(client): {"other": OTHER}}, indent=2)
    return put(client, project, {}, text=text)


@pytest.mark.parametrize("client", ["claude-code", "cursor", "vscode", "zed"])
def test_a_project_files_copy_is_kept_under_coreforged_backups_and_none_beside_it(project, monkeypatch, capsys, client):
    path, before = without_coreforged(client, project)
    assert init(monkeypatch, "--client", client) == 0
    assert "coreforged" in json.loads(path.read_text(encoding="utf-8"))[_key(client)]
    assert sorted(child.name for child in path.parent.iterdir()) == [path.name], "nothing beside it"
    [copy] = kept(client)
    assert copy.read_bytes() == before and cli.INIT_BACKUP.format(path=copy) in capsys.readouterr().out


@pytest.mark.parametrize("client", ["claude-desktop", "codex"])
def test_claude_desktops_and_codexs_files_keep_their_copy_beside_them(project, monkeypatch, client):
    path, before = without_coreforged(client, project)
    assert init(monkeypatch, "--client", client) == 0
    [copy] = sorted(path.parent.glob(path.name + ".coreforged-*.bak"))
    assert copy.read_bytes() == before and kept(client) == []


def test_the_backups_folders_are_made_for_their_owner_alone(project, monkeypatch):
    made, mkdir = [], os.mkdir

    def making(path, mode=0o777, *args, **kwargs):
        made.append((Path(path).name, mode))
        return mkdir(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "mkdir", making)
    without_coreforged("cursor", project)
    assert init(monkeypatch, "--client", "cursor") == 0
    assert ("backups", 0o700) in made and ("cursor", 0o700) in made, made


@pytest.mark.skipif(os.name == "nt", reason="POSIX's modes; on Windows the profile's ACL keeps the folder to its user")
def test_on_posix_the_backups_folders_are_0700_under_the_usual_umask(project, monkeypatch):
    umask = os.umask(0o022)
    try:
        without_coreforged("cursor", project)
        assert init(monkeypatch, "--client", "cursor") == 0
    finally:
        os.umask(umask)
    backups = Path(os.path.expanduser("~")) / ".coreforged" / "backups"
    assert (backups.stat().st_mode & 0o777, (backups / "cursor").stat().st_mode & 0o777) == (0o700, 0o700)


@pytest.mark.parametrize("client", ["cursor", "claude-desktop"])
def test_a_linked_config_stays_a_link_and_init_writes_the_file_it_points_to(project, monkeypatch, tmp_path, client):
    target = tmp_path / "dotfiles" / "mcp.json"
    target.parent.mkdir()
    target.write_text(json.dumps({"theme": "made-up", "mcpServers": {"other": OTHER}}, indent=2), encoding="utf-8")
    before = target.read_bytes()
    path = _config(client, project)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target, path)
    except OSError as e:  # Windows makes a link only in Developer Mode or for an administrator
        pytest.skip(f"this machine can't make a link ({type(e).__name__})")
    assert init(monkeypatch, "--client", client) == 0
    assert path.is_symlink() and os.path.samefile(path, target), "still a link to the same file"
    assert "coreforged" in json.loads(target.read_text(encoding="utf-8"))["mcpServers"]
    assert sorted(child.name for child in target.parent.iterdir()) == ["mcp.json"], "no copy beside the file"
    [copy] = kept(client)
    assert copy.read_bytes() == before


def test_a_link_is_written_through_where_this_machine_cant_make_one_too(project, monkeypatch, tmp_path):
    # Windows makes a real link only in Developer Mode or for an administrator, so here the link is a stand-in: the
    # config file reads as its target does, and os.path calls it a link to the target.
    target = tmp_path / "dotfiles" / "mcp.json"
    target.parent.mkdir()
    path, before = without_coreforged("cursor", project)
    target.write_bytes(before)
    islink, realpath = os.path.islink, os.path.realpath
    monkeypatch.setattr(os.path, "islink", lambda p: Path(p) == path or islink(p))
    monkeypatch.setattr(os.path, "realpath", lambda p, **k: str(target) if Path(p) == path else realpath(p, **k))
    assert init(monkeypatch, "--client", "cursor") == 0
    assert path.read_bytes() == before, "the link itself isn't replaced"
    assert "coreforged" in json.loads(target.read_text(encoding="utf-8"))["mcpServers"]
    assert sorted(child.name for child in target.parent.iterdir()) == ["mcp.json"], "no copy beside the file"
    [copy] = kept("cursor")
    assert copy.read_bytes() == before


def test_a_project_file_init_leaves_as_it_is_gets_no_copy_under_backups_either(project, monkeypatch, capsys):
    path, before = put("cursor", project, {"command": "coreforged-mcp", "args": ["run"]})
    assert init(monkeypatch, "--client", "cursor") == 0
    assert path.read_bytes() == before and "already configured" in capsys.readouterr().out
    assert kept("cursor") == [] and sorted(child.name for child in path.parent.iterdir()) == [path.name]


@pytest.mark.skipif(os.name != "nt", reason="on Mac and Linux a read-only file can still be replaced: its folder decides")
def test_a_project_file_init_cant_replace_leaves_no_copy_under_backups(project, monkeypatch):
    import stat
    path, before = without_coreforged("cursor", project)
    path.chmod(stat.S_IREAD)
    try:
        assert init(monkeypatch, "--client", "cursor") == 1
        assert path.read_bytes() == before and kept("cursor") == []
        assert sorted(child.name for child in path.parent.iterdir()) == [path.name], "no temporary file either"
    finally:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
