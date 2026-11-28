"""Helpers for the terminal route's tests (EPIC-UNBOXING-228 S-08).

A scratch project and home, the command line run as a child (`coreforged-mcp ...`), and the gateway run as a child the
way an MCP client starts it and spoken to over a real stdio connection, so a result of the terminal route can be set
beside the result of the MCP route for the same project.

Everything runs under a scratch home, and every key, token and store in it is made up. A child gets the checkout's
src/ and nothing of the developer's environment that a test does not name (checkout_fixtures.child_env).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import anyio

from checkout_fixtures import NO_WINDOW, SRC, child_env

# What a shell could hold that the gateway must never see (the variables the module docstring of cfmcp_terminal names).
POISON = {
    "COREFORGED_CALLER": "_admin",
    "COREFORGED_LOADOUT": "paid-media",
    "COREFORGED_PLUGINS": "keyring",
    "KEYRING_DEFAULT_CALLER": "claudecode",
    "KEYRING_SECRET_STORE": "planted-store.json",
    "KEYRING_NODE_DIR": "C:\\planted\\nodejs",
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "HTTP_PROXY": "http://127.0.0.1:9",
    "SSL_CERT_FILE": "planted-ca.pem",
    "SSL_CERT_DIR": "planted-ca-dir",
    "SUPABASE_BIN": "planted-supabase",
}

PROBE_PLUGIN = '''\
import os
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("s08-probe")


@mcp.tool()
def probe_env(names: list[str]) -> dict:
    """Which of these environment variables the gateway process holds."""
    return {name: os.environ.get(name) for name in names}


@mcp.tool()
def probe_boom() -> dict:
    """Always fails."""
    raise ValueError("boom")
'''


def home_of(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / ".coreforged").mkdir(parents=True, exist_ok=True)
    return home


def first_run_done(home: Path) -> None:
    """The welcome has been shown, as it has for any machine that ran a command before the one under test."""
    (home / ".coreforged").mkdir(parents=True, exist_ok=True)
    (home / ".coreforged" / ".first_run_complete").write_text("1\n", encoding="utf-8")


def project_of(tmp_path: Path, name: str = "proj") -> Path:
    project = tmp_path / name
    project.mkdir(parents=True, exist_ok=True)
    return project


def write_entry(project: Path, env: dict | None, key: str = "coreforged", **more) -> Path:
    """The project's .mcp.json with a `coreforged` entry as `init` writes one, whatever env says (None writes no env)."""
    entry = {"command": "coreforged-mcp", "args": ["run"], **more}
    if env is not None:
        entry["env"] = env
    path = project / ".mcp.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data.setdefault("mcpServers", {})[key] = entry
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def install_probe(home: Path) -> None:
    """A user plugin that reports the gateway process's environment and fails on request."""
    folder = home / ".coreforged" / "plugins" / "s08-probe"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plugin.json").write_text(json.dumps({
        "name": "s08-probe", "version": "0.0.1", "description": "a test probe", "type": "native",
        "module": "server", "mcp_attr": "mcp"}), encoding="utf-8")
    (folder / "server.py").write_text(PROBE_PLUGIN, encoding="utf-8")


# Both routes run with the same string hash seed. DAM's journey lists its active and blocked paths in a set's order, which
# changes from one process to the next, so two runs of the one route would differ without it and a comparison would say nothing.
HASH_SEED = "0"

# The tests' own sitecustomize.py, and nothing else: a child this module or test_s21_catalog starts gets it first on
# its PYTHONPATH while the shared fixture (conftest.py) has the release pin empty in the test's own process.
PIN_EMPTIED = Path(__file__).resolve().parent / "pin_emptied"


