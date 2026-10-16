"""CoreForged's gateway, started the way Claude Desktop runs the extension.

Desktop runs this file with `uv run --frozen`, in the extension's own locked environment. It starts the gateway as
`coreforged-mcp run` with no loadout, so the gateway docks the KeyRing and the products the buyer has claimed and
installed, from the list in ~/.coreforged/docked.json, as every other `coreforged-mcp run` with no loadout does.

The gateway runs in this process, which inherits whatever environment Desktop was started with. Four variables would
change what it docks and whom its KeyRing serves, and the extension's manifest sets none of them, so they are removed
before the gateway starts and Desktop's gateway behaves the same on every machine.

The one caller it takes is the buyer's own: the extension's optional Agent name setting, which the manifest passes as
COREFORGED_DESKTOP_CALLER. When the setting is a name keys can be granted to, by the CLI's rule for a caller, it becomes
COREFORGED_CALLER. The setting stays in the environment, so the gateway's status can say when it wasn't used.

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

# The Agent name setting, as the manifest passes it. An optional field left empty may reach the server as its
# placeholder, unsubstituted, which is read as empty.
AGENT_NAME = "COREFORGED_DESKTOP_CALLER"
AGENT_NAME_UNSET = "${user_config.agent_name}"
# DRAFT: this line waits for the wording pass.
AGENT_NAME_REFUSED = "The Agent name in the extension's settings isn't a name keys can be granted to, so it isn't used."


def _say(line: str) -> None:
    print(f"[coreforged-launch] {line}", file=sys.stderr, flush=True)


def take_the_agent_name() -> None:
    """Set COREFORGED_CALLER from the Agent name setting when the name passes the CLI's rule for a caller, the rule a
    grant is made under. The setting stays in the environment, stripped and with the placeholder made empty, so the
    gateway's status, which sets it beside COREFORGED_CALLER, says it wasn't used only when it wasn't. A name the rule
    refuses is never written out: the setting may hold anything."""
    from coreforged_mcp.cfmcp_cli import _CALLER_NAME, _NOT_A_CALLER
    name = os.environ.get(AGENT_NAME, "").strip()
    if name == AGENT_NAME_UNSET:
        name = ""
    if AGENT_NAME in os.environ:
        os.environ[AGENT_NAME] = name
    if not name:
        return
    if _CALLER_NAME.match(name) and name.lower() not in _NOT_A_CALLER:
        os.environ["COREFORGED_CALLER"] = name
    else:
        _say(AGENT_NAME_REFUSED)


def main() -> None:
    _say(f"Python started at {STARTED.isoformat(timespec='milliseconds')}; the gateway starts as `coreforged-mcp run`, "
         "with no loadout.")
    removed = [name for name in NOT_FROM_THE_ENVIRONMENT if os.environ.pop(name, None) is not None]
    if removed:
        # DRAFT: this line waits for the wording pass.
        _say(f"Removed from the environment, so the gateway starts without them: {', '.join(removed)}.")
    take_the_agent_name()
    sys.argv = ["coreforged-mcp", "run"]
    from coreforged_mcp.cfmcp_cli import main as cli_main
    cli_main()


if __name__ == "__main__":
    main()
