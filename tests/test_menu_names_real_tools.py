"""The post-success menu suggests only commands and tools that exist (LAUNCHTRAIN-266 S-04).

menu.py listed keyring_expiration_check, keyring_provision and keyring_drift_detect as KeyRing tools a customer
also had, after any sweep, health check or rotation. The KeyRing registers none of them, so a buyer who followed
the menu asked their agent for a tool that is not there. Every command the menu suggests is now either a
`coreforged-mcp` subcommand the CLI registers or a tool the KeyRing's server registers.

The two scans read the source (no import of the KeyRing, no network), so a rename in either place fails here.

Target: src/coreforged_mcp/menu.py
"""
import ast
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src" / "coreforged_mcp"
MENU = SRC / "cfmcp_menu.py"
KEYRING_SERVER = SRC / "plugins" / "keyring" / "cfkr_server.py"
CLI = SRC / "cfmcp_cli.py"

NOT_REGISTERED = ("keyring_expiration_check", "keyring_provision", "keyring_drift_detect")


def _registered_keyring_tools() -> set[str]:
    """Names of the functions the KeyRing's server decorates with @mcp.tool()."""
    tree = ast.parse(KEYRING_SERVER.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for deco in node.decorator_list:
                target = deco.func if isinstance(deco, ast.Call) else deco
                if isinstance(target, ast.Attribute) and target.attr == "tool":
                    names.add(node.name)
    return names


def _cli_subcommands() -> set[str]:
    """The first argument of every add_parser("...") call in cli.py."""
    tree = ast.parse(CLI.read_text(encoding="utf-8"))
    return {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_parser"
        and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)
    }


@pytest.fixture
def menu(tmp_path, monkeypatch):
    """menu.py loaded by path, with its usage file under a scratch home (COREFORGED_DIR is fixed at import)."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    spec = importlib.util.spec_from_file_location("_menu_names_test", MENU)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_scans_find_what_they_are_meant_to_find():
    """Positive controls: an empty scan would let every command pass."""
    tools = _registered_keyring_tools()
    assert {"keyring_list_available", "keyring_authenticated_request", "keyring_run_cli"} <= tools
    assert {"scan", "health", "rotate-key"} <= _cli_subcommands()
    assert not tools & set(NOT_REGISTERED)


def test_every_command_the_menu_suggests_exists(menu):
    tools, subcommands = _registered_keyring_tools(), _cli_subcommands()
    missing = []
    for entry in menu.KEYRING_TOOLS:
        command = entry["command"]
        if command.startswith("coreforged-mcp "):
            if command.split()[1] not in subcommands:
                missing.append(command)
        elif command not in tools:
            missing.append(command)
    assert missing == [], f"the menu suggests commands that do not exist: {missing}"


def test_the_menu_text_names_none_of_the_tools_that_do_not_exist(menu):
    text = MENU.read_text(encoding="utf-8")
    shown = menu.get_menu("sweep") + menu.thank_you_message()
    for name in NOT_REGISTERED:
        assert name not in text, name
        assert name not in shown, name
    assert "coreforged-mcp health" in shown  # the rendered menu is not empty
