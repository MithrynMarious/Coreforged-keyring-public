"""UNBOXING-228 S-21, the merge of bullets 10 to 12: `call <tool>` at the terminal when no ready product's plugin.json
names the tool.

Digital Analytics Manager's plugin.json lists no tools, so `call` can't tell from the manifests that one of its tools is
its. When a ready product's plugin.json names the called tool, only that product docks. When none does, `call` docks the
ready products whose plugin.json lists no tools at all, which can't say, and then calls: the tool is found when one of
them has it. A product that lists its tools (Paid Media) never docks for a tool it doesn't name, so a typo docks only the
products that can't say. A product that isn't ready (not claimed here, or not installed) never docks, and a tool the
gateway already has docks nothing.

Each case runs the command line as a child under a scratch home with no loadout, so the gateway docks the KeyRing
alone, and reads what the run docked from the KeyRing's ledger. Every name and shard here is made up.
"""
import json

import pytest

from coreforged_mcp import cfmcp_terminal as terminal

from terminal_fixtures import first_run_done, home_of, project_of, run_cli, write_entry
import signed_standing as signed  # S-14k: the signed home a buyer has once item 4 holds standing yeses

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


def install(home, name: str, names_its_tool: bool, structure: dict | None = None) -> None:
    """A made-up copy of ``name`` installed as the buyer's own, with one tool. Its plugin.json lists that tool, as Paid
    Media's lists its tools, only when ``names_its_tool``: Digital Analytics Manager's lists none. ``structure``, when
    given, is the plugin.json's "structure" as it is, whatever it lists."""
    folder = home / ".coreforged" / "plugins" / name
    folder.mkdir(parents=True)
    manifest = {"name": name, "version": "9.0.0", "description": f"A made-up copy of {name}", "type": "native",
                "module": "server", "mcp_attr": "mcp", "requires": ["keyring"]}
    if names_its_tool:
        manifest["structure"] = {"tools": [TOOLS[name]]}
    if structure is not None:
        manifest["structure"] = structure
    (folder / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "server.py").write_text(SERVER.format(name=name, tool=TOOLS[name]), encoding="utf-8")


def claim(home, *names: str) -> None:
    """A licence for each of ``names`` claimed here, as identity.json keeps it."""
    products = {SLUGS[name]: {"shard": SHARD, "email_masked": "", "activated_at": "", "capabilities": []}
                for name in names}
    (home / ".coreforged" / "identity.json").write_text(json.dumps({"products": products}), encoding="utf-8")


def standing_yes(home, *names: str) -> None:
    """The user's standing yes for each of ``names``, as cfmcp_docked.allow keeps it, so `call` docks them as an agent
    does (bullet 14a)."""
    given = {name: {"since": "2026-10-18T19:35:03+00:00", "by": "menu"} for name in names}
    (home / ".coreforged" / "agent_dock.json").write_text(json.dumps({"version": 2, "products": given}),
                                                          encoding="utf-8")
    signed.sign(home)  # S-14k: signed as allow signs it


def docked_by_the_run(home) -> list[str]:
    """The plugin of each dock the KeyRing's ledger holds, in order: none when nothing docked."""
    ledger = home / ".coreforged" / "keyring" / "checkout_ledger.jsonl"
    if not ledger.exists():
        return []
    lines = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [line["plugin"] for line in lines if line.get("status") == "docked"]


@pytest.fixture
def scene(tmp_path, monkeypatch):
    """A scratch home and project whose entry names no loadout, with the welcome already shown."""
    signed.set_up(monkeypatch)  # S-14k: the KeyRing's first run, as on a buyer's machine
    home, project = home_of(tmp_path), project_of(tmp_path)
    first_run_done(home)
    write_entry(project, {})
    return home, project


def test_call_docks_a_ready_product_whose_plugin_json_lists_no_tools_and_calls_its_tool(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    claim(home, DAM)
    standing_yes(home, DAM)
    called = run_cli(home, project, "call", TOOLS[DAM], "{}")
    assert (called.returncode, called.stdout) == (0, "digital-analytics answered\n"), called.stderr
    assert docked_by_the_run(home) == [DAM]


def test_call_docks_only_the_ready_products_that_list_no_tools_when_no_plugin_json_names_the_tool(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    install(home, PMM, names_its_tool=True)
    claim(home, DAM, PMM)
    standing_yes(home, DAM, PMM)
    called = run_cli(home, project, "call", TOOLS[DAM], "{}")
    assert (called.returncode, called.stdout) == (0, "digital-analytics answered\n"), called.stderr
    assert docked_by_the_run(home) == [DAM], "the product that can't say, and not Paid Media, which lists its tools"


def test_call_docks_only_the_product_whose_plugin_json_names_the_tool(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    install(home, PMM, names_its_tool=True)
    claim(home, DAM, PMM)
    standing_yes(home, DAM, PMM)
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


def test_a_typo_docks_only_the_ready_products_that_cant_say_which_tools_are_theirs(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    install(home, PMM, names_its_tool=True)
    claim(home, DAM, PMM)
    standing_yes(home, DAM, PMM)
    refused = run_cli(home, project, "call", "s21_no_such_tool", "{}")
    assert refused.returncode == 1 and refused.stdout == ""
    assert terminal.UNKNOWN_TOOL.format(name="s21_no_such_tool") in refused.stderr
    assert docked_by_the_run(home) == [DAM], "the product that can't say docked; Paid Media, which lists its tools, didn't"


def test_a_product_that_lists_its_tools_never_docks_for_a_tool_it_doesnt_name(scene):
    home, project = scene
    install(home, PMM, names_its_tool=True)
    claim(home, PMM)
    standing_yes(home, PMM)
    refused = run_cli(home, project, "call", TOOLS[DAM], "{}")
    assert refused.returncode == 1 and refused.stdout == ""
    assert terminal.UNKNOWN_TOOL.format(name=TOOLS[DAM]) in refused.stderr
    assert docked_by_the_run(home) == []


@pytest.mark.parametrize("structure", [{}, {"tools": []}], ids=["no tools key", "an empty list"])
def test_a_plugin_json_that_lists_no_tools_in_any_shape_cant_say_so_it_docks_for_a_tool_nobody_names(scene, structure):
    home, project = scene
    install(home, DAM, names_its_tool=False, structure=structure)
    claim(home, DAM)
    standing_yes(home, DAM)
    called = run_cli(home, project, "call", TOOLS[DAM], "{}")
    assert (called.returncode, called.stdout) == (0, "digital-analytics answered\n"), called.stderr
    assert docked_by_the_run(home) == [DAM]


def test_every_ready_product_that_cant_say_docks_not_just_the_first(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    install(home, PMM, names_its_tool=False, structure={})  # Paid Media's, with its tools left out
    claim(home, DAM, PMM)
    standing_yes(home, DAM, PMM)
    called = run_cli(home, project, "call", TOOLS[DAM], "{}")
    assert (called.returncode, called.stdout) == (0, "digital-analytics answered\n"), called.stderr
    assert sorted(docked_by_the_run(home)) == [DAM, PMM]


def test_call_of_a_tool_the_gateway_already_has_docks_nothing(scene):
    home, project = scene
    install(home, DAM, names_its_tool=False)
    claim(home, DAM)
    standing_yes(home, DAM)
    called = run_cli(home, project, "call", "coreforged_status", "{}")
    assert called.returncode == 0, called.stderr
    assert json.loads(called.stdout)["docked_list"]["ready_to_dock"] == [DAM], "still ready, so not docked"
    assert docked_by_the_run(home) == []
