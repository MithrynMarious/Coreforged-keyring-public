"""UNBOXING-228 S-21, the merge of bullets 10 to 12: `call <tool>` at the terminal when no ready product's plugin.json
names the tool.

Digital Analytics Manager's plugin.json lists no tools, so `call` can't tell from the manifests that one of its tools is
its. When no ready product's plugin.json names the called tool, `call` docks every ready product, as `tools` does, and
then calls: the tool is found when a ready product has it. When a ready product's plugin.json does name the tool, only
that product docks, as before. A product that isn't ready (not claimed here, or not installed) never docks, and a tool
the gateway already has docks nothing.

Each case runs the command line as a child under a scratch home with no loadout, so the gateway docks the KeyRing
alone, and reads what the run docked from the KeyRing's ledger. Every name and shard here is made up.
"""
import json

import pytest

from coreforged_mcp import cfmcp_terminal as terminal

from terminal_fixtures import first_run_done, home_of, project_of, run_cli, write_entry

DAM, PMM = "digital-analytics", "paid-media"
SLUGS = {DAM: "digital-analytics-manager", PMM: "paid-media-manager"}
TOOLS = {DAM: "dam_s21_fallback", PMM: "pmm_s21_fallback"}
SHARD = "7a3c91e5" * 8  # made up: 64 hex characters
SERVER = '''from mcp.server.fastmcp import FastMCP

mcp = FastMCP({name!r})


@mcp.tool()
def {tool}() -> str:
    """Says which product answered."""
    return {name!r} + " answered"
'''


def install(home, name: str, names_its_tool: bool) -> None:
    """A made-up copy of ``name`` installed as the buyer's own, with one tool. Its plugin.json lists that tool, as Paid
    Media's lists its tools, only when ``names_its_tool``: Digital Analytics Manager's lists none."""
    folder = home / ".coreforged" / "plugins" / name
    folder.mkdir(parents=True)
    manifest = {"name": name, "version": "9.0.0", "description": f"A made-up copy of {name}", "type": "native",
                "module": "server", "mcp_attr": "mcp", "requires": ["keyring"]}
    if names_its_tool:
        manifest["structure"] = {"tools": [TOOLS[name]]}
    (folder / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "server.py").write_text(SERVER.format(name=name, tool=TOOLS[name]), encoding="utf-8")


def claim(home, *names: str) -> None:
    """A licence for each of ``names`` claimed here, as identity.json keeps it."""
    products = {SLUGS[name]: {"shard": SHARD, "email_masked": "", "activated_at": "", "capabilities": []}
                for name in names}
    (home / ".coreforged" / "identity.json").write_text(json.dumps({"products": products}), encoding="utf-8")


def docked_by_the_run(home) -> list[str]:
    """The plugin of each dock the KeyRing's ledger holds, in order: none when nothing docked."""
    ledger = home / ".coreforged" / "keyring" / "checkout_ledger.jsonl"
    if not ledger.exists():
        return []
    lines = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [line["plugin"] for line in lines if line.get("status") == "docked"]


@pytest.fixture
def scene(tmp_path):
    """A scratch home and project whose entry names no loadout, with the welcome already shown."""
    home, project = home_of(tmp_path), project_of(tmp_path)
    first_run_done(home)
    write_entry(project, {})
    return home, project


def test_call_docks_a_ready_product_whose_plugin_json_lists_no_tools_and_calls_its_tool(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    claim(home, DAM)
    called = run_cli(home, project, "call", TOOLS[DAM], "{}")
    assert (called.returncode, called.stdout) == (0, "digital-analytics answered\n"), called.stderr
    assert docked_by_the_run(home) == [DAM]


def test_call_docks_every_ready_product_when_no_plugin_json_names_the_tool(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    install(home, PMM, names_its_tool=True)
    claim(home, DAM, PMM)
    called = run_cli(home, project, "call", TOOLS[DAM], "{}")
    assert (called.returncode, called.stdout) == (0, "digital-analytics answered\n"), called.stderr
    assert sorted(docked_by_the_run(home)) == [DAM, PMM], "every ready product, as `tools` docks them"


def test_call_docks_only_the_product_whose_plugin_json_names_the_tool(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    install(home, PMM, names_its_tool=True)
    claim(home, DAM, PMM)
    called = run_cli(home, project, "call", TOOLS[PMM], "{}")
    assert (called.returncode, called.stdout) == (0, "paid-media answered\n"), called.stderr
    assert docked_by_the_run(home) == [PMM], "one product, not every ready one"


def test_call_never_docks_a_product_that_is_not_ready(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)  # installed here, never claimed
    install(home, PMM, names_its_tool=True)
    claim(home, PMM)
    refused = run_cli(home, project, "call", TOOLS[DAM], "{}")
    assert refused.returncode == 1 and refused.stdout == ""
    assert terminal.UNKNOWN_TOOL.format(name=TOOLS[DAM]) in refused.stderr
    assert DAM not in docked_by_the_run(home)


def test_call_with_nothing_ready_docks_nothing_and_says_the_tool_is_unknown(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)  # installed here, never claimed
    refused = run_cli(home, project, "call", TOOLS[DAM], "{}")
    assert refused.returncode == 1 and refused.stdout == ""
    assert terminal.UNKNOWN_TOOL.format(name=TOOLS[DAM]) in refused.stderr
    assert docked_by_the_run(home) == []


def test_call_of_a_tool_the_gateway_already_has_docks_nothing(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    claim(home, DAM)
    called = run_cli(home, project, "call", "coreforged_status", "{}")
    assert called.returncode == 0, called.stderr
    assert json.loads(called.stdout)["docked_list"]["ready_to_dock"] == [DAM], "still ready, so not docked"
    assert docked_by_the_run(home) == []