def pin_emptied(env: dict) -> dict:
    """``env`` for a child that reads the release pin as this test's process does. Under the shared fixture the pin is
    empty here, and tests/pin_emptied then goes first on the child's PYTHONPATH: its sitecustomize.py empties the
    child's pin once the child imports the kit check. A test marked release_pin, or one that pins a key of its own,
    has a pin here, and its child keeps the pin as committed. child_env itself is left as it is."""
    from coreforged_mcp import cfmcp_kit_signature as kit
    if kit.RELEASE_PUBLIC_KEY:
        return env
    env = dict(env)
    env["PYTHONPATH"] = os.pathsep.join([str(PIN_EMPTIED)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    return env


def run_cli(home: Path, project: Path, *args: str, drop=(), **env) -> subprocess.CompletedProcess:
    """`coreforged-mcp <args>` run in ``project`` as a child, with ``env`` added to the child's environment."""
    return subprocess.run(
        [sys.executable, "-m", "coreforged_mcp.cfmcp_cli", *args], cwd=str(project), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=240,
        env=pin_emptied(child_env(home, drop=drop, PYTHONIOENCODING="utf-8", PYTHONHASHSEED=HASH_SEED, **env)))


def entry_env_of(project: Path) -> dict:
    """The env block of the project's `coreforged` entry, which is what a client hands the gateway it starts."""
    data = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))
    return dict(data["mcpServers"]["coreforged"].get("env") or {})


def entry_args_of(project: Path) -> list:
    """The args of the project's `coreforged` entry, which a client passes the command it starts."""
    data = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))
    return list(data["mcpServers"]["coreforged"].get("args") or [])


def mcp_params(home: Path, project: Path):
    """How a client starts the gateway for this project's entry: the entry's command, args and env block, which the SDK
    puts
    over its default environment. That environment holds nothing of this test's, so the block carries
    COREFORGED_NO_BROWSER
    too (wb56): a gateway that reached a page without it opened a real browser on 2026-11-27."""
    from mcp import StdioServerParameters
    # The entry's command is the coreforged-mcp console script, and this checkout's module stands in for it.
    return StdioServerParameters(
        command=sys.executable, args=["-m", "coreforged_mcp.cfmcp_cli", *entry_args_of(project)], cwd=str(project),
        env=pin_emptied({**entry_env_of(project), "PYTHONPATH": str(SRC), "PYTHONHASHSEED": HASH_SEED,
                         "HOME": str(home), "USERPROFILE": str(home), **NO_WINDOW}))


def _over_mcp(home: Path, project: Path, work):
    """Start the gateway as a client starts it for this project's entry (the entry's command, args and env block, over
    the SDK's default environment) and run ``work(session)`` against it over a real stdio connection."""
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    # The welcome prints to stdout on a machine's first command, which would not be the MCP route's doing.
    first_run_done(home)
    params = mcp_params(home, project)

    async def go():
        with open(home / "mcp-route.err", "w", encoding="utf-8") as errlog:
            async with stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    return await work(session)

    return anyio.run(go)


def text_of(result) -> str:
    """What a client shows the model of a result: the content's text blocks."""
    return "\n".join(block.text for block in result.content if block.type == "text")


def mcp_route(home: Path, project: Path, calls: list[tuple[str, dict]]) -> list[tuple[str, bool]]:
    """(text, is_error) for each call, made over a real stdio connection to the gateway the project's entry starts."""

    async def work(session):
        answers = []
        for name, arguments in calls:
            result = await session.call_tool(name, arguments)
            answers.append((text_of(result), bool(result.isError)))
        return answers

    return _over_mcp(home, project, work)


def mcp_tool_meta(home: Path, project: Path) -> dict:
    """{tool name: its _meta} as a client lists them over a real stdio connection."""

    async def work(session):
        return {tool.name: tool.meta for tool in (await session.list_tools()).tools}

    return _over_mcp(home, project, work)


def mcp_tools(home: Path, project: Path) -> dict[str, str]:
    """{tool name: description} as a client lists them over a real stdio connection."""

    async def work(session):
        return {tool.name: tool.description or "" for tool in (await session.list_tools()).tools}

    return _over_mcp(home, project, work)
