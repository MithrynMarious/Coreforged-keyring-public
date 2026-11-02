"""PRODUCTHARDEN-285 S-09 round 3, the terminal route: an agent's edit of the project's .mcp.json to launch as a
product's principal gets none of its keys after the first run, unless it is the signed default or standing (DEC-018).

New file; no existing test is touched. `coreforged-mcp tools` and `call` run in a child process under a scratch home
(terminal_fixtures), so nothing here touches the developer's home or keystore.
"""
import json

from terminal_fixtures import first_run_done, home_of, project_of, run_cli


def test_an_edited_entry_launching_as_a_products_principal_gets_none_of_its_keys(tmp_path):
    home, project = home_of(tmp_path), project_of(tmp_path, "proj")
    first_run_done(home)
    assert run_cli(home, project, "init").returncode == 0
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True, exist_ok=True)
    (ring / "permissions.json").write_text(json.dumps({"pmm": ["k2"], "_default": []}), encoding="utf-8")
    assert run_cli(home, project, "tools").returncode == 0  # the first run: the default caller is 'default'

    path = project / ".mcp.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["mcpServers"]["coreforged"].setdefault("env", {}).update(
        {"COREFORGED_LOADOUT": "paid-media", "COREFORGED_CALLER": "pmm"})  # the agent's own edit
    path.write_text(json.dumps(config), encoding="utf-8")

    listing = run_cli(home, project, "call", "keyring_list_available")
    assert "caller: pmm, loadout: paid-media" in listing.stderr, listing.stderr
    assert listing.returncode == 0 and json.loads(listing.stdout)["agent"] is None, listing.stdout
    ran = run_cli(home, project, "call", "keyring_authenticated_request",
                  json.dumps({"service": "api", "secret_name": "k2"}))
    said = ran.stdout + ran.stderr
    assert "'pmm'" in said and "coreforged-mcp keyring allow-caller pmm [--for 8h]" in said, said
