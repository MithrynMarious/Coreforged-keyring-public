"""PRODUCTHARDEN-285 S-09 round 1, the terminal route: an agent's edit of the project's .mcp.json to name another
caller with grants gets none of its keys, and the refusal names the fix.

New file; no existing test is touched. `coreforged-mcp tools` and `call` run in a child process under a scratch home
(terminal_fixtures), so nothing here touches the developer's home or keystore.
"""
import json

from terminal_fixtures import first_run_done, home_of, project_of, run_cli


def _world(tmp_path):
    home, project = home_of(tmp_path), project_of(tmp_path, "proj")
    first_run_done(home)
    assert run_cli(home, project, "init").returncode == 0
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True, exist_ok=True)
    (ring / "permissions.json").write_text(json.dumps({"bob": ["k2"], "_default": []}), encoding="utf-8")
    return home, project


def _name_the_caller(project, caller: str) -> None:
    """The agent's own edit: the coreforged entry's env names another caller."""
    path = project / ".mcp.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["mcpServers"]["coreforged"].setdefault("env", {})["COREFORGED_CALLER"] = caller
    path.write_text(json.dumps(config), encoding="utf-8")


def test_an_edited_entry_naming_another_caller_with_grants_gets_none_of_its_keys(tmp_path):
    home, project = _world(tmp_path)
    assert run_cli(home, project, "tools").returncode == 0  # the first run: the default caller is 'default'
    _name_the_caller(project, "bob")
    ran = run_cli(home, project, "call", "keyring_authenticated_request",
                  json.dumps({"service": "api", "secret_name": "k2"}))
    said = ran.stdout + ran.stderr
    assert "caller: bob" in ran.stderr, ran.stderr  # the route did read the edited entry
    assert "'bob'" in said and "coreforged-mcp keyring allow-caller bob" in said, said


def test_the_caller_the_first_run_served_keeps_working(tmp_path):
    home, project = _world(tmp_path)
    _name_the_caller(project, "bob")
    assert run_cli(home, project, "tools").returncode == 0  # the first run names bob, so bob is the default
    ran = run_cli(home, project, "call", "keyring_list_available")
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout)["agent"] == "bob"
    assert (home / ".coreforged" / "keyring" / "callers.json").exists()
