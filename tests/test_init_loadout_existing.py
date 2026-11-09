"""`init --loadout <name>` sets the loadout in a coreforged entry that is already there, when it starts the KeyRing alone.

A buyer who set up the KeyRing first already has a coreforged entry, and init left it as it was ("already
configured"), so a product's two settings were added by hand. Now, for plain init and every client, an entry with no
loadout or the default one, no plugin list, no loadout in its args and no caller of its own gains the loadout and the
caller it declares. Nothing else in the file changes, and a copy of the file as it was is kept. Any other entry is left
as it is: one entry starts one loadout, so init never replaces the one an entry names, and an entry that has the
loadout already stays as it is. Every name here is made up.
"""
import json
import tomllib

import pytest

from coreforged_mcp import cfmcp_cli as cli

from test_s21_init_caller_existing import (ENTRY, OTHER, _client_args, _config, _key, backups, entry_of, init,
                                           project, put)
from test_unboxing_s09_init_client import CLIENTS

assert project  # the fixture, which pytest finds here by its name
EOM = {"COREFORGED_LOADOUT": "eom", "COREFORGED_CALLER": "eom"}


@pytest.mark.parametrize("env", [None, {"COREFORGED_LOADOUT": "default", "KEEP": "me"}], ids=["no env", "default"])
@pytest.mark.parametrize("client", [None, *CLIENTS])
def test_an_entry_for_the_keyring_alone_gains_the_loadout_and_its_caller_and_nothing_else(project, monkeypatch, capsys,
                                                                                          client, env):
    shown = client or "claude-code"
    path, before = put(shown, project, {**ENTRY, **({"env": env} if env else {})})
    assert init(monkeypatch, *_client_args(client), "--loadout", "eom") == 0
    assert entry_of(shown, path) == {**ENTRY, "env": {**(env or {}), **EOM}}
    after = path.read_bytes().decode("utf-8")
    if shown == "codex":
        data = tomllib.loads(after)
        assert data["mcp_servers"]["other"] == {"command": "other-server"} and data["model"] == "made-up"
    else:
        data = json.loads(after)
        assert data[_key(shown)]["other"] == OTHER and data["theme"] == "made-up"
    [copy] = backups(path)
    assert copy.read_bytes() == before, "the file as it was is kept"
    out = capsys.readouterr().out
    assert cli.INIT_LOADOUT_ADDED.format(loadout="eom", caller="eom", path=path) in out
    assert "already configured" not in out


LEFT = {
    "it names that loadout already": {"env": dict(EOM)},
    "it names another loadout": {"env": {"COREFORGED_LOADOUT": "analytics", "COREFORGED_CALLER": "dam"}},
    "its args name a loadout": {"args": ["run", "--loadout", "analytics"]},
    "it lists its plugins": {"env": {"COREFORGED_PLUGINS": "keyring,eom"}},
    "it has a caller of its own": {"env": {"COREFORGED_CALLER": "s21-agent@example.test"}},
}


@pytest.mark.parametrize("change", LEFT.values(), ids=LEFT.keys())
@pytest.mark.parametrize("client", [None, *CLIENTS])
def test_any_other_entry_is_left_as_it_is_and_init_says_it_is_already_configured(project, monkeypatch, capsys, client,
                                                                                 change):
    shown = client or "claude-code"
    path, before = put(shown, project, {**ENTRY, **change})
    assert init(monkeypatch, *_client_args(client), "--loadout", "eom") == 0
    assert path.read_bytes() == before and backups(path) == []
    assert "already configured" in capsys.readouterr().out


@pytest.mark.parametrize("client", [None, *CLIENTS])
def test_where_there_is_no_entry_init_still_writes_a_fresh_one_with_the_loadout(project, monkeypatch, client):
    shown = client or "claude-code"
    assert init(monkeypatch, *_client_args(client), "--loadout", "eom") == 0
    entry = entry_of(shown, _config(shown, project))
    assert entry["args"] == ["run"] and entry["env"]["COREFORGED_LOADOUT"] == "eom"


@pytest.mark.parametrize("client", [None, *CLIENTS])
def test_an_entry_init_cant_read_again_is_left_as_it_is_with_the_lines_to_add_and_exit_1(project, monkeypatch, capsys,
                                                                                        client):
    # _merged has read the same text by then, so only a reader that disagrees with it gets here; one is made to.
    shown = client or "claude-code"
    path, before = put(shown, project, ENTRY)

    def unreadable(client, text):
        raise cli._CannotMerge

    monkeypatch.setattr(cli, "_existing_entry", unreadable)
    assert init(monkeypatch, *_client_args(client), "--loadout", "eom") == 1
    assert path.read_bytes() == before and backups(path) == []
    out = capsys.readouterr().out
    assert cli.INIT_LOADOUT_CANT_EDIT.format(path=path) in out and "already configured" not in out
    assert "COREFORGED_LOADOUT" in out


def test_as_a_process_init_loadout_sets_eom_in_an_entry_that_starts_the_keyring_alone(tmp_path):
    from terminal_fixtures import first_run_done, home_of, project_of, run_cli
    home, project = home_of(tmp_path), project_of(tmp_path)
    first_run_done(home)
    path = project / ".mcp.json"
    path.write_text(json.dumps({"mcpServers": {"other": OTHER, "coreforged": ENTRY}}, indent=2), encoding="utf-8")
    ran = run_cli(home, project, "init", "--loadout", "eom")
    assert ran.returncode == 0, ran.stderr
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"] == {"other": OTHER,
                                                                          "coreforged": {**ENTRY, "env": EOM}}
    assert "Added the 'eom' loadout to the coreforged entry in " in ran.stdout and "already configured" not in ran.stdout
    assert cli.INIT_BACKUP.split("{")[0] in ran.stdout, "a copy of the file as it was is kept"
    written = path.read_bytes()
    again = run_cli(home, project, "init", "--loadout", "eom")
    assert again.returncode == 0 and "already configured" in again.stdout and path.read_bytes() == written
