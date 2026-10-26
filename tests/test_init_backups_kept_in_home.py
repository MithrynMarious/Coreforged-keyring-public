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


@pytest.mark.parametrize("client", ["claude-desktop"])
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
    path, before = without_coreforged("claude-desktop", project)
    target.write_bytes(before)
    islink, realpath = os.path.islink, os.path.realpath
    monkeypatch.setattr(os.path, "islink", lambda p: Path(p) == path or islink(p))
    monkeypatch.setattr(os.path, "realpath", lambda p, **k: str(target) if Path(p) == path else realpath(p, **k))
    assert init(monkeypatch, "--client", "claude-desktop") == 0
    assert path.read_bytes() == before, "the link itself isn't replaced"
    assert "coreforged" in json.loads(target.read_text(encoding="utf-8"))["mcpServers"]
    assert sorted(child.name for child in target.parent.iterdir()) == ["mcp.json"], "no copy beside the file"
    [copy] = kept("claude-desktop")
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



# --- links in the path: a project file stays in the project, and a linked folder counts as a link -------------------

def link_folder(link: Path, target: Path) -> None:
    """``link`` as a link to the folder ``target``: a junction on Windows, which needs no privilege, else a symlink."""
    target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


@pytest.mark.parametrize("client", ["cursor", "vscode", "zed"])
def test_a_project_file_in_a_folder_linked_outside_the_project_is_left_as_it_is(project, monkeypatch, tmp_path, capsys,
                                                                                client):
    path = _config(client, project)
    outside = tmp_path / "outside"
    link_folder(path.parent, outside)
    (outside / path.name).write_text(json.dumps({"theme": "made-up", _key(client): {"other": OTHER}}, indent=2),
                                     encoding="utf-8")
    before = (outside / path.name).read_bytes()
    assert init(monkeypatch, "--client", client) == 1
    assert (outside / path.name).read_bytes() == before, "the file outside the project is left as it is"
    assert sorted(child.name for child in outside.iterdir()) == [path.name] and kept(client) == []
    out = capsys.readouterr().out
    assert cli.INIT_OUTSIDE_PROJECT.format(path=path, key=_key(client)) in out and '"coreforged"' in out


@pytest.mark.parametrize("argv", [[], ["--client", "claude-code"]], ids=["plain init", "claude-code"])
def test_a_mcp_json_that_leads_outside_the_project_is_left_as_it_is(project, monkeypatch, tmp_path, capsys, argv):
    # Windows makes a file link only in Developer Mode or for an administrator, so here .mcp.json is a stand-in, a
    # file that os.path resolves to one outside the project.
    path, before = without_coreforged("claude-code", project)
    outside = tmp_path / "outside" / ".mcp.json"
    outside.parent.mkdir()
    outside.write_bytes(before)
    realpath = os.path.realpath
    monkeypatch.setattr(os.path, "realpath", lambda p, **k: str(outside) if Path(p) == path else realpath(p, **k))
    assert init(monkeypatch, *argv) == 1
    assert path.read_bytes() == before and outside.read_bytes() == before and kept("claude-code") == []
    assert cli.INIT_OUTSIDE_PROJECT.format(path=path, key="mcpServers") in capsys.readouterr().out


@pytest.mark.parametrize("client", ["codex", "claude-desktop"])
def test_a_machine_wide_file_in_a_linked_folder_keeps_its_copy_under_backups(project, monkeypatch, tmp_path, client):
    path = _config(client, project)
    repo = tmp_path / "dotfiles" / path.parent.name
    link_folder(path.parent, repo)
    text = TOML if client == "codex" else json.dumps({"theme": "made-up", "mcpServers": {"other": OTHER}}, indent=2)
    (repo / path.name).write_text(text, encoding="utf-8")
    before = (repo / path.name).read_bytes()
    assert init(monkeypatch, "--client", client) == 0
    assert "coreforged" in (repo / path.name).read_text(encoding="utf-8"), "written through the linked folder"
    assert sorted(child.name for child in repo.iterdir()) == [path.name], "no copy in the folder it links to"
    [copy] = kept(client)
    assert copy.read_bytes() == before


# --- the backups folders' modes, and which project each copy came from ------------------------------------------------

def test_backups_folders_that_already_exist_are_made_their_owners_alone_again(project, monkeypatch):
    backups = Path(os.path.expanduser("~")) / ".coreforged" / "backups"
    (backups / "cursor").mkdir(parents=True)
    changed, chmod = [], os.chmod

    def chmodding(path, mode, *args, **kwargs):
        changed.append((Path(path).name, mode))
        return chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "chmod", chmodding)
    without_coreforged("cursor", project)
    assert init(monkeypatch, "--client", "cursor") == 0
    assert ("backups", 0o700) in changed and ("cursor", 0o700) in changed, changed


@pytest.mark.skipif(os.name == "nt", reason="POSIX's modes; on Windows the profile's ACL keeps the folder to its user")
def test_on_posix_backups_folders_made_0755_before_come_out_0700(project, monkeypatch):
    backups = Path(os.path.expanduser("~")) / ".coreforged" / "backups"
    (backups / "cursor").mkdir(parents=True)
    os.chmod(backups, 0o755)
    os.chmod(backups / "cursor", 0o755)
    without_coreforged("cursor", project)
    assert init(monkeypatch, "--client", "cursor") == 0
    assert (backups.stat().st_mode & 0o777, (backups / "cursor").stat().st_mode & 0o777) == (0o700, 0o700)


def test_a_project_files_copy_is_named_for_its_project(project, monkeypatch):
    import hashlib
    import re
    without_coreforged("cursor", project)
    assert init(monkeypatch, "--client", "cursor") == 0
    [copy] = kept("cursor")
    tag = hashlib.sha256(os.path.normcase(os.path.abspath(os.getcwd())).encode("utf-8")).hexdigest()[:8]
    assert re.fullmatch(rf"mcp\.json\.coreforged-\d{{8}}T\d{{6}}Z\.{re.escape(project.name)}-{tag}\.bak", copy.name), copy


@pytest.mark.parametrize("client", ["cursor", "vscode", "zed"])
def test_a_project_file_in_a_folder_linked_inside_the_project_is_written_through(project, monkeypatch, client):
    path = _config(client, project)
    inside = project / "shared" / "settings"
    link_folder(path.parent, inside)
    (inside / path.name).write_text(json.dumps({"theme": "made-up", _key(client): {"other": OTHER}}, indent=2),
                                    encoding="utf-8")
    before = (inside / path.name).read_bytes()
    assert init(monkeypatch, "--client", client) == 0
    assert "coreforged" in json.loads((inside / path.name).read_text(encoding="utf-8"))[_key(client)]
    real, plain = os.path.normcase(os.path.realpath(path.parent)), os.path.normcase(str(path.parent))
    assert os.path.samefile(path.parent, inside) and real != plain, "the folder is still a link to the same folder"
    assert sorted(child.name for child in inside.iterdir()) == [path.name], "no copy left in the project"
    [copy] = kept(client)
    assert copy.read_bytes() == before
