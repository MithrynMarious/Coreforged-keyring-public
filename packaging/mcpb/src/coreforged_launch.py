"""CoreForged's gateway, started the way Claude Desktop runs the extension.

Desktop runs this file with `uv run --frozen`, in the extension's own locked environment. It starts the gateway as
`coreforged-mcp run` with no loadout, so the gateway docks the KeyRing and the products the buyer has claimed and
installed, from the list in ~/.coreforged/docked.json, as every other `coreforged-mcp run` with no loadout does.

It writes only to stderr, which Desktop keeps in the server's log. stdout is the MCP channel.
"""

import sys
from datetime import datetime, timezone

# When Python started, to set against the time Desktop's log says it launched the server: the gap is uv's share.
STARTED = datetime.now(timezone.utc)


def _say(line: str) -> None:
    print(f"[coreforged-launch] {line}", file=sys.stderr, flush=True)


def main() -> None:
    _say(f"Python started at {STARTED.isoformat(timespec='milliseconds')}; the gateway starts as `coreforged-mcp run`, "
         "with no loadout.")
    sys.argv = ["coreforged-mcp", "run"]
    from coreforged_mcp.cfmcp_cli import main as cli_main
    cli_main()


if __name__ == "__main__":
    main()
