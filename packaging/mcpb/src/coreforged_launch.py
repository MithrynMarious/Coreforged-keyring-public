"""CoreForged's gateway, started the way Claude Desktop runs the extension.

Desktop runs this file with `uv run --frozen`, in the extension's own locked environment. It starts the gateway as
`coreforged-mcp run` with no loadout, so the gateway docks the KeyRing and the products the buyer has claimed and
installed, from the list in ~/.coreforged/docked.json, as every other `coreforged-mcp run` with no loadout does.

The gateway runs in this process, which inherits whatever environment Desktop was started with. Four variables would
change what it docks and whom its KeyRing serves, and the extension's manifest sets none of them, so they are removed
before the gateway starts and Desktop's gateway behaves the same on every machine.

It writes only to stderr, which Desktop keeps in the server's log. stdout is the MCP channel.
"""

import os
import sys
from datetime import datetime, timezone

# When Python started, to set against the time Desktop's log says it launched the server: the gap is uv's share.
STARTED = datetime.now(timezone.utc)

# COREFORGED_LOADOUT and COREFORGED_PLUGINS take the gateway out of list mode; COREFORGED_CALLER and
# KEYRING_DEFAULT_CALLER name a caller the KeyRing would serve, and reach the process of any plugin the gateway proxies.
NOT_FROM_THE_ENVIRONMENT = ("COREFORGED_LOADOUT", "COREFORGED_PLUGINS", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER")


def _say(line: str) -> None:
    print(f"[coreforged-launch] {line}", file=sys.stderr, flush=True)


def main() -> None:
    _say(f"Python started at {STARTED.isoformat(timespec='milliseconds')}; the gateway starts as `coreforged-mcp run`, "
         "with no loadout.")
    removed = [name for name in NOT_FROM_THE_ENVIRONMENT if os.environ.pop(name, None) is not None]
    if removed:
        # DRAFT: this line waits for the wording pass.
        _say(f"Removed from the environment, so the gateway starts without them: {', '.join(removed)}.")
    sys.argv = ["coreforged-mcp", "run"]
    from coreforged_mcp.cfmcp_cli import main as cli_main
    cli_main()


if __name__ == "__main__":
    main()
