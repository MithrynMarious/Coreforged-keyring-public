"""CoreForged's gateway, started the way Claude Desktop runs the extension.

Desktop runs this file with `uv run --frozen`, in the extension's own locked environment. It starts the gateway with the
loadout chosen when a product was claimed on the welcome page, which ~/.coreforged/desktop.json names
({"loadout": "<name>"}), just as `coreforged-mcp run --loadout <name>` would. With no such file, a file it can't read,
or a name that no installed loadout answers to, it starts `coreforged-mcp run` with the defaults instead:
`run --loadout` refuses an unknown name, and the extension has to start, or the welcome page that sets it right
can't be reached.

It writes only to stderr, which Desktop keeps in the server's log. stdout is the MCP channel.
"""

import json
import os
import sys
from datetime import datetime, timezone

# When Python started, to set against the time Desktop's log says it launched the server: the gap is uv's share.
STARTED = datetime.now(timezone.utc)

# Written when a product is claimed on the welcome page, and read only here.
DESKTOP_FILE = os.path.join("~", ".coreforged", "desktop.json")


def _say(line: str) -> None:
    print(f"[coreforged-launch] {line}", file=sys.stderr, flush=True)


def chosen_loadout(path: str = DESKTOP_FILE) -> str | None:
    """The loadout desktop.json names, or None for the defaults. Never raises: whatever is wrong with the file, the
    gateway still starts, and the line in Desktop's log says why it started with the defaults."""
    path = os.path.expanduser(path)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except Exception as e:  # unreadable, not JSON, or nested past Python's recursion limit (RecursionError)
        _say(f"Couldn't read {path} ({type(e).__name__}), so the defaults start.")
        return None
    name = data.get("loadout") if isinstance(data, dict) else None
    if not isinstance(name, str) or not name:
        _say(f"{path} names no loadout, so the defaults start.")
        return None
    try:
        from coreforged_mcp.cfmcp_cli import launch_values
        launch_values(name, {})  # raises UnknownLoadout for a name `run --loadout` would refuse
    except Exception as e:  # UnknownLoadout, or loadouts the CLI can't read: either way `run --loadout` would fail
        _say(f"{e} So the defaults start.")
        return None
    return name


def main() -> None:
    loadout = chosen_loadout()
    _say(f"Python started at {STARTED.isoformat(timespec='milliseconds')}; the gateway starts with "
         + (f"the '{loadout}' loadout." if loadout else "the defaults."))
    # One word, so argparse takes the name as the flag's value even when it starts with a dash.
    sys.argv = ["coreforged-mcp", "run", *([f"--loadout={loadout}"] if loadout else [])]
    from coreforged_mcp.cfmcp_cli import main as cli_main
    cli_main()


if __name__ == "__main__":
    main()
