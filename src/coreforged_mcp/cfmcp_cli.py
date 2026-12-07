"""CoreforgedMCP CLI — manage the gateway and plugins."""

import argparse
import contextlib
import json
import os
import re
import sys
import time

# The bundled loadouts, read directly by init: importing cfmcp_gateway.py docks every plugin. The buyer's own file,
# ~/.coreforged/loadouts.json, keeps its name; the gateway's carries the cfmcp_ prefix.
_BUNDLED_LOADOUTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cfmcp_loadouts.json")
# The plugins the gateway ships, read directly by `setup --plugin` for the same reason.
_BUNDLED_PLUGINS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins")
# A loadout's caller becomes COREFORGED_CALLER, so it must be a name a grant can go to
# (the keyring's intake refuses the same ones).
_CALLER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@+-]{0,127}$")
_NOT_A_CALLER = {"default", "_default", "admin", "_admin"}
# Commands whose stdout is the answer an agent reads. The first-run welcome would print ahead of it, and be marked
# as seen by a reader who is not the buyer, so these skip it and leave it for the next command the buyer runs. So does
# init --print, whose stdout is the entry, and which writes nothing, the welcome's marker included. install-bundle is
# here too: its closing lines give the one next step, and the welcome's own would come before them.
_KEEPS_STDOUT_CLEAN = ("run", "tools", "call", "install-bundle", "paid-media")
# Commands that start by giving, on the error stream, the note for an ARM64 Python on Windows (cfmcp_python_build). It
# is a warning: the command goes on.
_SHOWS_THE_X64_NOTE = ("claim", "status", "run")


def cmd_dock_yes(args) -> int:
    """`dock`, `dock-allow [--for]` and `dock-revoke`: the person's yes for an agent's dock, at a real terminal only
    (cfmcp_dock_request). In a window the menu opened (--wait-for-enter) it waits for Enter after its last line,
    whatever that line was, since such a window closes the moment its command ends."""
    from coreforged_mcp import cfmcp_dock_request as request
    asked = (args.command, args.product, getattr(args, "duration", None))
    if not getattr(args, "wait_for_enter", False):
        return request.ask_and_write(*asked)
    try:
        return request.ask_and_write(*asked)
    except Exception:  # its last line is then the error, which the window holds as well
        import traceback
        traceback.print_exc()
        return 1
    finally:
        request.wait_for_enter()


def _add_dock_commands(sub) -> None:
    """dock, dock-allow and dock-revoke. --wait-for-enter, which only a window the menu opens passes, stays out of
    their help."""
    # The help for dock, dock-allow and dock-revoke is fixed buyer text.
    for kind, text in (
            ("dock", "Let an agent dock PRODUCT once, after you confirm here (a real terminal only)"),
            ("dock-allow", "Let an agent dock PRODUCT whenever a task needs it, for good or for a set time with --for "
                           "(a real terminal only)"),
            ("dock-revoke", "End PRODUCT's standing yes, so an agent needs a new one (a real terminal only)")):
        dock_parser = sub.add_parser(kind, help=text, description=text)
        dock_parser.add_argument("product", metavar="PRODUCT", help="the product's plugin name, such as paid-media")
        if kind == "dock-allow":
            dock_parser.add_argument("--for", dest="duration", metavar="DURATION",
                                     help="keep the yes only this long, such as 8h, 30m or 2d")
        dock_parser.add_argument("--wait-for-enter", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("dock-keep", help="Keep the held standing yeses, so they count (a real terminal only)")
    sub.add_parser("dock-clear", help="Clear the held standing yeses, so an agent needs a new yes (a real terminal only)")


def _show_x64_note() -> None:
    """Print the note for an ARM64 Python on Windows to the error stream; under any other Python, print nothing."""
    from coreforged_mcp.cfmcp_python_build import x64_note
    note = x64_note()
    if note:
        print(note, file=sys.stderr)


def cmd_run(args):
    """Start the gateway server."""
    rc = _apply_loadout_flag(args)
    if rc:
        return rc
    from coreforged_mcp.cfmcp_gateway import gateway
    from coreforged_mcp import cfmcp_buyer
    cfmcp_buyer.GATEWAY_SERVES = True  # from here, the buyer's facts go only to products this gateway docked
    gateway.run()


def cmd_status(args):
    """Show gateway status without starting the server."""
    loadout_flag = getattr(args, "loadout", None)
    if loadout_flag:
        profiles = _load_all_loadouts()
        if loadout_flag not in profiles:
            available = ", ".join(sorted(profiles)) if profiles else "(none)"
            print(UNKNOWN_LOADOUT.format(name=loadout_flag, available=available), file=sys.stderr)
            return 1
        profile = profiles[loadout_flag]
        plugins = profile.get("plugins", []) if isinstance(profile, dict) else []
        caller = _loadout_caller(loadout_flag)
        print(f"CoreforgedMCP v{_get_version()}")
        print(f"Loadout '{loadout_flag}': {profile.get('description', '')}")
        print(f"Caller: {caller or '(none declared)'}")
        print(f"Plugins: {', '.join(plugins) if plugins else '(defaults)'}")
        return
    from coreforged_mcp.cfmcp_gateway import _discover_plugins, _loadouts, _load_loadouts, _out_of_date
    from coreforged_mcp.cfmcp_identity import format_all_identities_line
    _load_loadouts()
    registry = _discover_plugins()
    notes = _out_of_date(registry)  # a copy that is out of date, docked or not, and what it blocks (coreforged_status says the same)
    print(f"CoreforgedMCP v{_get_version()}")

    print(f"Identity: {format_all_identities_line()}")

    print(f"Discovered plugins: {len(registry)}")
    for name, manifest in registry.items():
        source = manifest.get("_source", "?")
        default = "default" if manifest.get("default") else "opt-in"
        print(f"  {name} ({source}, {default}): {manifest.get('description', '')}")
        for key in ("notice", "blocks", "install", "bundled"):
            if key in notes.get(name, {}):
                print(f"    {notes[name][key]}")
    if _loadouts:
        print(f"\nLoadouts: {len(_loadouts)}")
        for name, profile in _loadouts.items():
            print(f"  {name}: {profile.get('description', '')}")


def cmd_tools(args):
    """List the tools the project's coreforged entry docks, one line each (cfmcp_terminal.py)."""
    from coreforged_mcp.cfmcp_terminal import run_tools
    with _replace_unencodable_output():
        return run_tools()


def cmd_call(args):
    """Run one tool as the MCP route would and print its result (cfmcp_terminal.py)."""
    from coreforged_mcp.cfmcp_terminal import run_call
    with _replace_unencodable_output():
        return run_call(args.tool, args.arguments)


GATE_NAME_THE_STEP_DRAFT = 'Name which step you would like to answer or "--all" to answer every open question in one sitting.'
GATE_STEP_HELP_DRAFT = "Which step: the question's name your agent gives you, or sign_off"
GATE_ALL_HELP_DRAFT = "Answer every open question of the product in one sitting"


def cmd_gate(args):
    """Ask a gate question at the terminal, behind _at_a_terminal(). This is the owner's fallback: the AI asks in the chat
    first (WP04). With --all, every open question of the product in one sitting, each answer read back and one closing
    line at the end. A question that already has an answer shows it and asks before it changes (X-06)."""
    if getattr(args, "all", False):
        from coreforged_mcp.cfmcp_gate import run_sitting
        return run_sitting(args.product)
    if not args.gate:
        print(GATE_NAME_THE_STEP_DRAFT, file=sys.stderr)
        return 2
    from coreforged_mcp.cfmcp_gate import keeps_answer
    from coreforged_mcp.cfmcp_terminal import run_gate
    if keeps_answer(args.product, args.gate):
        return 0
    return run_gate(args.product, args.gate, args.path or "default")


def cmd_import_seeds(args):
    """Put a seed file's entries in a product's ledger as proposals, for the owner's own yes (cfmcp_terminal.run_import_seeds)."""
    from coreforged_mcp.cfmcp_terminal import run_import_seeds
    return run_import_seeds(args.product, args.file, args.property)


INIT_STANDING_LEAD_DRAFT = ("One more answer, so the first key you add works with no other command: confirm this name, the "
                            "one your AI app launches as.")
INIT_STANDING_NOT_YET_DRAFT = ("'{caller}' is not a standing caller yet. At a real terminal, run: coreforged-mcp keyring "
                         "allow-caller {caller}. Until then, once a key is granted to it, a launch that names it gets none "
                         "of its keys.")


# --- Paid Media's Google Ads changes, approved in the buyer's own terminal ------------------------------------------
# The lines these print and ask wait for the wording pass, each function's under the held mark.

def _paid_media_keyring():
    """(the KeyRing's module, Paid Media's manifest), found as the gateway's discovery finds them, with the KeyRing
    loaded in this process the way the gateway docks it: its folder on sys.path, its module
    _coreforged_plugin_keyring. None for either that can't be found."""
    import importlib.util
    from coreforged_mcp.cfmcp_gateway import _discover_plugins
    registry = _discover_plugins()
    keyring, paid_media = registry.get("keyring"), registry.get("paid-media")
    if keyring is None:
        return None, paid_media
    folder = keyring["_plugin_dir"]
    if folder not in sys.path:
        sys.path.insert(0, folder)
    spec = importlib.util.spec_from_file_location(
        "_coreforged_plugin_keyring", os.path.join(folder, f"{keyring.get('module', 'server')}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["_coreforged_plugin_keyring"] = module
    spec.loader.exec_module(module)
    return module, paid_media


def _ads_money(micros) -> str:
    """Micros as an amount, as the approval list shows one: 40000000 is 40.00."""
    whole, frac = divmod(int(micros), 1_000_000)
    return f"{whole}.{f'{frac:06d}'.rstrip('0').ljust(2, '0')}"


def _ads_amount_micros(amount: str) -> str | None:
    """An amount the buyer typed, such as "60" or "60.50", as micros; None for anything that isn't one above 0."""
    from decimal import Decimal, InvalidOperation
    try:
        micros = Decimal(amount) * 1_000_000
    except (InvalidOperation, ValueError):
        return None
    if not micros.is_finite() or micros != micros.to_integral_value() or not 0 < micros <= 2 ** 63 - 1:
        return None
    return str(int(micros))


def _ask_at_the_console(prompt: str, *, context: str = "") -> str:
    """The one way the CLI asks a yes or a number of a person at its terminal: input(prompt) with the question shown on the console the
    answer is read from, whatever stdout and stderr are (cfmcp_terminal.ask_at_the_console). ``context`` is what the command printed for
    the person to read first. Each caller has checked for a person at a terminal before it asks."""
    from coreforged_mcp import cfmcp_terminal
    return cfmcp_terminal.ask_at_the_console(prompt, context=context)


def _paid_media_apply(keyring, batch) -> int:
    # [needs his yes] what approving a batch prints and asks
    shown = keyring.ads_terminal_batch(batch)
    listed = shown.get("batch") if isinstance(shown, dict) else None
    if not (isinstance(listed, dict) and listed.get("id") == batch):
        print(f"error: {shown.get('error', 'Google did not pass this batch.')}", file=sys.stderr)
        return 1
    rows = listed.get("changes") or []
    shown = "\n".join([f"Paid Media's batch {batch}: {len(rows)} change{'' if len(rows) == 1 else 's'} to your Google Ads account.", "",
                       *(f"  {row}" for row in rows), "", *(str(line) for line in listed.get("footer") or []), ""]) + "\n"
    print(shown, end="")
    answer = _ask_at_the_console(f"Type yes, or the batch's code {batch}, to approve all of them. Anything else is a no: ",
                                 context=shown).strip()
    if answer not in ("yes", batch):
        print("Not approved. Nothing was sent.")
        return 1
    sent = keyring.ads_terminal_apply(batch)
    ledger = sent.get("ledger") if isinstance(sent, dict) else None
    if not isinstance(ledger, dict):
        print(f"error: {sent.get('error', 'nothing was sent.') if isinstance(sent, dict) else 'nothing was sent.'}",
              file=sys.stderr)
        return 1
    print(f"Sent. Google's read-back: {ledger.get('read_back')}.")
    return 0 if ledger.get("read_back") == "ok" else 1


def _paid_media_writes_on(keyring) -> int:
    # [needs his yes] what switching writes back on prints and asks
    if keyring.ads_writes() is True:
        print("Paid Media's Google Ads writes are already on.")
        return 0
    answer = _ask_at_the_console("Switch Paid Media's Google Ads writes back on? Each change still waits for your yes. "
                                 "Type yes: ").strip()
    if answer != "yes":
        print("Writes stay off.")
        return 1
    if keyring.ads_writes_on("tty"):
        print("Writes are on.")
        return 0
    print("error: writes couldn't be switched on.", file=sys.stderr)
    return 1


# [needs his yes] the two sentences below. The total counts every budget that isn't removed, paused
# campaigns included (LIVE_DAILY_QUERY), so the line before the prompt and the prompt itself say so.
DAILY_RUNNING_DRAFT = "Your account's daily budgets, paused campaigns included: {running}."
DAILY_PROMPT_DRAFT = ("New daily total, the most your account's daily budgets may add up to, such as 60 or 60.50. "
                      "Paused campaigns count, so it can't be less than the total above (press Enter to leave it): ")


def _paid_media_daily_total(keyring, version) -> int:
    # [needs his yes] what setting the daily total prints and asks, beside the two sentences above it
    if not isinstance(version, str):
        print("error: Paid Media's Google Ads API version couldn't be found. Install Paid Media again.", file=sys.stderr)
        return 1
    parts, current = keyring.ads_live_daily_parts(version), keyring.ads_daily_total()
    if not isinstance(parts, dict):
        running = "not readable from Google right now"
    elif parts.get("paid_media") is None:
        running = f"{_ads_money(parts['total'])} a day in all"
    else:
        running = (f"{_ads_money(parts['total'])} a day in all, {_ads_money(parts['paid_media'])} a day of it "
                   f"Paid Media's and {_ads_money(parts['others'])} a day your other budgets")
    shown = (DAILY_RUNNING_DRAFT.format(running=running) + "\n"
             + f"Paid Media's daily total: {_ads_money(current) + ' a day' if current else 'not set yet'}.\n")
    print(shown, end="")
    answer = _ask_at_the_console(DAILY_PROMPT_DRAFT, context=shown).strip()
    if not answer:
        print("The daily total stays as it is.")
        return 0
    micros = _ads_amount_micros(answer)
    if micros is None:
        print("error: that isn't an amount above 0, such as 60 or 60.50. Nothing was set.", file=sys.stderr)
        return 1
    result = keyring.ads_set_daily_total(micros, "tty", version)
    if not isinstance(result, dict) or result.get("error"):
        print(f"error: {(result or {}).get('error', 'the daily total could not be set.')}", file=sys.stderr)
        return 1
    print(f"The daily total is now {_ads_money(micros)} a day.")
    return 0


def cmd_paid_media(args):
    """Paid Media's Google Ads changes in the buyer's own terminal: apply a batch, switch writes back on, or set
    the daily total. Each asks the person at the terminal (cfmcp_terminal._at_a_terminal) and refuses a run with no person at a
    real terminal (an agent's shell, a pipe, a test runner). Code that runs as the owner can step around that check, as around any
    check in a process. Each answer goes to the KeyRing as the buyer's own (source tty)."""
    from coreforged_mcp import cfmcp_terminal as terminal
    # [needs his yes] what the command prints when it can't go on
    if not terminal._at_a_terminal():
        print("Run this in your own terminal, not through an agent: it asks for your yes.", file=sys.stderr)
        return 1
    keyring, paid_media = _paid_media_keyring()
    if keyring is None or not callable(getattr(keyring, "ads_terminal_batch", None)):
        print("The KeyRing in this install has no Google Ads writes. Update coreforged-mcp.", file=sys.stderr)
        return 1
    if args.pm_command == "apply":
        return _paid_media_apply(keyring, args.batch)
    if args.pm_command == "writes-on":
        return _paid_media_writes_on(keyring)
    if args.pm_command == "daily-total":
        return _paid_media_daily_total(keyring, ((paid_media or {}).get("google_ads") or {}).get("api_version"))
    print("Say which: apply <batch>, writes-on or daily-total.", file=sys.stderr)
    return 1


def cmd_init(args):
    """init, and then, with --caller at a real terminal, the one question that makes the caller standing, so the first
    key granted to it works with no second command (cfkr_intake.standing_at_init). With no person at a terminal nothing is
    asked and init does what it always has. --print writes nothing, so it asks nothing."""
    status = _cmd_init_files(args)
    caller = getattr(args, "caller", None)
    if status or not caller or getattr(args, "print_only", False):
        return status
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "plugins", "keyring"))
    import cfkr_intake as intake
    if not intake._stdin_is_terminal():
        return status
    print(INIT_STANDING_LEAD_DRAFT)
    if intake.standing_at_init(caller) != "standing":
        print(INIT_STANDING_NOT_YET_DRAFT.format(caller=caller))
    return status


def _cmd_init_files(args):
    """Initialize CoreforgedMCP config for this project: .mcp.json, as always, and a line naming the other clients init
    can write for. With --client or --print, the entry goes where that client reads it (_init_client).

    With neither, a person at a terminal is asked first which app to set up (_which_app): 1, or Enter, does what init
    has always done; 2 does what --client claude-desktop does; 3 does both, Claude Code's first. With no person at a
    terminal (cfmcp_terminal._at_a_terminal: piped input, an agent's shell, a test runner), nothing is asked and init
    does what it always has.

    --caller is checked first. It must be a name a grant can go to, by the rule the KeyRing's intake grants under; not a
    product's principal, which only that product's tools run as; and not beside a loadout that declares its own caller,
    the only one an entry naming that loadout may have (cfmcp_terminal.check_identity). A refused one stops init before
    anything is asked or written. Where the file already has a coreforged entry, --caller sets the caller in that
    entry's env for every client, and the entry's own loadout is held to the last rule too (_caller_into_existing)."""
    caller = getattr(args, "caller", None)
    if caller is not None:
        caller = args.caller = caller.strip()
        if not _CALLER_NAME.match(caller) or caller.lower() in _NOT_A_CALLER:
            print(INIT_CALLER_NOT_A_NAME, file=sys.stderr)
            return 1
        # The product table, which imports nothing of the gateway's: importing cfmcp_gateway.py docks every plugin.
        from coreforged_mcp.cfmcp_product_install import _PRODUCTS
        if caller.lower() in {product.principal for product in _PRODUCTS.values() if product.principal}:
            print(INIT_CALLER_A_PRODUCTS, file=sys.stderr)
            return 1
        loadout = getattr(args, "loadout", None)
        profile = _load_all_loadouts().get(loadout) if loadout else None
        declared = profile.get("caller") if isinstance(profile, dict) else None
        if isinstance(declared, str) and declared.strip():
            print(INIT_CALLER_LOADOUT_HAS_ONE.format(loadout=loadout), file=sys.stderr)
            return 1
    client = getattr(args, "client", None)
    if client or getattr(args, "print_only", False):
        return _init_client(client or "claude-code", args)
    from coreforged_mcp import cfmcp_terminal as terminal
    app = _which_app() if terminal._at_a_terminal() else "1"
    if app is None:
        print(INIT_WHICH_APP_GAVE_UP, file=sys.stderr)
        return 1
    status = None
    if app in ("1", "3"):
        status = _init_mcp_json(args)
        if not status:
            print(INIT_CLIENTS)
    if app in ("2", "3"):
        status = _init_client("claude-desktop", args) or status
    return status


def _which_app() -> str | None:
    """The app the person at the terminal sets the gateway up for: "1" for Claude Code (Enter too), "2" for Claude
    Desktop or "3" for both. The question is asked as the consent gate asks its own (cfmcp_terminal._ask_the_terminal):
    on stderr, with its line read in a thread of its own for _INIT_WAIT_S at most. An answer that isn't one of the three
    is asked once more (INIT_WHICH_APP_AGAIN). None after a second such answer, or when no line comes in time or the
    input ends."""
    import asyncio
    from coreforged_mcp import cfmcp_terminal as terminal
    for asked in range(2):
        if asked:
            print(INIT_WHICH_APP_AGAIN, file=sys.stderr)
        said = asyncio.run(terminal._ask_the_terminal(INIT_WHICH_APP, _INIT_WAIT_S))
        if not said:  # None: no line within the wait; "": the end of input. No Enter ended the question's line.
            print(file=sys.stderr)
            return None
        if said.strip() in ("", "1", "2", "3"):
            return said.strip() or "1"
    return None


def _init_mcp_json(args):
    """Add the coreforged entry to .mcp.json in the current folder, the way init always has. Where the file has one
    already, init leaves it as it is, unless --caller names the caller or --loadout a loadout: then that entry's env
    gets it (_caller_into_existing, _loadout_into_existing), and the exit status is returned."""
    mcp_json_path = os.path.join(os.getcwd(), ".mcp.json")
    if _leaves_the_project(mcp_json_path):  # init --client claude-code refuses it and gives the entry
        return _init_client("claude-code", args)

    if os.path.exists(mcp_json_path):
        with open(mcp_json_path, encoding="utf-8") as f:
            config = json.load(f)
    else:
        config = {}

    servers = config.setdefault("mcpServers", {})
    if "coreforged" in servers:
        if getattr(args, "caller", None) or getattr(args, "loadout", None):  # the entry that's there gets them
            return _init_client("claude-code", args)
        print("CoreforgedMCP already configured in .mcp.json")
        return

    entry = {
        "command": "coreforged-mcp",
        "args": ["run"],
    }
    loadout = getattr(args, "loadout", None)
    named = getattr(args, "caller", None)
    caller = None
    if loadout:
        entry["env"] = {"COREFORGED_LOADOUT": loadout}
        caller = None if named else _loadout_caller(loadout)
        if caller:
            entry["env"]["COREFORGED_CALLER"] = caller
    if named:
        entry.setdefault("env", {})["COREFORGED_CALLER"] = named
    servers["coreforged"] = entry

    with open(mcp_json_path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

    print(f"Added CoreforgedMCP to {mcp_json_path}")
    if loadout:
        print(f"Loadout set to '{loadout}' (COREFORGED_LOADOUT).")
    if caller:
        print(f"Caller set to '{caller}' (COREFORGED_CALLER), as the '{loadout}' loadout declares.")
    if named:
        print(INIT_CALLER_SET.format(caller=named))
    print("Restart the program you use to access your AI, so it loads the gateway.")


# --- init --client: the entry where each client reads it -----------------------------------------------------------
# Each client's file, and the shape it reads its MCP servers in, from the documentation linked with it. All six were
# read on 2026-10-13, Claude Desktop's in the 2026-07-28 version of MCP's page on connecting local servers.
#   claude-code     <project>/.mcp.json, "mcpServers"                 https://code.claude.com/docs/en/mcp
#   claude-desktop  claude_desktop_config.json in Claude's app data, "mcpServers"
#                   https://modelcontextprotocol.io/docs/develop/connect-local-servers
#   zed             <project>/.zed/settings.json, "context_servers"   https://zed.dev/docs/ai/mcp
#                   (started once the folder is trusted: https://zed.dev/blog/secure-by-default)
#   cursor          <project>/.cursor/mcp.json, "mcpServers"          https://cursor.com/docs/mcp
#   vscode          <project>/.vscode/mcp.json, "servers", each with "type": "stdio"
#                   https://code.visualstudio.com/docs/agents/reference/mcp-configuration
#   codex           config.toml in CODEX_HOME (~/.codex by default), a [mcp_servers.<name>] table
#                   https://developers.openai.com/codex/mcp, https://developers.openai.com/codex/environment-variables
CLIENTS = ("claude-code", "claude-desktop", "zed", "cursor", "vscode", "codex")
_PROJECT_FILES = {"claude-code": (".mcp.json",), "zed": (".zed", "settings.json"), "cursor": (".cursor", "mcp.json"),
                  "vscode": (".vscode", "mcp.json")}
_SERVERS_KEY = {"vscode": "servers", "zed": "context_servers"}  # the others use "mcpServers"
_MACHINE_WIDE = ("claude-desktop", "codex")
_CLIENT_NAMES = {"claude-code": "Claude Code", "cursor": "Cursor", "vscode": "VS Code", "codex": "Codex"}
_STORE_PACKAGE = "Claude_pzs8sxrjxfjjc"  # the Microsoft Store build of Claude Desktop
_DESKTOP_CONFIG = "claude_desktop_config.json"
# Desktop leaves a file named this, plus a suffix, in a folder it has moved its data out of.
_MARKER = ".user-data-left."
_CLI_MODULE = "coreforged_mcp.cfmcp_cli"  # the package has no __main__.py, so this is the module `python -m` runs

# --- What a buyer or their agent reads. The wording is fixed. --
INIT_CLIENTS = ("To write this entry where another client reads it, run: coreforged-mcp init --client <name>, where "
                "<name> is " + ", ".join(CLIENTS[:-1]) + " or " + CLIENTS[-1] + ". The terminal commands, tools and "
                "call, read .mcp.json, which plain init writes.")
INIT_PRINT = "Add this to {path}:"
INIT_NOT_PLAIN_JSON = ("{path} isn't plain JSON (it may have comments), so init left it as it is. Add this inside "
                       "its \"{key}\" object, and add that object if the file has none:")
INIT_NOT_TOML = "{path} can't be read as TOML here, so init left it as it is. Add this table to it:"
INIT_NOT_OPENED = ("{path} couldn't be opened, so init left it as it is. Once you can open it, add this inside its "
                   "\"{key}\" object:")
INIT_NOT_OPENED_TOML = ("{path} couldn't be opened, so init left it as it is. Once you can open it, add this table "
                        "to it:")
INIT_NOT_WRITTEN = ("{path} couldn't be written to, so init left it as it is. Once you can write to it, add this "
                    "inside its \"{key}\" object:")
INIT_NOT_WRITTEN_TOML = ("{path} couldn't be written to, so init left it as it is. Once you can write to it, add this "
                         "table to it:")
# A project's own file whose path leads outside the project folder, through a linked folder or file. Init writes
# nothing, so a repo's link can't choose which of the owner's files gets the entry. The words are row 1 of the link
# words sheet.
INIT_OUTSIDE_PROJECT = ("{path} leads outside this project through a link, so init left it as it is. If the link is on "
                        "purpose, add this under \"{key}\" yourself:")
INIT_BACKUP = "The file as it was is kept at {path}."
INIT_MACHINE_WIDE = "This client reads one CoreForged entry for the whole machine."
INIT_RELOAD = "Restart the program you use to access your AI, so it loads the gateway."
INIT_RELOAD_DESKTOP = ("Restart the program you use to access your AI, so it loads the gateway: quit Claude Desktop "
                       "completely, then open it again.")
# --- init --client claude-desktop's own lines (UNBOXING-228 S-33; the wording is fixed buyer text). --
# After "Added CoreforgedMCP to {chosen}", when a config in another of Claude Desktop's folders was passed over.
INIT_DESKTOP_CHOSE = ("Claude Desktop has more than one config file on this machine. Init wrote {chosen}, the newest "
                      "place Claude Desktop keeps its config, and left {others} {as_is}.")
# No full path to coreforged-mcp could be found, so nothing was written. Said on stderr.
INIT_DESKTOP_NO_LAUNCHER = ("Init wrote nothing for Claude Desktop: it couldn't find where coreforged-mcp is "
                            "installed, and without its full path Claude Desktop may not find it. Install "
                            "coreforged-mcp, then run coreforged-mcp init --client claude-desktop again.")
# The only folder left holds just the marker Desktop leaves where it has moved its data out. {path} is that
# folder; the entry is printed after, as _left_as_it_is prints it.
INIT_DESKTOP_ONLY_MARKERS = ("{path} holds only a .user-data-left marker, which Claude Desktop leaves where it has "
                             "moved its data out, so it reads no config there and init wrote nothing. To open the file "
                             "Claude Desktop reads, go to its Settings, then Developer, then Edit Config. Add this "
                             "inside the \"{key}\" object of that file:")
INIT_RELOAD_ZED = ("Zed starts this project's servers once you trust its folder: if the title bar shows Restricted "
                   "Mode, click it.")

# --- init's question of which app, asked only at a terminal (_which_app). --
# The question. Enter answers 1.
INIT_WHICH_APP = "Set up the gateway for which app? 1. Claude Code (this project), 2. Claude Desktop, 3. Both [1]: "
# Said once, before the question is asked again, after an answer that isn't 1, 2 or 3.
INIT_WHICH_APP_AGAIN = "Type 1, 2 or 3, or press Enter for 1."
# After a second such answer, or none in time, with nothing written: the two paths the first-run banner ends
# with (cfmcp_welcome).
INIT_WHICH_APP_GAVE_UP = ("No app was chosen, so nothing was written. In Claude Code, run coreforged-mcp init to "
                          "add the gateway to your project, then restart the program you use to access your AI. In "
                          "Claude Desktop, run coreforged-mcp init --client claude-desktop, then restart the "
                          "program you use to access your AI: quit Claude Desktop completely and open it again.")
# How long init waits for each answer, in seconds: as long as the gateway waits for the answer to its own question
# (cfmcp_gateway._CONSENT_TIMEOUT_S).
_INIT_WAIT_S = 180

# --- init --caller's words. A refusal never repeats the name it refused. --
INIT_CALLER_HELP = ("Set COREFORGED_CALLER in the generated entry: the name your keys are granted to (keyring add "
                    "--grant)")
INIT_CALLER_SET = "Caller set to '{caller}' (COREFORGED_CALLER)."
INIT_CALLER_NOT_A_NAME = ("--caller takes a name keys can be granted to: letters, digits and . _ @ + -, starting "
                          "with a letter or digit, up to 128 characters, and not default or admin. Nothing was "
                          "written.")
INIT_CALLER_A_PRODUCTS = ("--caller can't name a product: a product's own tools run under its name, and the KeyRing's "
                          "tools never do. Give the name your own keys are granted to. Nothing was written.")
INIT_CALLER_LOADOUT_HAS_ONE = ("The '{loadout}' loadout names its own caller, so --caller can't be used with it. "
                               "Nothing was written.")
# --caller where the file already has a coreforged entry: init sets the caller in that entry, and in nothing else.
INIT_CALLER_ADDED = ("Added COREFORGED_CALLER ('{caller}') to the coreforged entry in {path}. Nothing else in the "
                     "entry changed.")
INIT_CALLER_CHANGED = ("Changed COREFORGED_CALLER in the coreforged entry in {path} from '{was}' to '{caller}'. "
                       "Nothing else in the entry changed.")
INIT_CALLER_ALREADY = ("The coreforged entry in {path} already has COREFORGED_CALLER set to '{caller}', so nothing was "
                       "changed.")
INIT_PRINT_EXISTING = "{path} already has a coreforged entry. With --caller, it would be:"
INIT_CALLER_CANT_EDIT = ("The coreforged entry in {path} is one init can't edit safely, so init left the file as it "
                         "is. Add this line to the entry's env yourself:")
INIT_CALLER_CANT_EDIT_TOML = ("The coreforged entry in {path} is one init can't edit safely, so init left the file as "
                              "it is. Add this line to its [mcp_servers.coreforged.env] table yourself:")
INIT_CALLER_NOT_WRITTEN = ("{path} couldn't be written to, so init left it as it is. Once you can write to it, add "
                           "this line to the coreforged entry's env:")
INIT_CALLER_NOT_WRITTEN_TOML = ("{path} couldn't be written to, so init left it as it is. Once you can write to it, "
                                "add this line to its [mcp_servers.coreforged.env] table:")
# --- init --loadout where the file already has a coreforged entry that starts the KeyRing alone: init sets the loadout
# and the caller it declares in that entry, and nothing else. Any other entry is left as it is. The three lines below are
# fixed buyer text, rows 5 to 7 of the init words sheet.
INIT_LOADOUT_ADDED = ("Added the '{loadout}' loadout to the coreforged entry in {path}. Nothing else in the entry "
                      "changed.")
INIT_LOADOUT_CANT_EDIT = ("The coreforged entry in {path} is one init can't edit safely, so init left the file as it "
                          "is. Add these lines to the entry's env yourself:")
INIT_LOADOUT_NOT_WRITTEN = ("{path} couldn't be written to, so init left it as it is. Once you can write to it, add "
                            "these lines to the coreforged entry's env:")
# --- init --client claude-desktop where the file already has a coreforged entry that starts coreforged-mcp by its bare
# name, which init used to write (UNBOXING-228 S-33). {command} is the absolute one.
INIT_DESKTOP_COMMAND_FIXED = ("The coreforged entry in {path} started coreforged-mcp by its bare name, which Claude "
                              "Desktop may not find, so init changed its command to {command}{words}.")
# A bare entry whose args are missing or aren't a list, where the only command init has is this Python with -m, which
# needs a list to go in front of (UNBOXING-228 G-8, S33-5).
INIT_DESKTOP_ARGS_NOT_A_LIST = ("The coreforged entry in {path} starts coreforged-mcp by its bare name, which "
                                "Claude Desktop may not find, and its \"args\" is missing or isn't a list, so init "
                                "left it as it is. To open the file Claude Desktop reads, go to its Settings, then "
                                "Developer, then Edit Config. In that file's \"{key}\" object, set that entry's "
                                "\"command\" and \"args\" to these, and keep its \"env\" block as it is:")
# A file init would rewrite holds a number such as 1e400, which JSON can't write back: it would become Infinity, which
# Claude Desktop's parser refuses. The file is left exactly as it was, and nothing is written, not even a copy of it.
INIT_NUMBER_TOO_BIG = ("{path} holds a number that can't be written back (one like 1e400, or NaN), so init left the "
                       "file exactly as it was. Find that number in the file and change it, then run the same "
                       "command again.")


class _CannotMerge(Exception):
    """The client's file can't be merged into safely, so it's left as it is."""


class _ArgsNotAList(_CannotMerge):
    """A bare coreforged entry's args aren't a list, so the words the fallback puts before them have nowhere to go."""


class _NumberTooBig(_CannotMerge):
    """The file holds a number JSON can't write back (1e400 reads as infinity, which JSON has no word for), so rewriting
    the file would damage it."""


def _client_config_path(client: str) -> str:
    if client in _PROJECT_FILES:
        return os.path.join(os.getcwd(), *_PROJECT_FILES[client])
    if client == "codex":
        home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
        return os.path.join(home, "config.toml")
    return _claude_desktop_config()


def _leaves_the_project(path: str) -> bool:
    """True when ``path``, a project's own file, resolves outside the project folder (the current one) through a link
    anywhere in its path, a linked folder included: init edits a project's file only inside the project."""
    real, project = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(os.getcwd()))
    try:
        return os.path.commonpath([real, project]) != project
    except ValueError:  # on another drive
        return True


def _only_markers(folder: str) -> bool:
    """True when ``folder`` holds `.user-data-left.*` markers and nothing else: Claude Desktop leaves one where it has
    moved its data out, so it reads no config there. A folder that isn't there, or is empty, does not."""
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    return bool(names) and all(name.lower().startswith(_MARKER) for name in names)


def _folder_named(parent: str, name: str) -> str | None:
    """The folder in ``parent`` called ``name`` without regard to case, as it is written on disk (walk 219 showed
    claude_pzs8sxrjxfjjc under Claude-Data and Claude_pzs8sxrjxfjjc under Packages), or None."""
    try:
        with os.scandir(parent) as entries:
            return next((entry.path for entry in entries
                         if entry.name.lower() == name.lower() and entry.is_dir()), None)
    except OSError:
        return None


def _windows_desktop_folders() -> list[tuple[str, str]]:
    """The folders a Windows Claude Desktop may keep its config in, as (layout, folder), in the order init tries them:
    %LOCALAPPDATA%\\Claude-Data\\<package> (the Store build on walk 219), the Store package's
    LocalCache\\Roaming\\Claude, then the classic %APPDATA%\\Claude. The first two are listed where they exist. The last
    is the last resort, and is listed even where it isn't, since init makes it."""
    roaming = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    local = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    folders = []
    data = _folder_named(os.path.join(local, "Claude-Data"), _STORE_PACKAGE)
    if data:
        folders.append(("claude-data", data))
    package = _folder_named(os.path.join(local, "Packages"), _STORE_PACKAGE)
    store = package and os.path.join(package, "LocalCache", "Roaming", "Claude")
    if store and os.path.isdir(store):
        folders.append(("store", store))
    return folders + [("classic", os.path.join(roaming, "Claude"))]


def _desktop_pick() -> tuple[str | None, list[str]]:
    """Windows: (the config file the installed Claude Desktop reads, the config files init passed over). The file is the
    first folder's in _windows_desktop_folders that doesn't hold only markers, so a Store folder Desktop has left is
    never chosen. It is None when no folder qualifies, which only the classic one, holding only markers, can leave. The
    files passed over are the other folders' configs that exist."""
    configs = [os.path.join(folder, _DESKTOP_CONFIG) for _, folder in _windows_desktop_folders()]
    for config in configs:
        if not _only_markers(os.path.dirname(config)):
            return config, [other for other in configs if other != config and os.path.isfile(other)]
    return None, []


def _claude_desktop_config() -> str:
    """Claude Desktop's config file: on Windows the one the installed Desktop reads (_desktop_pick), the classic path
    where none can be chosen; elsewhere the one in its usual place."""
    if sys.platform == "win32":
        return _desktop_pick()[0] or os.path.join(_windows_desktop_folders()[-1][1], _DESKTOP_CONFIG)
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Claude",
                            "claude_desktop_config.json")
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(config, "Claude", "claude_desktop_config.json")


class _NoLauncher(Exception):
    """Claude Desktop's entry has no absolute command to carry, so init writes none."""


def _runs_as_a_module() -> bool:
    """True when ``python -m coreforged_mcp.cfmcp_cli`` starts this CLI for an app that sets no PYTHONPATH: this Python
    is a file on disk and has coreforged-mcp installed, not only a checkout on sys.path. The package has no __main__.py,
    so ``-m coreforged_mcp`` can't run it; this module ends in a __main__ guard, which is what `-m` runs."""
    if not (sys.executable and os.path.isfile(sys.executable)):
        return False
    from importlib import metadata
    try:
        metadata.distribution("coreforged-mcp")
    except metadata.PackageNotFoundError:
        return False
    return True


def _own_scripts_folders() -> list[str]:
    """The folders this Python's installs put a launcher in: the default scheme's scripts folder (a virtual environment's
    own, inside one), then the user scheme's, where `pip install --user` puts it."""
    import sysconfig
    folders: list[str] = []
    for scheme in (sysconfig.get_default_scheme(), sysconfig.get_preferred_scheme("user")):
        try:
            folder = sysconfig.get_path("scripts", scheme)
        except (KeyError, ValueError):  # a scheme this Python doesn't have
            continue
        if folder and folder not in folders:
            folders.append(folder)
    return folders


_LAUNCHER_FILE = "coreforged-mcp.exe" if sys.platform == "win32" else "coreforged-mcp"


def _launcher_in(folder: str) -> str | None:
    """The coreforged-mcp launcher in ``folder``, looked for by its own file name there and nowhere else. shutil.which
    isn't asked to search: on Windows it looks in the working directory first even when it is given a path, so a
    launcher planted there would decide which command Claude Desktop starts every time."""
    found = os.path.join(folder, _LAUNCHER_FILE)
    return os.path.abspath(found) if os.path.isfile(found) and os.access(found, os.X_OK) else None


def _is_working_directory(folder: str) -> bool:
    """Whether ``folder`` is the working directory, by what it is and not by how it is spelled: a junction to it, its
    8.3 short name, a subst drive and an extended-length path all are (os.path.samefile)."""
    try:
        return os.path.samefile(folder, os.getcwd())
    except OSError:  # a folder that isn't there, or no working directory to match it against
        return False


def _safe_path_flags(version_info=None) -> list:
    """The option that keeps the working directory off sys.path when ``python -m`` starts the CLI: -P, which Python 3.11
    added. Python 3.10, which the package still supports, has no such option (it refuses to start with one, and ignores
    PYTHONSAFEPATH), so its entry stays as it was. -I would also drop the user site-packages, where `pip install --user`
    puts the package."""
    return ["-P"] if tuple((version_info or sys.version_info)[:2]) >= (3, 11) else []


def _client_launch(client: str) -> tuple[str, list]:
    """What a client's entry runs, as (the command, the words before ``run``). For Claude Desktop the command is always
    an absolute path, since an app may not have the folder coreforged-mcp is in on its PATH, and never the bare name:
    the launcher that's running when it is one (such as the one pipx installs, which an upgrade keeps), else the one in
    this Python's own scripts folders (_own_scripts_folders), else the one in the first absolute PATH entry that has it
    and isn't the working directory (_launcher_in looks in each folder for the launcher's own file name), else this
    Python started with ``-m`` (and ``-P`` from Python 3.11: _safe_path_flags) where it has the package installed
    (_runs_as_a_module). Raises _NoLauncher for Claude Desktop where none of the four is there."""
    if client != "claude-desktop":
        return "coreforged-mcp", []
    running = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    if os.path.splitext(os.path.basename(running))[0].lower() == "coreforged-mcp" and os.path.isfile(running):
        return running, []
    for folder in _own_scripts_folders():  # this Python's own install, which a planted file isn't in
        found = _launcher_in(folder)
        if found:
            return found, []
    for entry in os.get_exec_path():  # PATH in order: absolute entries only, and never the working directory
        entry = entry.strip('"')
        if os.path.isabs(entry) and not _is_working_directory(entry):
            found = _launcher_in(entry)
            if found:
                return found, []
    if _runs_as_a_module():
        return os.path.abspath(sys.executable), [*_safe_path_flags(), "-m", _CLI_MODULE]
    raise _NoLauncher


def _client_entry(client: str, env: dict) -> dict:
    command, before = _client_launch(client)
    entry = {"command": command, "args": [*before, "run"]}
    if env:
        entry["env"] = env
    return {"type": "stdio", **entry} if client == "vscode" else entry


def _toml_table(entry: dict) -> str:
    """The [mcp_servers.coreforged] table, with its env as a sub-table, as Codex's documentation shows one. Each value
    is written as a TOML basic string, which takes JSON's escapes for every character json.dumps escapes."""
    lines = ["[mcp_servers.coreforged]", f"command = {json.dumps(entry['command'])}",
             "args = [" + ", ".join(json.dumps(arg) for arg in entry["args"]) + "]"]
    if entry.get("env"):
        lines += ["", "[mcp_servers.coreforged.env]"]
        lines += [f"{key} = {json.dumps(value)}" for key, value in entry["env"].items()]
    return "\n".join(lines) + "\n"


def _shown(client: str, entry: dict) -> str:
    """The entry as the client's file would hold it: Codex's table, or a whole JSON file."""
    if client == "codex":
        return _toml_table(entry)
    return json.dumps({_SERVERS_KEY.get(client, "mcpServers"): {"coreforged": entry}}, indent=2)


def _merged(client: str, text: str | None, entry: dict) -> str | None:
    """The file's new text with the entry in it, or None when it already has a coreforged entry. ``text`` is the file
    as it is ("" when there's none, None when it can't be read). Raises _CannotMerge for a file that can't be merged
    into safely: one that isn't plain JSON, comments included, or a Codex config that isn't TOML."""
    if text is None:
        raise _CannotMerge
    newline = "\r\n" if "\r\n" in text else "\n"
    if client == "codex":
        return _merged_toml(text, entry, newline)
    key = _SERVERS_KEY.get(client, "mcpServers")
    try:
        data = json.loads(text) if text.strip() else {}
    except ValueError:
        raise _CannotMerge from None
    if not isinstance(data, dict) or not isinstance(data.setdefault(key, {}), dict):
        raise _CannotMerge
    if "coreforged" in data[key]:
        return None
    data[key]["coreforged"] = entry
    return _dumped(data, text)


def _says_which_file(client: str) -> None:
    """After init changes Claude Desktop's file on Windows: the line saying which file it chose, when it passed over a
    config in another of Desktop's folders (INIT_DESKTOP_CHOSE)."""
    if client == "claude-desktop" and sys.platform == "win32":
        chosen, passed_over = _desktop_pick()
        if chosen and passed_over:
            print(INIT_DESKTOP_CHOSE.format(chosen=chosen, others=" and ".join(passed_over),
                                            as_is="as it is" if len(passed_over) == 1 else "as they are"))


def _bare_launcher(command) -> bool:
    """True when ``command`` is the bare name init used to write for Claude Desktop: coreforged-mcp, with no folder in
    front of it, and with .exe or without. Any other relative command is the buyer's own: uvx, and a wrapper such as
    coreforged-mcp.cmd, which init never wrote and must not replace."""
    return (isinstance(command, str) and os.path.basename(command) == command
            and command.lower() in ("coreforged-mcp", "coreforged-mcp.exe"))


def _with_absolute_command(text: str, entry: dict) -> str | None:
    """Claude Desktop's file ``text`` with the command of its existing coreforged entry made the absolute one ``entry``
    (what init would write) has, or None when that entry doesn't start coreforged-mcp by its bare name. The words
    ``entry`` puts before ``run``, the -P and -m of the fallback, go in front of the existing args, and the rest of the
    entry stays. Raises _CannotMerge for a file or an entry it can't edit safely."""
    try:
        data = json.loads(text)
    except ValueError:
        raise _CannotMerge from None
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    existing = servers.get("coreforged") if isinstance(servers, dict) else None
    if not isinstance(existing, dict) or not _bare_launcher(existing.get("command")):
        return None
    before = entry["args"][:-1]  # the words before "run"
    if before:
        if not isinstance(existing.get("args"), list):
            raise _ArgsNotAList
        existing["args"] = [*before, *existing["args"]]
    existing["command"] = entry["command"]
    return _dumped(data, text)


def _dumped(data: dict, text: str) -> str:
    """``data`` as the JSON file ``text`` is: the rest of the file reads as it did, with its indent, its characters as
    themselves, its final newline and its line endings. A lone surrogate stays an escape, as UTF-8 can't hold one.
    Raises _NumberTooBig for a number JSON can't write back."""
    newline = "\r\n" if "\r\n" in text else "\n"
    try:
        dumped = json.dumps(data, indent=_indent_of(text), ensure_ascii=False, allow_nan=False)
    except ValueError:  # a number such as 1e400 reads as infinity, and written back it would be Infinity, which Desktop refuses
        raise _NumberTooBig from None
    dumped += "\n" if text.endswith("\n") else ""
    dumped = "".join(json.dumps(c)[1:-1] if 0xD800 <= ord(c) <= 0xDFFF else c for c in dumped)
    return dumped.replace("\n", newline)


def _indent_of(text: str):
    """The indent a JSON file uses, as json.dumps takes it: the leading whitespace of its first indented line, when that
    is all spaces or all tabs, and 2 when the file shows none."""
    for line in text.splitlines():
        body = line.lstrip(" \t")
        if body and body != line:
            unit = line[:len(line) - len(body)]
            if set(unit) == {" "}:
                return len(unit)
            if set(unit) == {"\t"}:
                return unit
            break
    return 2


def _merged_toml(text: str, entry: dict, newline: str) -> str | None:
    """Codex's config with the table appended, so what was there stays as it was. The result must parse."""
    try:
        import tomllib
    except ImportError:  # Python 3.10 has no TOML reader, so a file that's there can't be checked
        if text.strip():
            raise _CannotMerge from None
        return _toml_table(entry).replace("\n", newline)
    try:
        servers = tomllib.loads(text).get("mcp_servers")
    except tomllib.TOMLDecodeError:
        raise _CannotMerge from None
    if isinstance(servers, dict) and "coreforged" in servers:
        return None
    ended = text if not text or text.endswith("\n") else text + newline
    merged = ended + (newline if ended.strip() else "") + _toml_table(entry).replace("\n", newline)
    try:
        tomllib.loads(merged)
    except tomllib.TOMLDecodeError:
        raise _CannotMerge from None
    return merged


def _write_with_backup(path: str, text: str, bom: bool = False, client: str | None = None) -> str | None:
    """Write ``text`` to ``path`` through a temporary file in its folder, keeping a copy of the file it replaces, and a
    byte-order mark at its start when the file had one. Any link in the path, a linked folder included, is written
    through, so a link stays a link. A project's own file whose real path leaves the project never gets here: init
    refuses it first (_leaves_the_project). The copy goes beside the file, except for a project's own file
    (``client``'s, in _PROJECT_FILES) and a file reached through a link, which can point anywhere: their copy goes
    under ~/.coreforged/backups/<client>, where a project's `git add .` can't pick it up. Returns the copy's path, or
    None for a new file. A write that fails raises OSError, and leaves neither the temporary file nor the copy behind."""
    import codecs
    import datetime
    import shutil
    import tempfile
    real = os.path.realpath(path)  # a link anywhere in the path counts, a linked folder included
    away = client in _PROJECT_FILES or os.path.normcase(real) != os.path.normcase(os.path.abspath(path))
    path = real
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    backup = temporary = None
    try:
        if os.path.exists(path):
            stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            if client in _PROJECT_FILES:  # which project the copy came from
                stamp += "." + _project_tag()
            kept = os.path.join(_backups_folder(client), os.path.basename(path)) if away else path
            backup, n = f"{kept}.coreforged-{stamp}.bak", 1
            while os.path.exists(backup):
                backup, n = f"{kept}.coreforged-{stamp}-{n}.bak", n + 1
            shutil.copy2(path, backup)
        handle, temporary = tempfile.mkstemp(prefix=".coreforged-", suffix=".tmp", dir=folder)
        with os.fdopen(handle, "wb") as f:
            f.write((codecs.BOM_UTF8 if bom else b"") + text.encode("utf-8"))
        if backup:
            shutil.copymode(backup, temporary)
        os.replace(temporary, path)
    except OSError:
        _discard(temporary, backup)  # os.replace comes last and is atomic, so the file is still the one copied
        raise
    except BaseException:
        _discard(temporary)
        raise
    return backup


def _backups_folder(client: str | None) -> str:
    """~/.coreforged/backups/<client>, which it and the folder above it are made for their owner alone: 0700 on Mac
    and Linux, and on Windows, with Python 3.13 and later, a folder only its owner, SYSTEM and administrators can
    open."""
    backups = os.path.join(os.path.expanduser("~"), ".coreforged", "backups")
    folder = os.path.join(backups, client or "linked")
    for made in (backups, folder):
        os.makedirs(made, mode=0o700, exist_ok=True)
        os.chmod(made, 0o700)  # one made before keeps its mode otherwise; on Windows this only clears read-only
    return folder


def _project_tag() -> str:
    """The project folder's name, up to 40 characters, and the first 8 hex digits of a hash of its path, which tell
    two projects' copies apart in ~/.coreforged/backups/<client>."""
    import hashlib
    folder = os.path.abspath(os.getcwd())
    return f"{os.path.basename(folder)[:40]}-{hashlib.sha256(os.path.normcase(folder).encode('utf-8')).hexdigest()[:8]}"


def _discard(*paths: str | None) -> None:
    """Remove each of ``paths`` that is there, making it writable first: Windows won't remove a read-only file, and a
    read-only original makes both its copy (copy2) and the temporary file (copymode) read-only."""
    import stat
    for path in paths:
        if path:
            with contextlib.suppress(OSError):
                os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
            with contextlib.suppress(OSError):
                os.remove(path)


def _number_too_big(path: str) -> int:
    """init's answer for a JSON file that holds a number it can't write back (_NumberTooBig): the file is left exactly as
    it was, and nothing is written, not even a copy of it. Returns the exit status."""
    print(INIT_NUMBER_TOO_BIG.format(path=path), file=sys.stderr)
    return 1


def _args_not_a_list(path: str, entry: dict) -> int:
    """init's answer for a bare Desktop entry whose args aren't a list, where the launcher is this Python with -m: the line,
    and then only the "command" and "args" it says to change, as lines of an object. A buyer who pastes them over those two
    keys keeps the rest of the entry, its env included, and nothing of the file is printed. Returns the exit status."""
    print(INIT_DESKTOP_ARGS_NOT_A_LIST.format(path=path, key=_SERVERS_KEY.get("claude-desktop", "mcpServers")))
    lines = json.dumps({"command": entry["command"], "args": entry["args"]}, indent=2).splitlines()[1:-1]
    print("\n".join(line[2:] for line in lines))
    return 1


def _left_as_it_is(client: str, path: str, entry: dict, why: str, why_toml: str) -> int:
    """init's answer for a client's file it left as it is: why, then the entry for the buyer to add. Returns the exit
    status."""
    if client == "codex":
        print(why_toml.format(path=path))
        print(_toml_table(entry))
    else:
        print(why.format(path=path, key=_SERVERS_KEY.get(client, "mcpServers")))
        print('"coreforged": ' + json.dumps(entry, indent=2))
    return 1


def _init_client(client: str, args) -> int:
    """`init --client <name>`: the entry in that client's own file and shape, merged into what's there, with a copy of
    the file it changes kept beside it. With --print, the entry and where it goes, and nothing written. A file that
    can't be opened, merged into safely or written is left as it is, and the entry is printed for the buyer to add."""
    loadout = getattr(args, "loadout", None)
    named = getattr(args, "caller", None)
    env = {}
    if loadout:
        env["COREFORGED_LOADOUT"] = loadout
        caller = None if named else _loadout_caller(loadout)
        if caller:
            env["COREFORGED_CALLER"] = caller
    if named:
        env["COREFORGED_CALLER"] = named
    try:
        entry = _client_entry(client, env)
    except _NoLauncher:
        print(INIT_DESKTOP_NO_LAUNCHER, file=sys.stderr)
        return 1
    path = _client_config_path(client)
    if client == "claude-desktop" and sys.platform == "win32":
        if _desktop_pick()[0] is None:  # the only folder left holds just markers, so a file there would not be read
            return _left_as_it_is(client, os.path.dirname(path), entry, INIT_DESKTOP_ONLY_MARKERS,
                                  INIT_DESKTOP_ONLY_MARKERS)
    if getattr(args, "print_only", False):
        status = _print_existing(client, path, named) if named else None
        if status is not None:
            return status
        print(INIT_PRINT.format(path=path))
        print(_shown(client, entry))
        return 0
    if client in _PROJECT_FILES and _leaves_the_project(path):
        return _left_as_it_is(client, path, entry, INIT_OUTSIDE_PROJECT, INIT_OUTSIDE_PROJECT)
    import codecs
    bom = unopened = False
    try:
        with open(path, "rb") as f:
            raw = f.read()
        bom = raw.startswith(codecs.BOM_UTF8)
        text = raw[len(codecs.BOM_UTF8) if bom else 0:].decode("utf-8")
    except FileNotFoundError:
        text = ""
    except OSError:  # no permission, or a folder in the file's place
        text, unopened = None, True
    except UnicodeDecodeError:
        text = None
    try:
        merged = _merged(client, text, entry)
    except _NumberTooBig:
        return _number_too_big(path)
    except _CannotMerge:
        if unopened:
            return _left_as_it_is(client, path, entry, INIT_NOT_OPENED, INIT_NOT_OPENED_TOML)
        return _left_as_it_is(client, path, entry, INIT_NOT_PLAIN_JSON, INIT_NOT_TOML)
    if merged is None:
        if named:
            return _caller_into_existing(client, path, text, bom, named)
        if loadout:
            return _loadout_into_existing(client, path, text, bom, loadout)
        if client == "claude-desktop":  # --caller and --loadout change only what they name; a plain init may repair this
            try:
                fixed = _with_absolute_command(text, entry)
            except _ArgsNotAList:  # the fallback's words need a list to go in front of: say so, and where to fix it
                return _args_not_a_list(path, entry)
            except _NumberTooBig:
                return _number_too_big(path)
            except _CannotMerge:
                fixed = None  # an entry init can't edit safely stays as it is
            if fixed is not None:
                try:
                    backup = _write_with_backup(path, fixed, bom=bom, client=client)
                except OSError:  # such as a read-only file, which Windows won't replace
                    return _left_as_it_is(client, path, entry, INIT_NOT_WRITTEN, INIT_NOT_WRITTEN_TOML)
                before = entry["args"][:-1]  # what init put in front of "run": -P -m and the module, when it fell back to them
                words = f" and put {' '.join(before)} in front of its args" if before else ""
                print(INIT_DESKTOP_COMMAND_FIXED.format(path=path, command=entry["command"], words=words))
                if backup:
                    print(INIT_BACKUP.format(path=backup))
                _says_which_file(client)
                _say_reload(client)
                return 0
        print(f"CoreforgedMCP already configured in {path}")
        return 0
    try:
        backup = _write_with_backup(path, merged, bom=bom, client=client)
    except OSError:  # such as a read-only file, which Windows won't replace
        return _left_as_it_is(client, path, entry, INIT_NOT_WRITTEN, INIT_NOT_WRITTEN_TOML)
    print(f"Added CoreforgedMCP to {path}")
    if backup:
        print(INIT_BACKUP.format(path=backup))
    _says_which_file(client)
    if loadout:
        print(f"Loadout set to '{loadout}' (COREFORGED_LOADOUT).")
    if named:
        print(INIT_CALLER_SET.format(caller=named))
    elif env.get("COREFORGED_CALLER"):
        print(f"Caller set to '{env['COREFORGED_CALLER']}' (COREFORGED_CALLER), as the '{loadout}' loadout declares.")
    _say_reload(client)
    return 0


def _say_reload(client: str) -> None:
    """What init says last after it changes a client's file: whether the file is the whole machine's, and how that
    client takes the change."""
    if client in _MACHINE_WIDE:
        print(INIT_MACHINE_WIDE)
    if client == "claude-desktop":
        print(INIT_RELOAD_DESKTOP)
    elif client == "zed":
        print(INIT_RELOAD_ZED)
    else:
        print(INIT_RELOAD.format(name=_CLIENT_NAMES[client]))


# --- init --caller where the client's file already has a coreforged entry --------------------------------------------
# The entry is the buyer's: init sets COREFORGED_CALLER in its env and changes nothing else in it. A JSON file is
# written back as _dumped writes it. A Codex config has no writer here, so its text is edited in place and the result is
# kept only if it reads back as the same entry with the caller set.
_CALLER_ENV = "COREFORGED_CALLER"
_TOML_ENV_HEADER = re.compile(r"[ \t]*\[[ \t]*mcp_servers[ \t]*\.[ \t]*(?:coreforged|\"coreforged\")[ \t]*\.[ \t]*env"
                              r"[ \t]*\][ \t]*(?:#.*)?\r?")
_TOML_CALLER_LINE = re.compile(r"[ \t]*(?:COREFORGED_CALLER|\"COREFORGED_CALLER\"|'COREFORGED_CALLER')[ \t]*=")
_TOML_A_HEADER = re.compile(r"[ \t]*\[")


class _CannotEdit(_CannotMerge):
    """The file has a coreforged entry that can't be edited safely: it isn't a table, its env isn't one, or the env has
    no line of its own to edit."""


def _with_caller(client: str, text: str, caller: str):
    """The client's file ``text`` with ``caller`` set in its existing coreforged entry's env, as (the new text, the
    entry as it will be, the caller it had): the new text is None when the entry already has ``caller``, and the caller
    it had is None unless it was a string. None when the file has no coreforged entry. Raises _CannotEdit for an entry
    that can't be edited safely, and _CannotMerge for a file that can't be read as plain JSON or as TOML."""
    done = _with_env(client, text, {_CALLER_ENV: caller})
    return done and (done[0], done[1], done[2][_CALLER_ENV])


def _with_env(client: str, text: str, values: dict):
    """The client's file ``text`` with each of ``values`` set in its existing coreforged entry's env, as (the new text,
    the entry as it will be, what each key had): the new text is None when the entry has them all already, and what a
    key had is None unless it was a string. None when the file has no coreforged entry. Raises as _with_caller does."""
    return _toml_with_env(text, values) if client == "codex" else _json_with_env(client, text, values)


def _json_with_env(client: str, text: str, values: dict):
    try:
        data = json.loads(text)
    except ValueError:
        raise _CannotMerge from None
    servers = data.get(_SERVERS_KEY.get(client, "mcpServers")) if isinstance(data, dict) else None
    if not isinstance(servers, dict) or "coreforged" not in servers:
        return None
    entry = servers["coreforged"]
    env = entry.setdefault("env", {}) if isinstance(entry, dict) else None
    if not isinstance(env, dict):
        raise _CannotEdit
    was = {key: env.get(key) if isinstance(env.get(key), str) else None for key in values}
    if all(was[key] == value for key, value in values.items()):
        return None, entry, was
    env.update(values)
    return _dumped(data, text), entry, was


def _toml_with_env(text: str, values: dict):
    try:
        import tomllib
    except ImportError:  # Python 3.10 has no TOML reader, so an edit can't be checked
        raise _CannotMerge from None
    import copy
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        raise _CannotMerge from None
    servers = data.get("mcp_servers")
    if not isinstance(servers, dict) or "coreforged" not in servers:
        return None
    entry = servers["coreforged"]
    env = entry.get("env", {}) if isinstance(entry, dict) else None
    if not isinstance(env, dict):
        raise _CannotEdit
    was = {key: env.get(key) if isinstance(env.get(key), str) else None for key in values}
    if all(was[key] == value for key, value in values.items()):
        return None, entry, was
    expected = copy.deepcopy(data)
    expected["mcp_servers"]["coreforged"].setdefault("env", {}).update(values)
    edited = _toml_text_with_env(text, values, "env" in entry)
    try:
        if tomllib.loads(edited) != expected:
            raise _CannotEdit
    except tomllib.TOMLDecodeError:
        raise _CannotEdit from None
    return edited, expected["mcp_servers"]["coreforged"], was


def _toml_text_with_caller(text: str, caller: str, has_env: bool) -> str:
    """``text``, a Codex config, with the caller in the coreforged entry's env table (_toml_text_with_env)."""
    return _toml_text_with_env(text, {_CALLER_ENV: caller}, has_env)


def _toml_text_with_env(text: str, values: dict, has_env: bool) -> str:
    """``text``, a Codex config, with each of ``values`` in the coreforged entry's env table: the table added at the end
    when the entry has none, else each key's line replaced, or put under the table's header when it has no line.
    Nothing else is touched. Raises _CannotEdit when the env has no header of its own, as an inline table has not."""
    newline = "\r\n" if "\r\n" in text else "\n"
    wanted = [(key, f"{key} = {json.dumps(value)}") for key, value in values.items()]
    if not has_env:
        ended = text if not text or text.endswith("\n") else text + newline
        return (ended + (newline if ended.strip() else "") + "[mcp_servers.coreforged.env]" + newline
                + "".join(line + newline for _, line in wanted))
    lines = text.split("\n")  # a CRLF file's lines keep their "\r"
    header = next((i for i, each in enumerate(lines) if _TOML_ENV_HEADER.fullmatch(each)), None)
    if header is None:
        raise _CannotEdit
    cr = "\r" if lines[header].endswith("\r") else ""
    at = header + 1
    for key, line in wanted:
        end = next((i for i in range(header + 1, len(lines)) if _TOML_A_HEADER.match(lines[i])), len(lines))
        here = next((i for i in range(header + 1, end) if _toml_key_line(key).match(lines[i])), None)
        if here is None:
            lines.insert(at, line + cr)
            at += 1
        else:
            lines[here] = line + cr
    return "\n".join(lines)


def _toml_key_line(key: str):
    """A TOML line that sets ``key``, bare or quoted, in a table."""
    name = re.escape(key)
    return re.compile(rf"[ \t]*(?:{name}|\"{name}\"|'{name}')[ \t]*=")


def _loadout_that_declares_a_caller(entry: dict) -> str | None:
    """The loadout the existing coreforged ``entry`` starts the gateway with, when that loadout declares its own caller,
    which is then the only one the entry may name; else None. A `--loadout` in the entry's args beats COREFORGED_LOADOUT
    in its env, as `run` reads them (launch_values)."""
    env = entry.get("env") if isinstance(entry.get("env"), dict) else {}
    try:
        loadout = loadout_flag_of(entry.get("args"))
    except argparse.ArgumentError:
        loadout = None
    loadout = loadout or env.get("COREFORGED_LOADOUT")
    profile = _load_all_loadouts().get(loadout.strip()) if isinstance(loadout, str) else None
    declared = profile.get("caller") if isinstance(profile, dict) else None
    return loadout.strip() if isinstance(declared, str) and declared.strip() else None


def _existing_entry(client: str, text: str) -> dict | None:
    """The coreforged entry in the client's file ``text``, parsed, or None when there's none or it isn't a table.
    Raises _CannotMerge for a file that can't be read as plain JSON or as TOML."""
    if client == "codex":
        try:
            import tomllib
            servers = tomllib.loads(text).get("mcp_servers")
        except (ImportError, ValueError):  # no TOML reader (Python 3.10), or a file that isn't TOML
            raise _CannotMerge from None
    else:
        try:
            data = json.loads(text)
        except ValueError:
            raise _CannotMerge from None
        servers = data.get(_SERVERS_KEY.get(client, "mcpServers")) if isinstance(data, dict) else None
    entry = servers.get("coreforged") if isinstance(servers, dict) else None
    return entry if isinstance(entry, dict) else None


def _starts_the_keyring_alone(entry: dict, loadout: str, caller: str | None) -> bool:
    """True when the existing coreforged ``entry`` starts the KeyRing alone, or ``loadout`` already, so setting
    ``loadout`` and its ``caller`` in its env replaces nothing: no loadout in its args, which beat its env as `run` reads
    them (launch_values); no plugin list, which beats any loadout; no loadout but the default or this one; and no caller
    but this one."""
    env = entry.get("env", {})
    if not isinstance(env, dict):
        return False
    try:
        if loadout_flag_of(entry.get("args")):
            return False
    except (argparse.ArgumentError, TypeError, ValueError):
        return False
    return (not env.get("COREFORGED_PLUGINS") and env.get("COREFORGED_LOADOUT") in (None, "", "default", loadout)
            and env.get(_CALLER_ENV) in (None, "", caller))


def _loadout_into_existing(client: str, path: str, text: str, bom: bool, loadout: str) -> int:
    """`init --loadout` where ``path`` (a client's file, read as ``text``) has a coreforged entry. One that starts the
    KeyRing alone gains the loadout and the caller it declares, nothing else in it changes, and a copy of the file as it
    was is kept. Any other entry is left as it is, as is one that has them already: one entry starts one loadout, so init
    never replaces the one an entry names. An entry init can't edit safely, or a file it can't write, is left as it is,
    with the lines to add. A loadout that docks nothing but the KeyRing adds nothing to the entry, so it too leaves the
    entry as it is. Returns the exit status."""
    profile = _load_all_loadouts().get(loadout)
    plugins = profile.get("plugins") if isinstance(profile, dict) else None
    if not isinstance(plugins, list) or not set(plugins) - {"keyring"}:
        print(f"CoreforgedMCP already configured in {path}")
        return 0
    caller = _loadout_caller(loadout)
    values = {"COREFORGED_LOADOUT": loadout, **({_CALLER_ENV: caller} if caller else {})}
    try:
        entry = _existing_entry(client, text)
    except _CannotMerge:  # _merged read the same text, so only a reader that disagrees with it gets here
        return _left_with_lines(client, values, INIT_LOADOUT_CANT_EDIT.format(path=path))
    if entry is None or not _starts_the_keyring_alone(entry, loadout, caller):
        print(f"CoreforgedMCP already configured in {path}")
        return 0
    try:
        done = _with_env(client, text, values)
    except _NumberTooBig:
        return _number_too_big(path)
    except _CannotMerge:
        done = None
    if done is None:
        return _left_with_lines(client, values, INIT_LOADOUT_CANT_EDIT.format(path=path))
    if done[0] is None:
        print(f"CoreforgedMCP already configured in {path}")
        return 0
    try:
        backup = _write_with_backup(path, done[0], bom=bom, client=client)
    except OSError:  # such as a read-only file, which Windows won't replace
        return _left_with_lines(client, values, INIT_LOADOUT_NOT_WRITTEN.format(path=path))
    print(INIT_LOADOUT_ADDED.format(loadout=loadout, path=path))
    if backup:
        print(INIT_BACKUP.format(path=backup))
    _says_which_file(client)
    if caller:
        print(f"Caller set to '{caller}' (COREFORGED_CALLER), as the '{loadout}' loadout declares.")
    _say_reload(client)
    return 0


def _left_with_lines(client: str, values: dict, why: str) -> int:
    """init's answer for an existing entry it left as it is: why, then each line for the buyer to add to its env, as
    the client's file writes one. Returns the exit status."""
    print(why)
    for key, value in values.items():
        print(f"{key} = {json.dumps(value)}" if client == "codex" else f"{json.dumps(key)}: {json.dumps(value)}")
    return 1


def _left_with_caller(client: str, path: str, caller: str, why: str, why_toml: str) -> int:
    """init's answer for an existing coreforged entry it left as it is: why, then the line for the buyer to add to its
    env. Returns the exit status."""
    if client == "codex":
        print(why_toml.format(path=path))
        print(f"{_CALLER_ENV} = {json.dumps(caller)}")
    else:
        print(why.format(path=path))
        print(f"{json.dumps(_CALLER_ENV)}: {json.dumps(caller)}")
    return 1


def _caller_into_existing(client: str, path: str, text: str, bom: bool, caller: str) -> int:
    """`init --caller` where ``path`` (a client's file, read as ``text``) has a coreforged entry: set the caller in that
    entry's env and say what changed, keeping a copy of the file as it was. It is refused, and nothing is written, for
    the caller the rule refuses and for a loadout that declares its own, as for a new entry; the entry's own loadout
    counts as well as --loadout. An entry or file that can't be edited safely is left as it is, with the line to add.
    Returns the exit status."""
    try:
        done = _with_caller(client, text, caller)
    except _NumberTooBig:
        return _number_too_big(path)
    except _CannotMerge:
        done = None
    if done is None:
        return _left_with_caller(client, path, caller, INIT_CALLER_CANT_EDIT, INIT_CALLER_CANT_EDIT_TOML)
    edited, entry, was = done
    declared = _loadout_that_declares_a_caller(entry)
    if declared:
        print(INIT_CALLER_LOADOUT_HAS_ONE.format(loadout=declared), file=sys.stderr)
        return 1
    if edited is None:
        print(INIT_CALLER_ALREADY.format(path=path, caller=caller))
        return 0
    try:
        backup = _write_with_backup(path, edited, bom=bom, client=client)
    except OSError:
        return _left_with_caller(client, path, caller, INIT_CALLER_NOT_WRITTEN, INIT_CALLER_NOT_WRITTEN_TOML)
    print((INIT_CALLER_CHANGED if was else INIT_CALLER_ADDED).format(path=path, caller=caller, was=was))
    if backup:
        print(INIT_BACKUP.format(path=backup))
    _says_which_file(client)
    _say_reload(client)
    return 0


def _print_existing(client: str, path: str, caller: str) -> int | None:
    """`init --print --caller` where the client's file has a coreforged entry: the entry as it would be, and nothing
    written; the same refusals and answers as _caller_into_existing gives. None when there is no entry to show because
    the file is missing, can't be read or has none, and --print shows a new entry as it always has."""
    import codecs
    try:
        with open(path, "rb") as f:
            raw = f.read()
        text = raw[len(codecs.BOM_UTF8) if raw.startswith(codecs.BOM_UTF8) else 0:].decode("utf-8")
        done = _with_caller(client, text, caller)
    except _CannotEdit:
        return _left_with_caller(client, path, caller, INIT_CALLER_CANT_EDIT, INIT_CALLER_CANT_EDIT_TOML)
    except (OSError, UnicodeDecodeError, _CannotMerge):
        return None
    if done is None:
        return None
    entry = done[1]
    declared = _loadout_that_declares_a_caller(entry)
    if declared:
        print(INIT_CALLER_LOADOUT_HAS_ONE.format(loadout=declared), file=sys.stderr)
        return 1
    print(INIT_PRINT_EXISTING.format(path=path))
    print(_toml_entry(entry) if client == "codex" else _shown(client, entry))
    return 0


def _toml_entry(entry: dict) -> str:
    """The [mcp_servers.coreforged] table for ``entry``, a Codex entry as it is: its own keys, then each of its tables
    (such as env) under its own header. A value that is no string, number, boolean, list or table is shown as text."""
    def key(name: str) -> str:
        return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name)

    def value(item) -> str:
        if isinstance(item, bool):
            return "true" if item else "false"
        if isinstance(item, (int, float)):
            return repr(item)
        if isinstance(item, list):
            return "[" + ", ".join(map(value, item)) + "]"
        if isinstance(item, dict):
            return "{ " + ", ".join(f"{key(k)} = {value(v)}" for k, v in item.items()) + " }"
        return json.dumps(str(item), ensure_ascii=False)

    lines = ["[mcp_servers.coreforged]"]
    lines += [f"{key(k)} = {value(v)}" for k, v in entry.items() if not isinstance(v, dict)]
    for name, table in ((k, v) for k, v in entry.items() if isinstance(v, dict)):
        lines += ["", f"[mcp_servers.coreforged.{key(name)}]"] + [f"{key(k)} = {value(v)}" for k, v in table.items()]
    return "\n".join(lines) + "\n"


# The line that names a loadout profile skipped for not being an object. The wording is fixed.
LOADOUT_SKIPPED = "The loadout '{name}' in {path} isn't a JSON object, so it was skipped."

# Each profile skipped for not being an object, by (file, name), so it's named once per process however many loaders
# read the file: this module's and the gateway's (cfmcp_gateway._load_loadouts) can both run in one command.
_SKIPPED_PROFILES: set = set()


def _object_profiles(found: dict, path: str, report=None) -> dict:
    """The profiles of one file's "loadouts" that are objects. A profile that isn't one is skipped and named once, with
    its file, through ``report`` (stderr by default). The skip mustn't be silent: the name then reads as unknown, or,
    when a bundled profile has the same name, as that bundled profile."""
    kept = {}
    for name, profile in found.items():
        if isinstance(profile, dict):
            kept[name] = profile
        elif (path, name) not in _SKIPPED_PROFILES:
            _SKIPPED_PROFILES.add((path, name))
            line = LOADOUT_SKIPPED.format(name=name, path=path)
            if report:
                report(line)
            else:
                print(line, file=sys.stderr)
    return kept


def _load_all_loadouts() -> dict:
    """The merged loadout profiles (bundled, then buyer's), without importing cfmcp_gateway.py. A profile that isn't an
    object is skipped and named, as the gateway's loader does (_object_profiles)."""
    profiles = {}
    for path in (_BUNDLED_LOADOUTS, os.path.join(os.path.expanduser("~"), ".coreforged", "loadouts.json")):
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        found = data.get("loadouts") if isinstance(data, dict) else None
        if isinstance(found, dict):
            profiles.update(_object_profiles(found, path))
    return profiles


def _loadout_caller(loadout: str) -> str | None:
    """The `caller` the named loadout declares, or None.

    Reads the loadouts the way the gateway merges them (the bundled cfmcp_loadouts.json, then the
    buyer's ~/.coreforged/loadouts.json, a later profile replacing an earlier one of the same name)
    without importing cfmcp_gateway.py, which docks every plugin on import. A caller that is not
    a name a grant can go to is reported and skipped, never written.
    """
    profile = _load_all_loadouts().get(loadout)
    caller = profile.get("caller") if isinstance(profile, dict) else None
    if caller is None:
        return None
    if (not isinstance(caller, str) or not _CALLER_NAME.match(caller)
            or caller.lower() in _NOT_A_CALLER):
        print(f"Warning: the '{loadout}' loadout's caller is not a caller name; "
              "COREFORGED_CALLER was not set.", file=sys.stderr)
        return None
    return caller


# --- What a buyer or their agent reads. The wording is fixed. --
UNKNOWN_LOADOUT = "No loadout named '{name}'. The loadouts installed are: {available}."


def _add_run_arguments(parser) -> None:
    """`run`'s arguments, defined once: main() gives them to the run command, and loadout_flag_of reads a client entry's
    args with them."""
    parser.add_argument("--loadout", help="Use this loadout (sets COREFORGED_LOADOUT and its declared caller)")


def loadout_flag_of(args) -> str | None:
    """The --loadout a client entry's args give `run`, or None. The words after the entry's last "run" are read with
    run's own arguments, so `--loadout x`, `--loadout=x` and an abbreviation such as `--load x` read as run reads them,
    and an entry with no "run" names none. Raises argparse.ArgumentError for a flag run would refuse, such as one with
    no value."""
    words = [word for word in args if isinstance(word, str)] if isinstance(args, list) else []
    if "run" not in words:
        return None
    after = words[len(words) - words[::-1].index("run"):]
    parser = argparse.ArgumentParser(prog="coreforged-mcp run", add_help=False, exit_on_error=False)
    _add_run_arguments(parser)
    return parser.parse_known_args(after)[0].loadout


class UnknownLoadout(Exception):
    """A --loadout that no installed loadout answers to. The message is UNKNOWN_LOADOUT's words, filled in."""


def launch_values(flag: str | None, values) -> dict:
    """The variables a gateway starts with once `run --loadout` has had its say, from ``values``: the environment `run`
    was started with, or a client entry's env. The flag beats the environment, so a known loadout sets
    COREFORGED_LOADOUT and the caller it declares, and decides the plugins: COREFORGED_PLUGINS, which the gateway ranks
    above a loadout, is dropped, as `status --loadout` assumes. `run` puts the result in its own environment
    (_apply_loadout_flag), and the terminal route builds the gateway's environment from it
    (cfmcp_terminal.launch_values_of), so an entry resolves alike on both routes. Raises UnknownLoadout for a flag that
    no loadout answers to."""
    resolved = dict(values)
    if not flag:
        return resolved
    profiles = _load_all_loadouts()
    if flag not in profiles:
        available = ", ".join(sorted(profiles)) if profiles else "(none)"
        raise UnknownLoadout(UNKNOWN_LOADOUT.format(name=flag, available=available))
    resolved["COREFORGED_LOADOUT"] = flag
    resolved.pop("COREFORGED_PLUGINS", None)
    caller = _loadout_caller(flag)
    if caller:
        resolved["COREFORGED_CALLER"] = caller
    return resolved


def _apply_loadout_flag(args) -> int | None:
    """Set the environment from ``--loadout`` before the gateway is imported (launch_values). Returns a non-zero
    exit code when the loadout is unknown; None on success or when no flag was given."""
    loadout = getattr(args, "loadout", None)
    if not loadout:
        return None
    try:
        resolved = launch_values(loadout, os.environ)
    except UnknownLoadout as e:
        print(e, file=sys.stderr)
        return 1
    for key in os.environ.keys() - resolved.keys():
        del os.environ[key]
    os.environ.update({key: value for key, value in resolved.items() if os.environ.get(key) != value})
    return None


# What `install-plugin` says is next, by what was installed (I1a to I1c). A kit the buyer hasn't claimed is pointed to the
# menu's claim page, a kit already claimed on this computer is told so, and any other plugin docks only when the launch
# names it.
INSTALL_PLUGIN_NEXT = ("Next: claim it in your CoreForged menu. Ask your AI assistant: Open my CoreForged menu. "
                       "Then paste the Activation code from your purchase email.\n"
                       "If your AI assistant can't open the menu, run coreforged-mcp init once, then restart the "
                       "program you use to access your AI.\n"
                       "To claim from this terminal instead, run coreforged-mcp claim.")
INSTALL_PLUGIN_NEXT_CLAIMED = "It's already claimed on this computer. Open your CoreForged menu (coreforged-mcp menu) to see it."
INSTALL_PLUGIN_NEXT_OTHER = ("Any other plugin docks when COREFORGED_PLUGINS or a loadout names it, after you "
                             "restart the program you use to access your AI.")


def _install_plugin_next(plugin_name: str, is_a_kit: bool) -> str:
    """The line install-plugin ends with: the plugin's own kind of next step. A claim that can't be read counts as none."""
    if not is_a_kit:
        return INSTALL_PLUGIN_NEXT_OTHER
    from coreforged_mcp import cfmcp_kit_guides
    try:
        claimed = bool(cfmcp_kit_guides.saved_claim(plugin_name))
    except Exception:
        claimed = False
    return INSTALL_PLUGIN_NEXT_CLAIMED if claimed else INSTALL_PLUGIN_NEXT


def _under_home(path: str) -> str:
    """``path`` as a line shows it: a place under the home as ~/..., so no line names the buyer's home folder."""
    home = os.path.abspath(os.path.expanduser("~"))
    full = os.path.abspath(path)
    if os.path.normcase(full).startswith(os.path.normcase(home) + os.sep):
        return "~/" + full[len(home) + 1:].replace(os.sep, "/")
    return full


def _shadow_on_install(plugin_name: str, manifest: dict, dest: str) -> str | None:
    """The warning install-plugin prints when the copy it just installed will dock in place of the one the gateway
    ships (cfmcp_plugin_copy.shadow_note), or None."""
    from coreforged_mcp.cfmcp_kit_signature import shadow_note

    bundled_json = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins", plugin_name, "plugin.json")
    if not os.path.isfile(bundled_json):
        return None
    try:
        with open(bundled_json, encoding="utf-8") as f:
            bundled = json.load(f)
    except (OSError, ValueError):
        bundled = {}
    note = shadow_note(plugin_name, bundled if isinstance(bundled, dict) else {}, {**manifest, "_plugin_dir": dest})
    return note and note.replace(dest, _under_home(dest))  # the folder under the home, with ~


# What no folder name may hold, since it renders as nothing or as blank space: Unicode's Default_Ignorable_Code_Point,
# as the gateway strips it from plugin output, and the braille blank. _invisible adds the categories.
_INVISIBLE = ((0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5),
              (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x2800, 0x2800),
              (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8),
              (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))


def _invisible(c: str) -> bool:
    """Does ``c`` render as nothing, or as blank space other than the plain space? A control, format or surrogate code
    point, any space or separator but U+0020, a default-ignorable code point (the Hangul fillers among them) or the
    braille blank."""
    import unicodedata
    return c != " " and (unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zs", "Zl", "Zp")
                         or any(low <= ord(c) <= high for low, high in _INVISIBLE))


def _not_one_folder(name) -> bool:
    """Is ``name`` anything but one folder's name that stays where it's joined? install-plugin holds a plugin's name and
    each skill's name to the package's name rule (cfmcp_product_install.unsafe_name), as one part of at most 64
    characters, with no character that renders as nothing or as blank space but the plain one (_invisible), and with no
    space at its start or two in a row (_hidden_spaces), before either goes into a path."""
    from coreforged_mcp.cfmcp_product_install import unsafe_name
    return (not isinstance(name, str) or "/" in name or len(name) > 64 or unsafe_name(name)
            or any(_invisible(c) for c in name) or bool(_hidden_spaces(name)))


def _hidden_spaces(name) -> str:
    """Why ``name``'s spaces could let it pass for another name in a listing, or "" when they can't: a space at its
    start, or two in a row. The package's name rule refuses one at its end, and a single space inside a name stays
    allowed, since it shows as a gap."""
    if not isinstance(name, str):
        return ""
    if name.startswith(" "):
        return "it starts with a space, which is easy to miss in a listing"
    return "it holds two spaces in a row, which can look like one in a listing" if "  " in name else ""


def _repr_shown(text: str) -> str:
    """``text`` repr'd, always in single quotes with any of its own escaped, and with each character that renders as
    nothing escaped too, where repr would print it as it is."""
    shown = repr(text)
    if shown.startswith('"'):  # repr's double quotes, for a name holding ': its own ' would read as the name's end
        shown = "'" + shown[1:-1].replace("'", "\\'") + "'"
    return "".join((f"\\U{ord(c):08x}" if ord(c) > 0xFFFF else f"\\u{ord(c):04x}") if _invisible(c) else c
                   for c in shown)


def _quoted(name, at: int = 120) -> str:
    """``name`` as a line shows it (_repr_shown), so its quotes show where it starts and ends. A name shown longer than
    ``at`` characters is cut before it's quoted, never after, and the line says it was cut. A name that isn't text, as a
    manifest's can be, is shown by its repr's text, cut and quoted the same way."""
    if not isinstance(name, str):
        return _quoted(repr(name), at)
    if len(_repr_shown(name)) <= at:
        return _repr_shown(name)
    cut = name[:at]
    while cut and len(_repr_shown(cut)) > at - len(" (cut short)"):
        cut = cut[:-1]
    return f"{_repr_shown(cut)} (cut short)"


def _same_skill(folder: str, text: str) -> bool:
    """Does ``folder`` already hold this skill as written, so that writing it again replaces nothing?"""
    try:
        with open(os.path.join(folder, "SKILL.md"), encoding="utf-8") as f:
            return f.read() == text.replace("\r\n", "\n").replace("\r", "\n")
    except (OSError, UnicodeDecodeError):
        return False


def _owner_only(path, flags):
    """An opener that creates the file readable and writable by its owner only (0600 on POSIX)."""
    return os.open(path, flags, 0o600)


def _install_refused(why: str) -> None:
    print(f"Error: {why}, so nothing was installed.", file=sys.stderr)
    sys.exit(1)


# The ways of packing an entry that install-plugin unpacks: stored and deflated (zipfile.ZIP_STORED, ZIP_DEFLATED). Any
# other, and any encrypted entry, is refused from the zip's own directory before anything is read out of it.
_UNPACKED_METHODS = (0, 8)
# Why an entry whose size or checksum the zip states falsely is refused.
_FALSE_ENTRY = "isn't what the zip says it holds: its size or checksum doesn't match"
# Flag bits 5 and 6 (patched data, strong encryption), which zipfile can't unpack.
_UNPACKED_FLAGS_REFUSED = 0x20 | 0x40
# What install-plugin says when the system refuses one of its reads or writes. It names no path.
_OS_ERROR = ("install-plugin couldn't read or write the plugin's files ({kind}): the disk may be full, or another "
             "program may have one of them open")


def _install_os_error(e: OSError) -> None:
    """install-plugin's own line for an OS error while it stages, unpacks or swaps in a plugin, as from an antivirus
    lock or a full disk. It names no path, and exits 1; the caller's clean-up removes the staging copy."""
    print(f"Error: {_OS_ERROR.format(kind=type(e).__name__)}. Nothing was installed.", file=sys.stderr)
    sys.exit(1)


def _zip_refused(name, why: str) -> None:
    """install-plugin's own line for a zip it can't use. It names only the entry, or the zip's own file name, repr'd
    with both its quotes (_quoted), and exits 1 before anything is installed."""
    print(f"  Rejected: {_quoted(name)} {why}. Nothing was installed.", file=sys.stderr)
    sys.exit(1)


# What install-plugin says when the license server couldn't check the key. The server's own reply isn't shown.
_LICENSE_HINTS = {
    "unreachable": "The license server couldn't be reached. Check the connection and try again.",
    "api_error": "The license server couldn't check the key just now. Try again later.",
}


# The question `passthrough approve` asks, before the gateway starts. Its yes is
# kept for this plugin and exactly these names until it is taken back.
PASSTHROUGH_PROMPT = ("Let {product} have these values from your computer each time it starts: {names}? {product} can "
                      "read them and send them anywhere.{keys} [y/N] ")
PASSTHROUGH_KEYS = " These look like keys or passwords: {keys}."
PASSTHROUGH_UNSET = " (not set here)"


def cmd_passthrough(args):
    """Approve, or take back, the variables a proxied plugin's manifest names to pass through, in the buyer's own
    terminal (cfmcp_passthrough). Nothing is written without a real terminal's yes."""
    from coreforged_mcp import cfmcp_passthrough as passthrough
    from coreforged_mcp import cfmcp_terminal
    from coreforged_mcp.cfmcp_docked import _a_products_own_call

    if _a_products_own_call() or not cfmcp_terminal._at_a_terminal():
        print("Error: run this yourself, in your own terminal; nothing was changed.", file=sys.stderr)
        sys.exit(1)
    if args.action == "revoke":
        try:
            had_one = passthrough.revoke(args.plugin)
        except passthrough.NotSigned as e:  # changed under the write: no approval counts, this one included
            print(f"Error: {e}." if isinstance(e, passthrough.RecordChangedWhileWritten)
                  else f"Error: {e}; nothing was taken back.", file=sys.stderr)
            sys.exit(1)
        except OSError as e:
            print(f"Error: the approval couldn't be taken back ({type(e).__name__}).", file=sys.stderr)
            sys.exit(1)
        print("Taken back." if had_one else f"There was no approval for {args.plugin}.")
        return
    from coreforged_mcp import cfmcp_gateway as gateway_module  # importing it docks the loadout: after the checks
    manifest = gateway_module._discover_plugins().get(args.plugin)
    names = gateway_module._passthrough_names(manifest) if isinstance(manifest, dict) and manifest.get("type") == "proxy" else ()
    if not names:
        print(f"Error: {args.plugin} isn't a proxied plugin whose manifest names values to pass through; nothing "
              "was changed.", file=sys.stderr)
        sys.exit(1)
    shown = [name + ("" if name in os.environ else PASSTHROUGH_UNSET) for name in names]
    keys = [name for name in names if cfmcp_terminal._looks_like_a_key(name)
            or passthrough.value_looks_like_a_key(os.environ.get(name))]
    product = gateway_module._product_name(args.plugin)
    not_dropped = cfmcp_terminal._dropped_before_asking()
    if not_dropped:
        print(f"Error: {not_dropped}. Nothing was approved.", file=sys.stderr)
        sys.exit(1)
    said = _ask_at_the_console(PASSTHROUGH_PROMPT.format(product=product, names=", ".join(shown),
                                                         keys=PASSTHROUGH_KEYS.format(keys=", ".join(keys)) if keys else ""))
    if said.strip().lower() not in ("y", "yes"):
        print("Nothing was approved.")
        return
    try:
        passthrough.approve(args.plugin, names, keys)
    except passthrough.NotSigned as e:
        print(f"Error: {e}; nothing was approved.", file=sys.stderr)
        sys.exit(1)
    except OSError as e:
        print(f"Error: the approval couldn't be written ({type(e).__name__}); nothing was approved.", file=sys.stderr)
        sys.exit(1)
    print(f"Approved for {product}: {', '.join(names)}. It takes effect when the gateway next starts.")


# What dock-keep and dock-clear say.
HELD_LINE = "  {product} ({plugin}): the record says since {since}, given by {by}"
HELD_NONE = "No standing yeses are held. Nothing was changed."
HELD_RETIRED = ("The file changed while it was being cleared, so the standing yes's signature was retired: each product "
                "needs a new yes.")
HELD_KEEP = ("These standing yeses can't be checked against the KeyRing's signature, so they're held and don't count:\n"
             "{lines}\nThat can happen to a yes from an earlier version, one given before the KeyRing first ran, or one "
             "changed outside CoreForged. Keep them only if you gave them. Type y to keep them, so an agent may dock "
             "these products with no question, or anything else to leave them held: ")
HELD_CLEAR = "These standing yeses are held:\n{lines}\nType y to clear them, or anything else to leave them held: "
# S-34. Said before dock-keep asks, so the buyer sees what will be on once they agree.
HELD_KEEP_ON = ("If you keep them, these will be on: {on}. Every other product will be off until you ask Claude to open your "
                "CoreForged menu and turn it on there, because CoreForged can't check what else the file held.")
HELD_KEPT = "Kept: {products}. An agent may dock them with no question from now on."
# S-34. Said after dock-clear, which writes every product off, since it can't check what else the file held.
HELD_CLEARED_OFF = ("CoreForged can't check what else that file held, so every product is off until you ask Claude to open your "
                    "CoreForged menu and turn it on there.")
HELD_CLEARED = "Cleared: {products}. An agent needs a new yes to dock them."
HELD_REFUSED = {
    "not_signed": "the KeyRing's signing isn't set up yet: start the gateway once, then run this again",
    "changed": "the held standing yeses changed while you were asked: run this again to see them",
    "swapped": "another program changed the standing yes while your keep was being written, so it wasn't signed and "
               "nothing in it counts: run this again to see what's held",
    "not_retired": "the KeyRing's signature for the standing yes couldn't be retired, so an old copy of it could "
                   "still count: run this again",
    "busy": "another program is changing the standing yes: try again in a moment",
    "newer": "a newer gateway wrote the standing yes: update this one",
}


def cmd_dock_held(args):
    """dock-keep and dock-clear: keep the standing yeses that are held (cfmcp_docked.held_standing), so they count, or
    clear them, in the buyer's own terminal. Nothing is written without a real terminal's yes, and dock-keep keeps
    exactly the yeses it showed."""
    from coreforged_mcp import cfmcp_docked as docked
    from coreforged_mcp import cfmcp_terminal
    from coreforged_mcp.cfmcp_dock_request import product_name

    if docked._a_products_own_call() or not cfmcp_terminal._at_a_terminal():
        print("Error: run this yourself, in your own terminal; nothing was changed.", file=sys.stderr)
        sys.exit(1)
    held = docked.held_standing()
    if not held:
        print(HELD_NONE)
        return
    lines = "\n".join(HELD_LINE.format(product=product_name(plugin) or plugin, plugin=plugin, since=record["since"],
                                       by=record["by"]) for plugin, record in held.items())
    keep = args.command == "dock-keep"
    not_dropped = cfmcp_terminal._dropped_before_asking()
    if not_dropped:
        print(f"Error: {not_dropped}. Nothing was changed.", file=sys.stderr)
        sys.exit(1)
    shown = ""
    if keep:
        on = [product_name(plugin) or plugin for plugin, record in held.items() if record.get("by") != "terminal-once"]
        shown = HELD_KEEP_ON.format(on=", ".join(on) or "none") + "\n"
        print(shown, end="")
    if _ask_at_the_console((HELD_KEEP if keep else HELD_CLEAR).format(lines=lines), context=shown).strip().lower() not in ("y", "yes"):
        print("Nothing was changed.")
        return
    try:
        done = docked.keep_held(held) if keep else docked.clear_held()
    except docked.StandingYesRefused as refused:
        why = HELD_REFUSED.get(refused.code, "run this yourself, in your own terminal")
        print(f"Error: {why}." if refused.code == "swapped" else f"Error: {why}; nothing was changed.", file=sys.stderr)
        sys.exit(1)
    except OSError as e:
        retired = docked.retired_words(e)  # the signature was retired before the error, so no yes counts now
        print(f"Error: {retired}." if retired else
              f"Error: the standing yes couldn't be changed ({type(e).__name__}); nothing was changed.", file=sys.stderr)
        sys.exit(1)
    products = ", ".join(product_name(plugin) or plugin for plugin in done)
    if done:
        print((HELD_KEPT if keep else HELD_CLEARED).format(products=products))
        if not keep:
            print(HELD_CLEARED_OFF)
    else:  # nothing held to clear, but a file that changed under the lock has its signature retired all the same
        print(HELD_RETIRED if getattr(done, "retired", False) else HELD_NONE)


_INSTALLED = "Installed plugin '{name}' to the plugins folder."  # install-plugin's success line
_NEEDS_KEY_HERE = "Error: plugin '{name}' requires a license key."
_VALIDATING = "Validating license key for '{name}'..."


def _key_typed_here(plugin_name, show=None):
    """The license key a person types for ``plugin_name`` at this terminal, or None. It's hidden as they type it,
    unless they chose to see it (--show or COREFORGED_SHOW_TYPING), and the prompt says which. Nothing is asked where
    nobody is at the terminal or a product's own code runs this, and an empty answer or the end of input is no key.
    Where the prompt can't read a key, its own advice is printed, such as a window that can hide typing. The key is
    never printed."""
    from coreforged_mcp.cfmcp_docked import _a_products_own_call
    from coreforged_mcp.cfmcp_licensing import _KEY_PROMPT, _KEY_PROMPT_SHOWN, _said
    from coreforged_mcp.cfmcp_terminal import _at_a_terminal
    if not _at_a_terminal() or _a_products_own_call():
        return None
    prompt = _said(_KEY_PROMPT_SHOWN if show_typing_enabled(show) else _KEY_PROMPT, plugin_name)
    try:
        typed = read_secret(prompt, show=show)
    except SecretInputError as e:
        print(f"  {e}", file=sys.stderr)
        return None
    return typed.strip() or None


# install-plugin's question when a kit's guides are sealed for a buyer this computer has no claim for. The shard is
# read as a licence key is (read_secret), hidden as it's typed, and is used for the check
# alone; nothing keeps it.
SHARD_PROMPT = "Please enter the Activation code from your email"


def _sealed_guide_records(plugin_name: str, bundle=None) -> list[tuple[str, str]]:
    """The records install-plugin opens a sealed guide with: the buyer's claimed ones for the kit's product, else the
    shard they type from their purchase email, under each slug the product sells under. It's asked only where a person
    is at the terminal and no product's own code runs this, and read hidden unless they chose to see it (--show's
    COREFORGED_SHOW_TYPING), as _key_typed_here reads a licence key. With neither, none, and the guide is refused."""
    from coreforged_mcp import cfmcp_kit_signature as kit_signature
    from coreforged_mcp import cfmcp_product_install as products
    from coreforged_mcp.cfmcp_docked import _a_products_own_call
    from coreforged_mcp.cfmcp_terminal import _at_a_terminal

    records = kit_signature.claimed_records_for(plugin_name)
    if records or not _at_a_terminal() or _a_products_own_call():
        return records
    if bundle is not None:  # install-bundle asks once for every kit, and each code is tried on each kit
        return bundle.records_for(plugin_name)
    try:
        typed = read_secret(f"{SHARD_PROMPT}: ")
    except SecretInputError as e:
        print(f"  {e}", file=sys.stderr)
        return []
    shard = typed.strip() if isinstance(typed, str) else ""
    return [(shard, slug) for slug in products.slugs_for(str(plugin_name).casefold())] if shard else []


def _plan_skills(zf, names, args, skills_dir, plugin=None) -> list:
    """The skills in the open zip ``zf`` to install, each as (name, folder, text, record): each name is checked, and
    none already in ``skills_dir`` is replaced unless the person asked, but the kit's own. A skill is the kit's own
    when its text has its hash in a record of kit ``plugin`` that the release key verifies, the installed copy's or a
    remembered kit folder's (cfmcp_kit_guides); ``record`` is that record, else None. The kit's own is replaced
    without asking and named in the reply, and only a skill the person wrote or changed stops the run. A skill that
    can't be installed ends the run with exit 1, before anything is written. Used by install-plugin, and by
    install-bundle for the KeyRing's kit."""
    import zipfile
    import zlib

    skills, own = [], {}  # own: the kit's own skills among those already there, by name, each with the record that says so
    if not getattr(args, "no_skills", False):
        for member in sorted(n for n in names if re.match(r"^skills/[^/]+\.md$", n)):
            try:
                skill_text = zf.read(member).decode("utf-8")
            except (zipfile.BadZipFile, zlib.error, EOFError):  # a size or checksum the zip states falsely
                _zip_refused(member, _FALSE_ENTRY)
            except UnicodeDecodeError:  # a skill is UTF-8 text
                _zip_refused(member, "isn't UTF-8 text")
            skill_name = _skill_name_from_frontmatter(skill_text) or os.path.splitext(os.path.basename(member))[0]
            if _not_one_folder(skill_name):
                spaces = _hidden_spaces(skill_name)
                _install_refused(f"the skill in {_quoted(member, 80)} is named {_quoted(skill_name, 80)}, "
                                 "which isn't one folder name in the skills folder"
                                 + (f" ({spaces})" if spaces else ""))
            folder = os.path.join(skills_dir, skill_name)
            if os.path.lexists(folder) and not os.path.isdir(folder):
                _install_refused(f"{_quoted(skill_name, 80)} in the skills folder is a file, not a skill's folder")
            skills.append((skill_name, folder, skill_text))
        if len({name.casefold() for name, _, _ in skills}) < len(skills):
            _install_refused("two of the plugin's skills have the same name")
        taken = [(name, folder) for name, folder, text in skills
                 if os.path.lexists(folder) and not _same_skill(folder, text)]
        if taken and plugin:
            from coreforged_mcp import cfmcp_kit_guides as kit_guides
            records = kit_guides.skill_records(plugin, os.path.join(os.path.expanduser("~"), ".coreforged", "plugins", plugin))
            for name, folder in taken:
                record = kit_guides.own_skill_record(folder, records)
                if record is not None:
                    own[name] = record
        asked = [name for name, _folder in taken if name not in own]
        if asked and getattr(args, "leave_owners_skills", False):
            # The menu's rule (cfmcp_menu_extras): a skill the owner wrote or changed is never replaced and never stops the install. It is left as it is,
            # named in args.left_skills for the count, and the kit's other skills install.
            args.left_skills = list(asked)
            skills = [one for one in skills if one[0] not in asked]
        elif asked and not getattr(args, "replace_skills", False):
            named = ", ".join(_quoted(name, 80) for name in asked)
            print(f"Error: the skills folder already has a skill named {named}, so nothing was installed.",
                  file=sys.stderr)
            print("  Run it again with --replace-skills to replace it, or with --no-skills to install the plugin "
                  "without its skills.", file=sys.stderr)
            sys.exit(1)
    return [(name, folder, text, own.get(name)) for name, folder, text in skills]


def _land_skills(skills: list):
    """Write each skill ``_plan_skills`` returned. Returns the folders that landed, how many didn't, why each didn't,
    and the kit's own skills it replaced without asking, as (name, record). A skill that was the kit's own when it was
    planned is checked again just before it is written, since the key prompt and the swap came between the two: one
    that no longer has a text its record lists is the owner's now, and is left as it is."""
    skills_installed, skills_not_installed, skills_why, replaced = [], 0, [], []
    for skill_name, folder, skill_text, record in skills:  # each one checked before anything was written
        if record is not None:
            from coreforged_mcp import cfmcp_kit_guides as kit_guides
            if kit_guides.own_skill_record(folder, [record]) is None:  # the record found when it was planned, held here
                skills_not_installed += 1
                skills_why.append(_skill_not_installed(skill_name, _SKILL_CHANGED))
                continue
        landed = _install_skill(skill_name, skill_text, skills_why)
        if landed is None:
            skills_not_installed += 1
            continue
        if landed not in skills_installed:  # each folder once, as it lands on disk
            skills_installed.append(landed)
        if record is not None:  # the kit's own, replaced without asking
            replaced.append((skill_name, record))
    return skills_installed, skills_not_installed, skills_why, replaced


# What install-plugin says of a zip the menu won't install (args.kits_only): only a CoreForged kit that the release key signed goes in from the menu.
KITS_ONLY_DRAFT = ("Error: the menu installs only CoreForged kits that CoreForged's release key signed, so nothing was installed. "
                   "If you trust where it came from, run coreforged-mcp install-plugin on the file at your terminal.")


def cmd_install_plugin(args):
    """Install a plugin from a zip file. A CoreForged kit (cfmcp_kit_signature.is_kit) installs only when the release
    key signed it as it stands, and its signed record is kept beside it for the gateway's check at each dock.

    Every check runs before anything is changed: the plugin's name and each skill's name must be one folder name, and
    every file's path must stay inside the plugin's folder. The copy is unpacked in a staging folder and swapped in, so
    an earlier copy stays until the new one has taken its place. A skill already in ~/.claude/skills is replaced only
    with --replace-skills, but one the kit shipped before, which a record the release key signed lists by its hash, is
    replaced without it (_plan_skills), and the reply names it."""
    import http.client
    import io
    import secrets
    import shutil
    import zipfile
    import zlib

    from coreforged_mcp import cfmcp_product_install as package
    from coreforged_mcp.cfmcp_product_install import _swap, unsafe_name

    zip_path = args.path
    held = getattr(args, "archive", None)  # the menu's held bytes (cfmcp_menu_extras): the zip it counted, so the file on disk is never read again
    zip_name = os.path.basename(zip_path)  # a line names the zip by its file name alone
    zip_shown = _quoted(zip_name)  # quoted as _zip_refused does, so both quotes show where it ends
    if held is None and not os.path.isfile(zip_path):
        print(f"Error: {zip_shown} not found", file=sys.stderr)
        sys.exit(1)
    if (os.path.getsize(zip_path) if held is None else len(held)) > package.MAX_PACKAGE_BYTES:
        _install_refused(f"{zip_shown} is over {package.MAX_PACKAGE_BYTES // 2**20} MB")

    user_dir = os.path.join(os.path.expanduser("~"), ".coreforged", "plugins")
    skills_dir = os.path.join(os.path.expanduser("~"), ".claude", "skills")

    try:
        archive = zipfile.ZipFile(zip_path if held is None else io.BytesIO(held), "r")
    except (zipfile.BadZipFile, zlib.error, EOFError, UnicodeDecodeError):  # not a zip, cut short, or names unread
        _zip_refused(os.path.basename(zip_path), "isn't a zip that can be read: it's damaged or cut short")
    with archive as zf:
        # The package installer's caps, from the zip's own directory, before anything is read out of it.
        entries = zf.infolist()
        if len(entries) > package.MAX_ENTRIES:
            _install_refused(f"the zip has more than {package.MAX_ENTRIES} entries")
        if (any(info.file_size > package.MAX_ENTRY_BYTES for info in entries)
                or sum(info.file_size for info in entries) > package.MAX_UNPACKED_BYTES):
            _install_refused(f"the zip unpacks to more than the installer allows ({package.MAX_ENTRY_BYTES // 2**20} MB "
                             f"a file, {package.MAX_UNPACKED_BYTES // 2**20} MB in all)")
        for info in entries:  # packed only in ways install-plugin unpacks, and not encrypted (check_package's rule)
            if package.is_encrypted(info):
                _zip_refused(info.filename, "is encrypted")
            if info.compress_type not in _UNPACKED_METHODS or info.flag_bits & _UNPACKED_FLAGS_REFUSED:
                why = ("it uses strong encryption" if info.flag_bits & 0x40 else
                       "it holds patched data" if info.flag_bits & 0x20 else
                       "only stored and deflated entries are")
                _zip_refused(info.filename, f"is packed in a way install-plugin doesn't unpack: {why}")
        names = zf.namelist()
        manifest_candidates = [n for n in names if n.endswith("plugin.json")]
        if not manifest_candidates:
            if getattr(args, "in_bundle", False) and package.is_keyring_kit(zf):
                return _install_the_keyring_kit(zf, names, args, zip_shown)  # install-plugin alone refuses it
            print("Error: no plugin.json found in archive", file=sys.stderr)
            sys.exit(1)

        manifest_path = manifest_candidates[0]
        if zf.getinfo(manifest_path).file_size > package.MAX_MANIFEST_BYTES:
            _install_refused(f"{_quoted(manifest_path)} is over {package.MAX_MANIFEST_BYTES // 1024} KB")
        try:
            manifest_data = json.loads(zf.read(manifest_path))
        except (zipfile.BadZipFile, zlib.error, EOFError):  # a size or checksum the zip states falsely
            _zip_refused(manifest_path, _FALSE_ENTRY)
        except (ValueError, RecursionError):  # not JSON, or nested too deeply to read
            manifest_data = None
        if not isinstance(manifest_data, dict):
            _install_refused(f"{_quoted(manifest_path)} isn't a JSON object")
        if args.key:  # a licensed install writes the manifest back with its key, so find one too deep to write first
            try:
                json.dump(manifest_data, io.StringIO(), indent=2)  # as the write below does, through the same encoder
            except RecursionError:
                _install_refused(f"{_quoted(manifest_path)} isn't a JSON object")
        plugin_name = manifest_data.get("name", os.path.basename(zip_path).replace(".zip", ""))
        if _not_one_folder(plugin_name):
            rule = _hidden_spaces(plugin_name) or "1 to 64 characters, with no \"/\", \"\\\", \":\" or \"..\""
            _install_refused(f"the plugin's name {_quoted(plugin_name, 80)} isn't one folder name in the plugins "
                             f"folder ({rule})")

        from coreforged_mcp import cfmcp_kit_signature as kit_signature
        kit = kit_signature.is_kit(plugin_name)
        if getattr(args, "kits_only", False) and not (kit and kit_signature.enforcing()):  # the menu takes only a kit the release key signs
            print(KITS_ONLY_DRAFT, file=sys.stderr)
            sys.exit(1)
        if kit and not kit_signature.enforcing():
            print(kit_signature.unchecked_note(plugin_name, zip_shown, "installed"), file=sys.stderr)
        elif kit:  # before the licence check and before any earlier copy is touched
            try:  # a guide the download sealed opens with the buyer's record, read or asked for only if one is sealed
                kit_signature.check_archive(
                    zf, plugin_name, claimed=lambda: _sealed_guide_records(plugin_name, getattr(args, "bundle_codes", None)))
            except kit_signature.KitRefused as refused:
                print(kit_signature.install_refusal(zip_shown, plugin_name, refused.code), file=sys.stderr)
                sys.exit(1)

        # The files: every path is checked before anything is written or moved.
        prefix = os.path.dirname(manifest_path)
        members = []
        for member in names:
            if prefix and not member.startswith(prefix + "/"):
                continue
            rel = member[len(prefix):].lstrip("/") if prefix else member
            if not rel or rel.endswith("/"):
                continue
            if ".." in rel.split("/") or ".." in rel.split("\\"):
                print(f"  Rejected: path traversal in {_quoted(rel)}. Nothing was installed.", file=sys.stderr)
                sys.exit(1)
            if unsafe_name(rel):
                print(f"  Rejected: unsafe name {_quoted(rel)}. Nothing was installed.", file=sys.stderr)
                sys.exit(1)
            members.append((member, rel))

        skills = _plan_skills(zf, names, args, skills_dir, plugin_name)

        plan = getattr(args, "plan", None)
        if plan is not None:  # the menu's count (cfmcp_menu_extras): every check above has run, and nothing is asked, written or changed
            plan.update(plugin=plugin_name, version=manifest_data.get("version"), kit=bool(kit), signed=bool(kit and kit_signature.enforcing()),
                        license_required=bool(manifest_data.get("license_required", False)), files=len(members), skills=skills,
                        left=list(getattr(args, "left_skills", [])))
            return

        if manifest_data.get("license_required", False) and not args.key:
            args.key = _key_typed_here(plugin_name, show=getattr(args, "show", None))
        if args.key:
            manifest_data["license_key"] = args.key

        if manifest_data.get("license_required", False):
            if not args.key:
                from coreforged_mcp.cfmcp_licensing import _ADD_KEY, _said_quoted
                print(_said_quoted(_NEEDS_KEY_HERE, plugin_name), file=sys.stderr)
                print(f"  {_ADD_KEY}", file=sys.stderr)
                sys.exit(1)

            from coreforged_mcp.cfmcp_licensing import (_ACTIVATION_PROMPT, _ACTIVATION_UNKNOWN, _said, _said_quoted,
                                                        activate_once, validate_key)
            # A call that ends in an exception of its own, not a reply it reads, gets install-plugin's own line: a
            # connection dropped, reset or cut short is "unreachable", and a reply that isn't the JSON object the call
            # reads, or one nested too deeply to read, is "api_error". Neither shows the exception's text.
            cut_off, unread = (OSError, http.client.HTTPException), (ValueError, AttributeError, RecursionError)
            print(_said_quoted(_VALIDATING, plugin_name))
            try:
                result = validate_key(args.key, manifest_data.get("organization_id"))
            except cut_off:
                result = {"valid": False, "status": "unreachable"}
            except unread:
                result = {"valid": False, "status": "api_error"}
            if not result["valid"]:
                print(f"Error: license key is not valid — {result.get('status', 'unknown')}", file=sys.stderr)
                if result.get("status") in _LICENSE_HINTS:
                    print(f"  {_LICENSE_HINTS[result['status']]}", file=sys.stderr)
                sys.exit(1)

            print("License valid.")
            # An activation is spent only on a person's own yes, typed at this terminal, and never twice for one
            # install. It asks only where the terminal's checks pass, and the end of input is a no.
            from coreforged_mcp.cfmcp_docked import _a_products_own_call
            from coreforged_mcp.cfmcp_terminal import _at_a_terminal, _dropped_before_asking
            organization = manifest_data.get("organization_id")
            state = activate_once(plugin_name, args.key, organization)
            if state["activation"] != "active" and _at_a_terminal() and not _a_products_own_call():
                if state["activation"] == "unconfirmed":
                    print(state["message"])
                not_dropped = _dropped_before_asking()
                if not_dropped:  # not asked, so no activation is spent
                    print(f"Error: {not_dropped}.", file=sys.stderr)
                    answer = ""
                else:
                    try:
                        answer = _ask_at_the_console(_said(_ACTIVATION_PROMPT, plugin_name))
                    except EOFError:
                        answer = ""
                if answer.strip().lower() == "yes":
                    try:
                        state = activate_once(plugin_name, args.key, organization, yes=True)
                    except cut_off + unread:  # its pending record was saved first, so one may have been spent
                        state = {"activation": "unconfirmed", "message": _said(_ACTIVATION_UNKNOWN, plugin_name)}
            if state["activation"] == "active":
                print("Activated.")
            else:
                print(state.get("message") or f"Warning: activation failed — {state.get('error', 'unknown')}",
                      file=sys.stderr)

        # Unpack beside the plugin's folder, then swap the new copy in. An earlier copy is moved aside first and
        # removed only once the new one has taken its place; a failure leaves it as it was.
        dest = os.path.join(user_dir, plugin_name)
        staging = os.path.join(user_dir, f"_staging-{plugin_name}-{secrets.token_hex(4)}")
        try:
            os.makedirs(user_dir, exist_ok=True)
            os.mkdir(staging)
        except OSError as e:  # an antivirus lock or a full disk
            _install_os_error(e)
        try:
            root = os.path.normcase(os.path.realpath(staging)) + os.sep
            unpacked = 0
            for member, rel in members:
                if args.key and rel == "plugin.json":
                    continue  # written below, owner-only, with the key
                target = os.path.join(staging, rel)
                if not os.path.normcase(os.path.realpath(target)).startswith(root):
                    print(f"  Rejected: path escape in {_quoted(rel)}. Nothing was installed.", file=sys.stderr)
                    sys.exit(1)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                size = 0
                try:
                    with zf.open(member) as source, open(target, "wb") as out:  # streamed, counting what is written
                        while chunk := source.read(64 * 1024):
                            size += len(chunk)
                            unpacked += len(chunk)
                            if size > package.MAX_ENTRY_BYTES or unpacked > package.MAX_UNPACKED_BYTES:
                                print(f"  Rejected: {_quoted(rel)} unpacks to more than the installer allows. Nothing "
                                      "was installed.", file=sys.stderr)
                                sys.exit(1)
                            out.write(chunk)
                except UnicodeDecodeError:  # the name in the entry's own header, which the zip says is UTF-8
                    print(f"  Rejected: {_quoted(rel)} isn't what the zip says it holds: its name inside the zip "
                          "can't be read. Nothing was installed.", file=sys.stderr)
                    sys.exit(1)
                except (zipfile.BadZipFile, zlib.error, EOFError):  # a size or checksum, or a name that differs
                    print(f"  Rejected: {_quoted(rel)} isn't what the zip says it holds: its size or checksum doesn't "
                          "match. Nothing was installed.", file=sys.stderr)
                    sys.exit(1)

            if args.key:  # the gateway reads the key here at each dock, so it is kept here, readable by its owner only
                with open(os.path.join(staging, "plugin.json"), "x", encoding="utf-8", opener=_owner_only) as f:
                    json.dump(manifest_data, f, indent=2)

            if kit:
                kit_signature.keep_record(zf, staging)
            _swap(staging, dest, os.path.join(user_dir, f"_previous-{plugin_name}-{secrets.token_hex(4)}"))
        except kit_signature.KitRefused as refused:  # the zip changed after its check
            print(kit_signature.install_refusal(zip_shown, plugin_name, refused.code), file=sys.stderr)
            sys.exit(1)
        except OSError as e:  # an antivirus lock or a full disk while unpacking or swapping in
            _install_os_error(e)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        shadow = _shadow_on_install(plugin_name, manifest_data, dest)
        if shadow and getattr(args, "in_bundle", False):  # a bundle replaces the gateway's copy on purpose
            args.shadows = plugin_name
        elif shadow:
            print(shadow, file=sys.stderr)

        skills_installed, skills_not_installed, skills_why, replaced = _land_skills(skills)

    from coreforged_mcp.cfmcp_licensing import _said_quoted
    print(_said_quoted(_INSTALLED, plugin_name))  # a plain name only, and no path under the home folder
    from coreforged_mcp import cfmcp_kit_signature as _kit_signature
    is_a_kit = _kit_signature.is_kit(plugin_name)
    if is_a_kit:  # S-35: the guide in the folder the buyer unzipped opens with their claim
        from coreforged_mcp import cfmcp_kit_guides
        near = getattr(args, "guides_near", None) or args.path  # a kit unpacked from a release zip: look beside that zip
        for line in cfmcp_kit_guides.lines_for(cfmcp_kit_guides.after_install(near, plugin_name, dest)):
            print(line)  # a guide that stayed sealed, or a folder that couldn't be used, is told
    if skills_installed or skills_not_installed:
        print(_skills_line(skills_installed, skills_not_installed))
    for line in _replaced_lines(replaced):  # each of the kit's own skills it replaced without asking, and the record
        print(line)
    for line in skills_why:  # each skill that wasn't installed, and why; the plugin itself is in place
        print(line, file=sys.stderr)
    if not getattr(args, "in_bundle", False):  # install-bundle ends once, with the one next step for every kit
        print(_install_plugin_next(plugin_name, is_a_kit))


# --- install-bundle: every kit in a release zip or a folder of kit zips, each by install-plugin's own checks ------------

# What install-bundle says. All of it is draft wording, for the buyer's sheet.
INSTALL_BUNDLE_HELP_DRAFT = ("Install every kit in a release zip, or in a folder of kit zips, one after another. A kit "
                             "that can't be installed stops nothing else")
INSTALL_BUNDLE_PATH_HELP_DRAFT = "A release .zip that holds kit .zip files, or a folder of kit .zip files"
INSTALL_BUNDLE_NO_SKILLS_HELP_DRAFT = "Don't install the kits' bundled skills/*.md to ~/.claude/skills/"
INSTALL_BUNDLE_REPLACE_SKILLS_HELP_DRAFT = ("Also replace a skill in ~/.claude/skills/ that has the same name as one of a "
                                            "kit's, when it is one you wrote or changed. A skill a kit shipped earlier is "
                                            "replaced without this flag when a signed record of the kit on this PC "
                                            "lists it")
INSTALL_BUNDLE_KIT_DRAFT = "Kit {number} of {total}: {zip}"
INSTALL_BUNDLE_OK_DRAFT = "  {zip}: installed"
INSTALL_BUNDLE_FAILED_DRAFT = "  {zip}: NOT installed. {why}"
INSTALL_BUNDLE_ALL_DRAFT = "Installed all {total} {kits}."
INSTALL_BUNDLE_SOME_DRAFT = "Installed {ok} of {total} {kits}."
INSTALL_BUNDLE_NONE_DRAFT = "No kit was installed."
INSTALL_BUNDLE_KEYRING_DRAFT = "The KeyRing comes with the gateway, so there is no plugin to install."
INSTALL_BUNDLE_OK_KEYRING_DRAFT = ("  {zip}: installed (the KeyRing comes with the gateway, so only its skills "
                                   "needed adding)")
INSTALL_BUNDLE_OK_SHADOW_DRAFT = ("  {zip}: installed (it is used in place of the copy that comes with the gateway; to go "
                                  "back to that copy, delete the folder ~/.coreforged/plugins/{plugin})")
INSTALL_BUNDLE_AGAIN_DRAFT = ("A kit that wasn't installed is as it was. Fix what its line says, then run coreforged-mcp "
                              "install-bundle again, or coreforged-mcp install-plugin on that kit's zip.")
INSTALL_BUNDLE_AGAIN_RELEASE_DRAFT = ("A kit that wasn't installed is as it was. Fix what its line says, then run "
                                      "coreforged-mcp install-bundle again on the release zip. To leave out one of two zips "
                                      "for the same plugin, unzip the release into a folder, delete the one you don't "
                                      "want, and run install-bundle on that folder.")
INSTALL_BUNDLE_NEXT_DRAFT = ("Next: do these in order, and restart only once, at the end.\n"
                             "1. If your AI app doesn't list CoreForged yet, run coreforged-mcp init. For Claude "
                             "Code, run it in your project folder, where it writes .mcp.json. For Claude Desktop, "
                             "run coreforged-mcp init --client claude-desktop. Either way, init prints its own line "
                             "about restarting. Don't restart yet. Step 3 is the only restart.\n"
                             "2. Claim every kit in one visit to your CoreForged menu. If you ran init in step 1, "
                             "run coreforged-mcp claim to open it from this terminal, because your AI app can't see "
                             "CoreForged until the restart. If you didn't, ask your AI assistant: Open my CoreForged "
                             "menu. Paste the Activation code or codes from your purchase email there.\n"
                             "3. Restart the program you use to access your AI, once. For Claude Desktop, quit it "
                             "completely and open it again. Every kit's tools arrive together.")
INSTALL_BUNDLE_REFUSED_DRAFT = {  # the whole bundle, said as install-plugin says a zip it can't use
    "not_found": "{name} was not found",
    "not_a_zip": "{name} isn't a folder or a zip that can be read: it's damaged or cut short",
    "unreadable": "{name} can't be read",
    "none": "{name} holds no kit zip",
    "too_many": "{name} holds more than {most} kit zips",
    "too_many_entries": "{name} holds more than {entries} files, which is more than the installer reads",
    "too_big": "{name} holds kit zips that unpack to more than the installer allows ({mb} MB in all)",
    "disk": "{name}'s kit zips couldn't be unpacked here: the disk may be full, or another program may have the folder open",
}
INSTALL_BUNDLE_PROBLEM_DRAFT = {  # one kit zip the release zip couldn't give up
    "unsafe_name": "Rejected: its name isn't a file name this computer can use. Nothing was installed.",
    "encrypted": "Rejected: it is encrypted inside the release zip. Nothing was installed.",
    "too_big": "Rejected: it is over {mb} MB. Nothing was installed.",
    "duplicate": ("Rejected: it and {others} install the same plugin, so none of them was installed. Keep one "
                  "and run install-bundle again."),
    "unreadable": "Rejected: it can't be read from the release zip: it's damaged or cut short. Nothing was installed.",
}
INSTALL_BUNDLE_NO_REASON_DRAFT = "install-plugin refused it and gave no reason."
INSTALL_BUNDLE_BROKE_DRAFT = "Error: install-plugin stopped on an unexpected {kind}. Nothing was installed."
INSTALL_BUNDLE_CODES_PROMPT_DRAFT = ("Please enter your Activation codes from your email, all on one line with a "
                                     "space between them: ")  # asked once, and only if a kit's guides are sealed
INSTALL_BUNDLE_ONE_KIT_PROMPT_DRAFT = ("None of those codes opens {product}. Please enter its Activation code, "
                                       "or press Enter to leave it out: ")


_OK_KEYRING = object()  # the KeyRing's kit installed: its skills, and no plugin


class _StderrCopy:
    """Passes what is written to ``stream`` straight on, and keeps a copy, so a kit's own refusal can be named again in
    the closing lines."""

    def __init__(self, stream):
        self._stream = stream
        self.seen = []

    def write(self, text):
        self.seen.append(text)
        return self._stream.write(text)

    def flush(self):
        self._stream.flush()

    def __getattr__(self, name):  # isatty, encoding and the rest are the stream's own
        return getattr(self._stream, name)


def _first_line(seen: list) -> str:
    """The first line a kit's refusal wrote, cut at 300 characters, or "" when it wrote none."""
    for line in "".join(seen).splitlines():
        if line.strip():
            return line.strip()[:300]
    return ""


_MOST_CODES = 24  # a paste of more codes than any bundle holds is cut here
_LONGEST_CODE = 256


def _codes_typed_here(prompt: str) -> list[str]:
    """The Activation codes a person types or pastes at ``prompt``, hidden as they are typed: one line, with a space (or a
    comma) between codes. Whatever is already pasted behind that line is dropped, so it can't answer the next question or
    land in the shell, and a kit it was meant for is asked about alone. Where the terminal can't hide typing, its own
    advice is printed and there are none. No code is ever printed."""
    from coreforged_mcp.cfmcp_terminal import _dropped_before_asking

    try:
        typed = read_secret(prompt)
    except SecretInputError as e:
        print(f"  {e}", file=sys.stderr)
        return []
    _dropped_before_asking()  # what is left of a pasted block; failing to drop it is no reason to stop
    pieces = re.split(r"[\s,;]+", typed.strip()) if isinstance(typed, str) else []
    return [piece for piece in pieces if piece and len(piece) <= _LONGEST_CODE][:_MOST_CODES]


class _BundleCodes:
    """The Activation codes one install-bundle run has been given, and the one question it puts for them. A kit whose
    guides are sealed for the buyer, with no claim saved on this computer, needs a code to open them. The person pastes
    every code at once, the first time a kit needs one; each code is tried on every kit that needs one, and only a kit
    none of them opens is asked about again (ask_for). The codes live in this object for the run and nowhere else: they are
    never printed, logged or written, and install-plugin keeps nothing of them."""

    def __init__(self):
        self._codes: list[str] = []
        self._asked = False
        self.needed: str | None = None  # the plugin whose check was last given these codes

    def records_for(self, plugin_name) -> list[tuple[str, str]]:
        """The (code, product slug) records for ``plugin_name``'s check, asking for the codes the first time any kit needs
        them."""
        from coreforged_mcp import cfmcp_product_install as products

        self.needed = str(plugin_name).casefold()
        if not self._asked:
            self._asked = True
            self._codes = _codes_typed_here(INSTALL_BUNDLE_CODES_PROMPT_DRAFT)
        return [(code, slug) for code in self._codes for slug in products.slugs_for(self.needed)]

    def ask_for(self, plugin_name) -> bool:
        """Ask once for the code of one kit that none of the pasted codes opened, and keep what is typed for the rest of
        this run. True when something was typed."""
        from coreforged_mcp import cfmcp_kit_signature as kit_signature

        typed = _codes_typed_here(INSTALL_BUNDLE_ONE_KIT_PROMPT_DRAFT.format(product=kit_signature.shown(plugin_name)))
        self._codes += [code for code in typed if code not in self._codes]
        return bool(typed)


def _install_the_keyring_kit(zf, names, args, zip_shown) -> None:
    """install-bundle's way of installing the KeyRing's kit, which is signed but holds no plugin, because the KeyRing comes
    with the gateway. The kit is checked as install-plugin checks a kit (cfmcp_kit_signature.check_archive, with the
    bundle's codes for a sealed guide) and refused when it fails, before anything is written. Then its skills are installed
    as install-plugin installs a kit's, and nothing else is: its guide stays in the folder the buyer unzipped, and its wheel
    is the gateway that is already running."""
    from coreforged_mcp import cfmcp_kit_signature as kit_signature
    from coreforged_mcp import cfmcp_product_install as package

    skills_dir = os.path.join(os.path.expanduser("~"), ".claude", "skills")
    try:
        kit_signature.check_archive(
            zf, package.KEYRING_KIT, claimed=lambda: _sealed_guide_records("keyring", getattr(args, "bundle_codes", None)))
    except kit_signature.KitRefused as refused:
        print(kit_signature.install_refusal(zip_shown, package.KEYRING_KIT, refused.code), file=sys.stderr)
        sys.exit(1)
    skills_installed, skills_not_installed, skills_why, replaced = _land_skills(
        _plan_skills(zf, names, args, skills_dir, package.KEYRING_KIT))
    print(INSTALL_BUNDLE_KEYRING_DRAFT)
    if skills_installed or skills_not_installed:
        print(_skills_line(skills_installed, skills_not_installed))
    for line in _replaced_lines(replaced):  # each of the kit's own skills it replaced without asking, and the record
        print(line)
    for line in skills_why:  # each skill that wasn't installed, and why
        print(line, file=sys.stderr)
    args.keyring_kit = True


def _install_one_of_a_bundle(kit, args, codes):
    """Install one kit zip of a bundle through install-plugin itself, so it gets exactly install-plugin's checks: the
    kit signature, and the folder the buyer unzipped it into, remembered for its guides. None when it installed, a
    sentinel (_OK_KEYRING) or ("shadow", plugin) when it installed with a note for its line, else the text that says why
    it didn't.
    What a kit does can't stop the next one: its exit, and an error of its own, end only that kit. A person's Ctrl+C
    still ends the run. ``codes`` (_BundleCodes) holds the codes for sealed guides."""
    import argparse
    import contextlib

    from coreforged_mcp import cfmcp_kit_signature as kit_signature
    from coreforged_mcp import cfmcp_product_install as package

    if kit.path is None:  # the release zip couldn't give it up, or another zip in the bundle is for the same plugin
        why = INSTALL_BUNDLE_PROBLEM_DRAFT.get(kit.problem, INSTALL_BUNDLE_PROBLEM_DRAFT["unreadable"]).format(
            mb=package.MAX_PACKAGE_BYTES // 2**20, others=", ".join(_quoted(name) for name in kit.clash))
        print(why, file=sys.stderr)
        return why
    for attempt in (1, 2):
        one = argparse.Namespace(path=kit.path, key=None, show=None, in_bundle=True, guides_near=kit.near,
                                 bundle_codes=codes, no_skills=bool(getattr(args, "no_skills", False)),
                                 replace_skills=bool(getattr(args, "replace_skills", False)))
        codes.needed = None
        copy = _StderrCopy(sys.stderr)
        try:
            with contextlib.redirect_stderr(copy):
                cmd_install_plugin(one)
        except SystemExit as stopped:
            if stopped.code in (None, 0):
                return None
            # The codes were tried on this kit and none opened its guides: ask for its own, once, and try it again.
            if (attempt == 1 and codes.needed and kit_signature.REASONS["altered"] in "".join(copy.seen)
                    and codes.ask_for(codes.needed)):
                continue
            return _first_line(copy.seen) or INSTALL_BUNDLE_NO_REASON_DRAFT
        except Exception as error:  # a kit that breaks install-plugin costs only itself
            why = INSTALL_BUNDLE_BROKE_DRAFT.format(kind=type(error).__name__)
            print(why, file=sys.stderr)
            return why
        shadowed = getattr(one, "shadows", None)  # the plugin whose copy goes in place of the gateway's own
        return _OK_KEYRING if getattr(one, "keyring_kit", False) else ("shadow", shadowed) if shadowed else None
    return None  # not reached: the second attempt always returns


def _bundle_closing(results: list, from_release: bool = False) -> None:
    """The lines install-bundle ends with: each zip's result, how many kits were installed, and, when any were, the one
    next step. It exits 1 when any kit wasn't installed, so a script can tell."""
    total = len(results)
    failed = [(name, why) for name, why in results if isinstance(why, str)]
    installed = total - len(failed)
    kits = "kit" if total == 1 else "kits"
    print()
    for name, why in results:
        if isinstance(why, str):
            print(INSTALL_BUNDLE_FAILED_DRAFT.format(zip=_quoted(name), why=why))
        elif why is _OK_KEYRING:
            print(INSTALL_BUNDLE_OK_KEYRING_DRAFT.format(zip=_quoted(name)))
        elif isinstance(why, tuple):  # ("shadow", plugin): used in place of the gateway's own copy
            print(INSTALL_BUNDLE_OK_SHADOW_DRAFT.format(zip=_quoted(name), plugin=why[1]))
        else:
            print(INSTALL_BUNDLE_OK_DRAFT.format(zip=_quoted(name)))
    if not installed:
        print(INSTALL_BUNDLE_NONE_DRAFT)
    elif failed:
        print(INSTALL_BUNDLE_SOME_DRAFT.format(ok=installed, total=total, kits=kits))
    else:
        print(INSTALL_BUNDLE_ALL_DRAFT.format(total=total, kits=kits))
    if failed:
        print(INSTALL_BUNDLE_AGAIN_RELEASE_DRAFT if from_release else INSTALL_BUNDLE_AGAIN_DRAFT)
    if installed:
        print(INSTALL_BUNDLE_NEXT_DRAFT)
    if failed:
        sys.exit(1)


def cmd_install_bundle(args):
    """Install every kit in a release zip or a folder of kit zips, one after another. Each goes through install-plugin
    itself (cmd_install_plugin), so it gets the checks install-plugin makes: the kit signature, and the folder the buyer
    unzipped it into remembered for its guides. A kit that fails stops nothing else, and the closing lines name each
    kit's result and give the one next step. It restarts nothing: the buyer claims every kit in one visit to the menu and
    restarts once. A release zip's kits are unpacked into a scratch folder that is removed at the end. Two zips for
    one plugin are both held back, and neither is installed. The KeyRing's kit holds no plugin, because the KeyRing
    comes with the gateway: it is recognised by its verified signed manifest, and only its skills are added. When a
    kit's guides are sealed for the buyer and no claim
    is saved here, a person at the terminal is asked once for every code (_BundleCodes), and asked again only for a
    kit none of them opens."""
    import shutil
    import tempfile

    from coreforged_mcp import cfmcp_product_install as package

    shown = _quoted(os.path.basename(os.path.normpath(args.path)) or "the path you gave")
    scratch = tempfile.mkdtemp(prefix="coreforged-bundle-")
    try:
        try:
            kits = package.bundle_kits(args.path, scratch)
        except package.BundleRefused as refused:
            _install_refused(INSTALL_BUNDLE_REFUSED_DRAFT[refused.code].format(
                name=shown, most=package.MAX_BUNDLE_KITS, mb=package.MAX_UNPACKED_BYTES // 2**20,
                entries=package.MAX_ENTRIES))
        kits = package.mark_duplicates(kits)
        codes = _BundleCodes()
        results = []
        for number, kit in enumerate(kits, 1):
            label = package.bundle_label(kit, kits)  # the file name, and its folder when two zips share the name
            print(INSTALL_BUNDLE_KIT_DRAFT.format(number=number, total=len(kits), zip=_quoted(label)))
            results.append((label, _install_one_of_a_bundle(kit, args, codes)))
        _bundle_closing(results, from_release=any(kit.near for kit in kits))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


try:
    from lzma import LZMAError as _LZMA_ERROR  # what a damaged LZMA skill entry raises
except ImportError:  # a Python without lzma can't read an LZMA entry at all, and zipfile says so with a RuntimeError
    _LZMA_ERROR = RuntimeError

_SKILLS_INSTALLED = "Installed {count} skill(s) to ~/.claude/skills/{listed}."  # install-plugin's skills line


_SKILLS_NAMED_AT_MOST = 3  # the skills line quotes at most this many names, so several can't spell a sentence
# What install-plugin says of each skill it replaced without asking, because the kit shipped that text: its name and the
# signed record that says so (cfmcp_kit_guides.SkillRecord), by where it was found and the first characters of its fingerprint.
_SKILL_REPLACED = "Replaced the skill '{name}' with the kit's new copy. It was the kit's own: its text is in {record}."
_SKILLS_REPLACED_UNNAMED = "Replaced {count} more of the kit's own skills, whose names aren't shown here."
_RECORD_WORDS = {  # keyed by cfmcp_kit_guides.RECORD_INSTALLED and RECORD_FOLDER
    "installed": "the signed record of the kit installed here (record {fingerprint})",
    "folder": "the signed record in a kit folder you unzipped before (record {fingerprint})",
}


_RECORD_PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,39}")  # a kit's name and version show only as plain words


def _record_named(record) -> str:
    """For a reply that replaced a skill on a signed record's word: the sentence that names that record by its kit, its version and its fingerprint, each as the record
    gives it (cfmcp_kit_guides.SkillRecord), or "" for a record that names no kit. A name or version shows only as plain words."""
    kit, version = getattr(record, "kit", ""), getattr(record, "version", "")
    if not (isinstance(kit, str) and _RECORD_PLAIN.fullmatch(kit)):
        return ""
    shown = f"version {version}" if isinstance(version, str) and _RECORD_PLAIN.fullmatch(version) else "version not shown in the record"
    return f" That record is the kit '{kit}', {shown}, fingerprint {record.fingerprint[:12]}."


def _replaced_lines(replaced: list) -> list[str]:
    """The lines for the kit's own skills a run replaced without asking, as (name, record): each skill's name in quotes
    with the record that made it the kit's own. Only a plain name shows, by the rule the skills line follows
    (_skills_line), and the rest are counted, so no skill file can word a line."""
    from coreforged_mcp.cfmcp_licensing import _UNNAMED_PRODUCT, _shown_name
    lines, unnamed = [], 0
    for name, record in replaced:
        if _shown_name(name) != name or name == _UNNAMED_PRODUCT:
            unnamed += 1
            continue
        where = _RECORD_WORDS[record.where].format(fingerprint=record.fingerprint[:12])
        lines.append(_SKILL_REPLACED.format(name=name, record=where) + _record_named(record))
    if unnamed:
        lines.append(_SKILLS_REPLACED_UNNAMED.format(count=unnamed))
    return lines


def _install_skill(skill_name: str, skill_text: str, not_installed: list | None = None):
    """Write one skill's SKILL.md to its own folder under ~/.claude/skills, and give that folder's name as it lands on
    disk: Windows drops a trailing dot and keeps an existing folder's case. Every name here has already passed the name
    rule (_not_one_folder), a single plain space included. A skill named as the word the lines give a name they don't
    show (cfmcp_licensing._UNNAMED_PRODUCT) gets None with nothing written, and so does a skill the disk refuses; for
    each, the line saying which skill wasn't installed and why (_skill_not_installed) is added to ``not_installed``.
    Neither raises, and neither prints. The SKILL.md is written to a new file beside it and moved into place, so a write
    that fails partway leaves the old one whole. A folder it made for a skill whose first write fails is removed again;
    one already there stays."""
    import secrets
    from coreforged_mcp.cfmcp_licensing import _UNNAMED_PRODUCT
    if skill_name == _UNNAMED_PRODUCT:
        if not_installed is not None:
            not_installed.append(_skill_not_installed(skill_name, _SKILL_NAME_KEPT))
        return None
    skill_dir = os.path.join(os.path.expanduser("~"), ".claude", "skills", skill_name)
    target = os.path.join(skill_dir, "SKILL.md")
    temporary = f"{target}.{secrets.token_hex(4)}.tmp"
    made = not os.path.isdir(skill_dir)  # a folder this install makes for this skill goes again if nothing lands in it
    try:
        os.makedirs(skill_dir, exist_ok=True)
        with open(temporary, "x", encoding="utf-8") as out:
            out.write(skill_text)
        os.replace(temporary, target)
    except OSError as e:
        with contextlib.suppress(OSError):
            os.remove(temporary)
        if made:
            with contextlib.suppress(OSError):  # an empty folder only: anything in it keeps it
                os.rmdir(skill_dir)
        if not_installed is not None:
            not_installed.append(_skill_not_installed(skill_name, _skill_refused_why(e)))
        return None
    finally:
        with contextlib.suppress(OSError):  # there only if the move didn't happen
            os.remove(temporary)
    return os.path.basename(os.path.realpath(skill_dir))


# The line for each skill that wasn't installed, and why, in plain words
_SKILL_NOT_INSTALLED = "Skill '{name}' wasn't installed: {why}."
_SKILL_NOT_INSTALLED_UNNAMED = "A skill without a clear name or missing a name wasn't installed: {why}."
_SKILL_REFUSED = "the disk refused it"
_SKILL_REFUSED_PERMISSION = "the disk refused it (permission denied)"
_SKILL_REFUSED_FULL = "the disk refused it (the disk is full)"
_SKILL_NAME_KEPT = "its name is the installer's own word for a name it doesn't show"
_SKILL_CHANGED = ("it changed after CoreForged checked it, so it was left as it is. To replace it, run the install again "
                  "with --replace-skills")


def _skill_refused_why(e: OSError) -> str:
    """Why the disk refused a skill's file, in plain words, with no traceback, no path and no error code."""
    import errno
    if isinstance(e, PermissionError) or e.errno in (errno.EACCES, errno.EPERM):
        return _SKILL_REFUSED_PERMISSION
    if e.errno == errno.ENOSPC:
        return _SKILL_REFUSED_FULL
    return _SKILL_REFUSED


def _skill_not_installed(skill_name: str, why: str) -> str:
    """The line for one skill that wasn't installed, and why: its name in quotes when it's a plain name, by the rule
    the skills line follows (_skills_line), and otherwise no name at all, so no skill file can word the line."""
    from coreforged_mcp.cfmcp_licensing import _UNNAMED_PRODUCT, _shown_name
    if _shown_name(skill_name) == skill_name != _UNNAMED_PRODUCT:
        return _SKILL_NOT_INSTALLED.format(name=skill_name, why=why)
    return _SKILL_NOT_INSTALLED_UNNAMED.format(why=why)


def _skills_line(skills: list, not_installed: int = 0) -> str:
    """install-plugin's skills line: how many skill folders landed, at most three of their names, quoted, and how many
    skills weren't installed. Only a plain name shows, by the rule the plugin's own name follows
    (cfmcp_licensing._shown_name), and the rest are counted, so no skill file, nor several together, can word it."""
    from coreforged_mcp.cfmcp_licensing import _UNNAMED_PRODUCT, _shown_name
    named = [skill for skill in skills if _shown_name(skill) == skill != _UNNAMED_PRODUCT]
    listed = ": " + ", ".join(f"'{skill}'" for skill in named[:_SKILLS_NAMED_AT_MOST]) if named else ""
    if len(named) > _SKILLS_NAMED_AT_MOST:
        listed += f" and {len(named) - _SKILLS_NAMED_AT_MOST} more"
    counts = [f"{len(skills) - len(named)} not named here"] if len(named) < len(skills) else []
    if not_installed:
        counts.append(f"{not_installed} not installed")
    if counts:  # both counts join in one bracket
        listed += f" ({', '.join(counts)})"
    return _SKILLS_INSTALLED.format(count=len(skills), listed=listed)


def _skill_name_from_frontmatter(text: str) -> str | None:
    """Pull the `name:` field out of a skill file's YAML frontmatter.

    Minimal on purpose -- these are hand-authored, single-line frontmatter
    fields (see plugins/digital-analytics/skills/*.md), not general YAML.
    Returns None if there's no frontmatter block or no `name:` line, so the
    caller can fall back to the filename.
    """
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None
    block = text[3:end]
    for line in block.splitlines():
        m = re.match(r"^\s*name:\s*(.+?)\s*$", line)
        if m:
            return m.group(1).strip("\"'")
    return None


def cmd_claim(args):
    """Claim an identity shard from the activation page. With no shard, open the welcome page, where it is pasted."""
    if args.shard is None:
        return _run_welcome_page()
    from coreforged_mcp.cfmcp_identity import claim, load_all_identities, _friendly_product

    try:
        identity = claim(args.shard)
    except ValueError as e:
        print(f"Claim failed: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"Claimed! Registered to: {identity['email_masked']} — {_friendly_product(identity['product'])}")

    all_products = load_all_identities()
    if len(all_products) > 1:
        print(f"\nRegistered products: {len(all_products)}")
        for slug in all_products:
            print(f"  {_friendly_product(slug)}")
    if identity.get("capabilities"):
        print(f"Capabilities: {', '.join(identity['capabilities'])}")

    # S-35: the claim at the command line takes the guide step the menu's claim takes: the guide in the folder the buyer
    # unzipped the kit into opens with this claim, and a guide that stays sealed is said so.
    from coreforged_mcp import cfmcp_kit_guides
    in_the_kit_folder = cfmcp_kit_guides.open_after_claim(identity["product"])
    for line in cfmcp_kit_guides.lines_for(in_the_kit_folder):
        print(line)
    # Where this kit's own guide is open in that folder, claim says so, by its name and with no path.
    if in_the_kit_folder.get("opened"):
        opened = cfmcp_kit_guides.opened_message(identity["product"])
        if opened:
            print(opened)

    from coreforged_mcp.cfmcp_guidebook_decode import (
        GUIDES_DIR, deploy_guides, auto_decode_guides, decode_path, no_guidebooks_message, records_of, ScanRefused)
    # Both scans below decode each guide they find with the claimed record whose key opens it: the product just
    # claimed, read after claim() so it is there, and every product claimed before, so a guide of theirs still locked
    # unlocks too. A guide no record opens is skipped with no attempt to decrypt it.
    records = [(args.shard, identity["product"])] + [
        record for record in records_of(all_products) if record[1] != identity["product"]]
    deployed = deploy_guides(args.shard, identity["product"], force=args.force)
    decoded = auto_decode_guides(args.shard, identity["product"], choices=records)
    # deploy_guides counts the guidebook files in the folder, and one that no claimed product opens is among them. "Ready
    # for decoding" counts the ones that open, which are the ones listed under "Decoded" below, so it is never followed
    # by a "Skipped" line for the same file.
    ready = sum(1 for r in decoded if r["status"] == "decoded")
    if ready:
        print(f"\nFound {ready} guidebook(s) ready for decoding.")
    # Both decode_path() below and auto_decode_guides() here are SCANS -- they
    # walk a directory looking for anything that matches, rather than
    # targeting one file the buyer named. A scan routinely turns up old,
    # unrelated guidebooks (a prior download still in the guides folder, a
    # stray file from another product) that fail to decrypt for the most
    # ordinary reason: they were never meant for this shard. Printing that as
    # a loud per-file error block between "Claimed!" and "Decrypted N
    # file(s)" reads as this claim going wrong, when it didn't. Collect skips
    # from both scans into one quiet summary line at the end instead. `coreforged-mcp decode <path>` -- an explicit target the
    # buyer pointed at on purpose -- keeps its loud per-file error in
    # cmd_decode(); only the implicit scans here go quiet.
    skipped_files = []
    damaged_files = []
    if decoded:
        ok = [r for r in decoded if r["status"] == "decoded"]
        skip = [r for r in decoded if r["status"] not in ("decoded", "not_encrypted", "damaged")]
        damaged_files.extend(r["file"] for r in decoded if r["status"] == "damaged")
        if ok:
            print(f"\nDecoded {len(ok)} guide(s):")
            for r in ok:
                print(f"  {r['file']} -> {r['output']}")
                if r.get("backup"):
                    print(f"    (the {r['output']} already there differed; it is kept as {r['backup']})")
        skipped_files.extend(r["file"] for r in skip)

    # Some products (e.g. Digital Analytics Manager) ship DAM_RefinedWisdom1.md/journey/*.md
    # whole-file-encrypted directly in the product zip, not as ~/.coreforged/guides/*.gbk
    # files. --path points at that unzipped folder (or the zip itself) explicitly; with
    # no --path, scan the current directory too — the common case of "cd into the
    # unzipped product folder, then run claim" then just works with zero extra flags.
    # Safe to always run: decode_path() returns nothing when there's nothing encrypted.
    tree_path = args.path or os.getcwd()
    refused = None
    try:
        tree_results = decode_path(tree_path, args.shard, identity["product"], choices=records)
    except ScanRefused as e:
        refused, tree_results = e, None
    # The advice to download a .gbk waits for the folder scan: a buyer whose guide was just decrypted in place doesn't
    # need it, and neither does one whose guide a scan skipped for not matching this shard or product, who has the
    # file and needs the shard that came with it. The advice comes before the refusal, as it did when deploy_guides
    # printed it.
    tree_skipped = [r for r in tree_results or () if r["status"] not in ("decoded", "not_encrypted", "damaged")]
    if not deployed and not skipped_files and not tree_skipped and not any(
            r["status"] == "decoded" for r in tree_results or ()) and not in_the_kit_folder.get("opened"):
        # A kit's guide comes inside its zip, so its buyer has no .gbk to download (cfmcp_kit_guides.KIT_GUIDES): claim says
        # where the guide is and how to open it, and gives the advice below only for a product with no guide in a zip.
        in_the_zip = cfmcp_kit_guides.in_the_zip_message(identity["product"])
        if in_the_zip:
            print(in_the_zip)
        else:
            print(no_guidebooks_message())
            # A product that downloads as a .zip has no .gbk to place: these two lines name the route that decrypts it,
            # claim run from the unzipped folder with nothing after it (which opens the menu's claim page).
            print("  Downloaded a .zip instead? Run claim from the folder you unzipped it into, with nothing after it:\n"
                  "    coreforged-mcp claim")
    if refused is not None:
        print(f"\n{refused}")
    if tree_results:
        ok = [r for r in tree_results if r["status"] == "decoded"]
        skip = [r for r in tree_results if r["status"] not in ("decoded", "not_encrypted", "damaged")]
        damaged_files.extend(r["file"] for r in tree_results if r["status"] == "damaged")
        if ok:
            print(f"\nDecrypted {len(ok)} file(s) in {tree_path}:")
            for r in ok:
                print(f"  {r['file']}")
        skipped_files.extend(r["file"] for r in skip)

    # A guidebook in the guides folder that no claimed product opens usually sits outside the folder the buyer is in, so
    # the summary below can't say where it is. It gets a line of its own with its path, the reason and what to do next:
    # claim its product if it is for one not claimed yet, or delete it. Nothing is deleted here.
    leftovers = [r["file"] for r in decoded if r.get("no_claimed_record")]
    if leftovers:
        print()
        for name in leftovers:
            print(f"{os.path.join(GUIDES_DIR, name)} doesn't open for any product you have claimed, "
                  "so claim left it alone. If it's for a product you haven't claimed yet, claim that one too; "
                  "if not, you can delete it.")
    if skipped_files:
        print(
            f"\nSkipped {len(skipped_files)} file(s) that didn't match this "
            f"Activation code/product: {', '.join(skipped_files)}"
        )
    if damaged_files:
        print(
            f"\n{len(damaged_files)} file(s) look cut off or damaged and were left exactly "
            f"as they are: {', '.join(damaged_files)}. If they came in a kit you unzipped, unzip the kit again into the "
            f"same folder and replace the files when asked. If one came as a single file you downloaded, download it "
            f"again from coreforged.com/download. If it happens again, write to corporate@coreforged.com."
        )


def cmd_unclaim(args):
    """Remove identity. With --product, removes only that product."""
    from coreforged_mcp.cfmcp_identity import unclaim, _friendly_product
    product = getattr(args, "product", None)
    try:
        removed = unclaim(product)
    except ValueError as e:
        print(f"Unclaim failed: {e}", file=sys.stderr)
        sys.exit(1)
    if removed:
        if product:
            print(f"Removed {_friendly_product(product)}. Other registered products are unchanged.")
        else:
            print("All identities removed. You can re-claim anytime with 'coreforged-mcp claim'.")
    else:
        print("No identity to remove.")


# --- welcome, email, and claim with no shard: the CoreForged welcome page, opened from this command -----------------
# The page is a small site on this computer (cfmcp_welcome_page.py) where the buyer pastes the shard from their email
# and sees the email on file. It runs in threads of the process that opens it, so the command waits until it closes.
# Neither a shard nor an email reaches this file: the browser posts them to the page, and the command prints only the
# page's address and the email on file in its masked form. The gateway is not imported (that docks every plugin), so
# the products the page lists are read from the plugin folders.
# A second name for `welcome`, such as `menu`, is a name added to its tuple, as ("welcome", "menu"): it is added to
# the parser and to the command table in main().
_WELCOME_NAMES = ("welcome", "menu")
_EMAIL_NAMES = ("email",)
_PAGE_POLL_S = 0.25  # how often the command asks whether the page is still up
PAGE_OPENED = ("Your CoreForged menu is open in your browser. If you don't see it, open the address above. "
               "This command waits until the menu closes; press Ctrl+C to close it now.")
PAGE_READY = ("Your CoreForged menu is ready. Open the address above in your browser. This command waits until "
              "the menu closes; press Ctrl+C to close it now.")
PAGE_REFRESHED = ("Your CoreForged menu was already open in your browser, so CoreForged refreshed it there "
                  "instead of opening another window. If you don't see it, open the address above. This command waits "
                  "until the menu closes; press Ctrl+C to close it now.")
PAGE_NOT_STARTED = "Your CoreForged menu couldn't start on this computer."
WELCOME_HELP = "Open your CoreForged menu in your browser, where you add a product with the Activation code from your email"
EMAIL_HELP = ("Show the email CoreForged has on file (part of it hidden), and open your CoreForged menu "
              "at its email form to replace it")
NO_BROWSER_HELP = "don't open a browser; open the address this command prints yourself"
# How the page's last state reads once it has closed; a state not named here reads PAGE_CLOSED_OTHER.
PAGE_CLOSED = {"done": "Your CoreForged menu has closed. You're all set.",
               "too_many_tries": "Your CoreForged menu has closed after too many tries.",
               "expired": "Your CoreForged menu has closed because its time was up."}
PAGE_CLOSED_OTHER = "Your CoreForged menu has closed. Its last state was: {state}."
# The names the page gives the products the gateway knows (cfmcp_gateway._DISPLAY_NAMES); any other plugin goes by its
# plugin.json description, and then by its name.
# debt: the gateway holds this table too, and a test keeps the two equal | revisit: when a module both can import holds the products' names
_PRODUCT_NAMES = {"keyring": "KeyRing", "digital-analytics": "Digital Analytics Manager",
                  "paid-media": "Paid Media Manager", "eom": "Engine Optimization Manager"}
_KEYRING_PLUGIN = "keyring"


def _welcome_hooks_for_cli() -> dict:
    """What the page runs for a claim and for the email on file, by open_page's names: pipeline, email_status and
    update_email (cfmcp_product_pipeline). The pipeline gets no dock, since nothing docks in this process: a product it
    installs docks when the gateway next starts. claimed_products and add_key are the gateway's: what is claimed, and the
    KeyRing's add for the Add a key form."""
    from coreforged_mcp import cfmcp_product_pipeline as pipeline
    from coreforged_mcp import cfmcp_welcome_page as welcome_page
    from coreforged_mcp.cfmcp_identity import claimed_plugins
    return {"pipeline": pipeline.run_claim, "email_status": pipeline.email_status,
            "update_email": pipeline.update_email, "claimed_products": claimed_plugins,
            "add_key": welcome_page.keyring_add_key}


def _plugin_manifests(search_dir: str) -> dict[str, dict]:
    """The plugin.json of each plugin in one folder, by the plugin's name, found as the gateway's scan finds them: every
    folder that doesn't start with '_' and holds a plugin.json, known by the name the manifest gives or else the
    folder's. A manifest that can't be read, or isn't a JSON object, is left out."""
    found = {}
    try:
        entries = sorted(os.listdir(search_dir))
    except OSError:
        return found
    for entry in entries:
        manifest_path = os.path.join(search_dir, entry, "plugin.json")
        if entry.startswith("_") or not os.path.isfile(manifest_path):
            continue
        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(manifest, dict):
            name = manifest.get("name")
            found[name if isinstance(name, str) and name else entry] = manifest
    return found


def _product_row(name: str, manifest: dict, source: str) -> dict:
    """One product as the page lists it: the five fields of cfmcp_gateway.menu_products, and no path. Nothing is docked
    in this process, so each product is installed."""
    description, version = manifest.get("description"), manifest.get("version")
    shown = description.strip() if isinstance(description, str) and description.strip() else name
    return {"name": name, "display_name": _PRODUCT_NAMES.get(name, shown),
            "version": version if isinstance(version, str) else None, "status": "installed", "source": source}


def _installed_products() -> list[dict]:
    """The products the page lists when this command opens it: the KeyRing that ships with the gateway, then each plugin
    in ~/.coreforged/plugins. The KeyRing is always the bundled one, as it is at docking."""
    products = []
    bundled = _plugin_manifests(_BUNDLED_PLUGINS)
    if _KEYRING_PLUGIN in bundled:
        products.append(_product_row(_KEYRING_PLUGIN, bundled[_KEYRING_PLUGIN], "bundled"))
    installed = _plugin_manifests(os.path.join(os.path.expanduser("~"), ".coreforged", "plugins"))
    products += [_product_row(name, manifest, "user") for name, manifest in installed.items()
                 if name != _KEYRING_PLUGIN]
    return products


def _catalog_products() -> list[dict]:
    """The product table's catalog (cfmcp_product_install.catalog) as the page lists it, whether or not a copy is
    installed: the row _installed_products gives where there is a copy, else one with no version, the source none and
    the status not_installed. A plugin the table doesn't name is not a product, so it isn't listed, installed or not."""
    from coreforged_mcp.cfmcp_product_install import catalog
    installed = {row["name"]: row for row in _installed_products()}
    return [installed.get(product.plugin) or {
        "name": product.plugin, "display_name": _PRODUCT_NAMES.get(product.plugin, product.name), "version": "",
        "status": "not_installed", "source": "none"} for product in catalog()]


def _installed_products_for_page() -> list[dict]:
    """What the page lists: every product in the catalog (_catalog_products), each marked as the buyer's or not
    (cfmcp_product_pipeline.mark_owned)."""
    from coreforged_mcp.cfmcp_product_pipeline import mark_owned
    return mark_owned(_catalog_products())


# debt: cfmcp_gateway has the same reader, and a test keeps the two equal | revisit: with _PRODUCT_NAMES' debt
def _standing_yes_for_page() -> dict:
    """What the page shows of the user's standing yes, read-only, each time it lists its products: for each product in
    the catalog but the KeyRing that a licence claimed here is for, {"on", "since", "by"}, read afresh. This page has
    no switch: no KeyRing is docked in this process to write a ledger line for a change, and a standing yes with no
    line behind it is a yes written past the gateway, so the page says the switch is on the menu Claude opens
    (cfmcp_gateway._switch_from_the_menu). Claims that can't be read show none."""
    from coreforged_mcp.cfmcp_docked import read_off, read_off_kinds, read_standing_records
    from coreforged_mcp.cfmcp_identity import claimed_plugins
    from coreforged_mcp.cfmcp_product_install import catalog
    claimed = claimed_plugins() or set()
    records, problem = read_standing_records()
    turned_off, trouble = read_off()
    kinds = read_off_kinds()[0]
    off = {"on": False, "since": None, "by": None}
    counted = {"on": True, "since": None, "by": "claim"}  # every claim counts (S-34)
    def state(plugin):
        if plugin in records:
            return {"on": True, **records[plugin]}
        if plugin in turned_off or problem or trouble:  # why it is off, as the gateway's page says it (S-34)
            return {**off, "why": "unchecked" if (problem or trouble or kinds.get(plugin) == "unchecked") else "switch"}
        return dict(counted)

    return {product.plugin: state(product.plugin)
            for product in catalog() if not product.bundled and product.plugin in claimed}


def _past(expires_at) -> bool:
    """True when the time the page said it would close, as current_page gives it (ISO, UTC, to the second), has come
    or is less than a second away."""
    from datetime import datetime, timedelta, timezone
    try:
        closes = datetime.strptime(expires_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return False
    return datetime.now(timezone.utc) + timedelta(seconds=1) >= closes


def _run_welcome_page(open_browser: bool = True, fragment: str | None = None) -> int:
    """Open the welcome page, print its address, and wait until it closes: when its time is up, when the tries have run
    out or a claim has finished (the page stays up a short while after either, to show the outcome), or at Ctrl+C, which
    closes it now. Then print the page's last state in one line. Returns 0 when that state is done, else 1."""
    from coreforged_mcp import cfmcp_welcome_page as welcome_page
    last, expires_at, interrupted = "ready", None, False
    try:
        try:
            opened = welcome_page.open_page(**_welcome_hooks_for_cli(), list_products=_installed_products_for_page,
                                            standing_yes=_standing_yes_for_page, fragment=fragment,
                                            open_browser=open_browser)
        except OSError:
            print(PAGE_NOT_STARTED, file=sys.stderr)
            return 1
        last, expires_at, said = opened["state"], opened["expires_at"], opened["browser_opened"]
        print(opened["url"], flush=True)
        # REFRESHED and OPENING come only from a page this process had open already, whose tab was refreshed or opens.
        print(PAGE_REFRESHED if said == welcome_page.REFRESHED else
              PAGE_OPENED if said is True or said == welcome_page.OPENING else PAGE_READY, flush=True)
        while True:
            current = welcome_page.current_page()
            if current is None:
                break
            last, expires_at = current["state"], current["expires_at"]
            time.sleep(_PAGE_POLL_S)
    except KeyboardInterrupt:
        interrupted = True
        print()  # the ^C leaves the cursor in the middle of a line
    finally:
        welcome_page.stop_page("the command ended")
    # A page whose time runs out goes from ready to stopped between two of our looks, so it is told by the clock.
    if last not in PAGE_CLOSED and not interrupted and _past(expires_at):
        last = "expired"
    print(PAGE_CLOSED.get(last) or PAGE_CLOSED_OTHER.format(state=last))
    return 0 if last == "done" else 1


def cmd_welcome(args):
    """Open the welcome page, where the buyer adds a product with the shard from their email, and wait for it."""
    return _run_welcome_page(open_browser=not getattr(args, "no_browser", False))


def cmd_email(args):
    """Say what email is on file, in its masked form only, and open the welcome page at its email form, where the buyer
    replaces it. The command takes no email and prints none: the buyer types it into the page."""
    from coreforged_mcp import cfmcp_email_on_file as email_on_file
    from coreforged_mcp.cfmcp_welcome_page import WORDS
    status = email_on_file.status()
    masked = status.get("masked")
    with _replace_unencodable_output():  # the masked form starts with the email's own first character
        if status.get("present") is True and isinstance(masked, str) and masked:
            print(WORDS["email_on_file"].replace("{masked}", masked), flush=True)
        else:
            print(WORDS["no_email_on_file"], flush=True)
    return _run_welcome_page(open_browser=not getattr(args, "no_browser", False), fragment="email")


def cmd_allow_domain(args):
    """Add a domain to the KeyRing allowlist."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "plugins", "keyring"))
    from cfkr_allowlist import add_domain
    print(add_domain(args.domain))


def cmd_remove_domain(args):
    """Remove a domain from the KeyRing allowlist."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "plugins", "keyring"))
    from cfkr_allowlist import remove_domain
    print(remove_domain(args.domain))


def cmd_list_domains(args):
    """List all allowed domains for KeyRing requests."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "plugins", "keyring"))
    from cfkr_allowlist import list_domains
    domains = list_domains()
    print("Known service domains:")
    for svc, domain in sorted(domains["known_services"].items()):
        print(f"  {svc}: {domain}")
    user = domains["user_added"]
    if user:
        print(f"\nUser-added domains ({len(user)}):")
        for d in user:
            print(f"  {d}")
    else:
        print("\nNo user-added domains.")


# What `keyring bind` does: the words of its README row, backticks dropped, which --help reuses. They are fixed buyer
# text, so a change is a product decision; tests/test_up265_keyring_bind.py holds the words exactly.
KEYRING_BIND_HELP = "Bind a secret to the hosts you name; add --custom for a service KeyRing does not know"

# What `keyring unbind` does, in fixed buyer words, which --help shows. A change is a product decision;
# tests/test_up265_keyring_bind.py holds the words exactly.
KEYRING_UNBIND_HELP = "Remove the hosts you name from a secret's binding; name none to clear it"


def cmd_keyring(args):
    """Dispatch `coreforged-mcp keyring <command>`: `add`, `list`, `oauth`, `remove`, `revoke-grant`, `bind`, `unbind` and `proxy`."""
    if args.keyring_command == "add":
        _cmd_keyring_add(args)
    elif args.keyring_command == "oauth":
        _cmd_keyring_oauth(args)
    elif args.keyring_command == "remove":
        _cmd_keyring_remove(args)
    elif args.keyring_command == "revoke-grant":
        _cmd_keyring_revoke_grant(args)
    elif args.keyring_command == "bind":
        _cmd_keyring_bind(args)
    elif args.keyring_command == "unbind":
        _cmd_keyring_unbind(args)
    elif args.keyring_command == "sign-control":
        _cmd_keyring_sign_control(args)
    elif args.keyring_command in ("set-caller", "allow-caller", "revoke-caller"):
        _run_intake("run_" + args.keyring_command.replace("-", "_"),
                    argparse.Namespace(name=args.name, duration=getattr(args, "duration", None)))
    elif args.keyring_command == "proxy":
        _cmd_keyring_proxy(args)
    elif args.keyring_command == "list":
        _cmd_keyring_list(args)


def _run_intake(func_name: str, ns: argparse.Namespace):
    """Run one of cfkr_intake.py's commands and exit non-zero on its refusal."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "plugins", "keyring"))
    import cfkr_intake as intake

    try:
        rc = getattr(intake, func_name)(ns)
    except intake.IntakeError as e:
        print(f"error: {e}", file=sys.stderr)
        rc = 1
    if rc:
        sys.exit(rc)


def _cmd_keyring_oauth(args):
    """Run an OAuth consent in the browser and put the refresh token on the KeyRing.

    Delegates to plugins/keyring/cfkr_intake.py's cmd_oauth, as `keyring add` delegates to
    cmd_add, so `python -m coreforged_mcp.plugins.keyring.intake oauth` behaves the same.
    """
    _run_intake("cmd_oauth", argparse.Namespace(
        provider=args.provider,
        grant=args.grant,
        testing=args.testing,
        timeout=args.timeout,
        no_browser=args.no_browser,
        account=getattr(args, "account", None),
        paste=getattr(args, "paste", False),
        diagnosis=getattr(args, "diagnosis", None),
    ))


def _cmd_keyring_list(args):
    """List the keys on the KeyRing: names, who may use each and when each was added, never a value. Delegates to
    plugins/keyring/cfkr_intake.py's cmd_list, as `keyring add` delegates to cmd_add."""
    _run_intake("cmd_list", argparse.Namespace())


def _cmd_keyring_remove(args):
    """Remove one secret from the KeyRing, naming it exactly.

    Delegates to plugins/keyring/cfkr_intake.py's cmd_remove, as `keyring add` delegates to cmd_add.
    Its value, manifest entry and grants all go. It is the one way a key leaves the ring on
    purpose, and unlike adding one it is never refused for an out-of-date DAM.
    """
    _run_intake("cmd_remove", argparse.Namespace(name=args.name))


def _cmd_keyring_revoke_grant(args):
    """Take back one secret's grant from one caller, naming both exactly.

    Delegates to plugins/keyring/cfkr_intake.py's cmd_revoke_grant, as `keyring add` delegates to cmd_add. The secret, its
    manifest entry and every other grant stay as they were; like `remove` it lowers exposure, so it is never refused
    for an out-of-date DAM.
    """
    _run_intake("cmd_revoke_grant", argparse.Namespace(name=args.name, grant=args.grant))


def _cmd_keyring_sign_control(args):
    """Sign (or re-sign) the KeyRing's own control files, via cfkr_intake.py's cmd_sign_control.

    Delegates to plugins/keyring/cfkr_intake.py's cmd_sign_control, as `keyring add` delegates to
    cmd_add, so `python -m coreforged_mcp.plugins.keyring.intake sign-control` behaves the same, except that only
    this command names the gateway's own signed records (_keep_the_gateways_records), so only here does a re-sign keep
    their signatures while they still verify. The intake's own entry point drops them, which fails closed.
    """
    _keep_the_gateways_records()
    _run_intake("cmd_sign_control", argparse.Namespace())


def _keep_the_gateways_records() -> None:
    """Name the gateway's own signed records to the KeyRing's signing, the pass-through approvals and the standing
    yes, so a re-sign keeps each one's signature while the file's bytes still verify against it and never signs
    either as it stands (cfkr_control_signing.keep_on_resign)."""
    from coreforged_mcp import cfmcp_docked, cfmcp_passthrough
    cfmcp_passthrough.keep_on_resign()
    cfmcp_docked.keep_on_resign()
def _cmd_keyring_proxy(args):
    """Put the Anthropic API key on the KeyRing for the KeyRing's Anthropic proxy, from the .env file a lab keeps it in
    or a hidden prompt, and offer to take it out of the file.

    The intake is plugins/keyring/cfkr_anthropic_intake.py's, reached as _run_intake reaches cfkr_intake.py, and its
    refusals exit non-zero the same way. --setup-only stops after the intake. Serving isn't in this build yet, so
    without it the command exits 2 once the intake is done.
    """
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "plugins", "keyring"))
    import cfkr_anthropic_intake as anthropic_intake

    try:
        rc = anthropic_intake.cmd_intake(argparse.Namespace(
            env_file=args.env_file,
            env_var=args.env_var,
            prompt=args.prompt,
            remove_from_file=args.remove_from_file,
            replace=args.replace,
        ))
    except anthropic_intake.IntakeError as e:
        print(f"error: {e}", file=sys.stderr)
        rc = 1
    if rc:
        sys.exit(rc)
    if not args.setup_only:
        print("error: serving isn't in this build yet. The key is on the KeyRing; --setup-only ends the command "
              "there.", file=sys.stderr)
        sys.exit(2)


def _positive_int(text: str) -> int:
    """argparse's type for a whole number above zero."""
    try:
        number = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a whole number") from None
    if number < 1:
        raise argparse.ArgumentTypeError(f"{number} is not above zero")
    return number


def _run_hostbind(func_name: str, **fields):
    """Run one of plugins/keyring/cfkr_hostbind_cli.py's commands on the manifest the server reads, and exit
    non-zero on its refusal.

    The checks and the messages are the module's. The manifest is resolved here, when the command runs
    (cfkr_keyring_paths.resolve_path): the module's own default is resolved once, when it is first imported, and
    that can be under another HOME. A manifest that can't be read, isn't a JSON object or can't be written is
    refused in one line; the first two say what cfkr_intake.py says of its own files. The module writes a .tmp and
    replaces the manifest last, and removes the .tmp when the write fails, so a refused write changes nothing.
    """
    keyring_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins", "keyring")
    sys.path.insert(0, keyring_dir)
    import cfkr_hostbind_cli as hostbind
    from cfkr_keyring_paths import resolve_path

    manifest = resolve_path("secret_manifest.json", keyring_dir)
    try:
        doc = hostbind._load(manifest)
    except (OSError, ValueError) as e:
        print(f"error: '{manifest}' could not be read ({type(e).__name__}); nothing was written.", file=sys.stderr)
        sys.exit(1)
    if not isinstance(doc, dict):
        print(f"error: '{manifest}' is not a JSON object; nothing was written.", file=sys.stderr)
        sys.exit(1)
    ns = argparse.Namespace(manifest=manifest, **fields)
    try:  # a bind, or an unbind that clears the binding, takes a terminal and a typed answer before anything is written
        hostbind.ask_first("bind" if func_name == "cmd_bind" else "unbind", doc, ns)
    except hostbind.Refused as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    try:
        rc = getattr(hostbind, func_name)(doc, ns)
    except hostbind.control_signing.ControlFileRefused as e:  # a manifest edited on disk
        print(hostbind.refused_message(manifest, e), file=sys.stderr)
        sys.exit(1)
    except OSError as e:
        print(f"error: the manifest at '{manifest}' could not be written ({type(e).__name__}); nothing was "
              "changed.", file=sys.stderr)
        sys.exit(1)
    if rc:
        sys.exit(rc)


def _cmd_keyring_bind(args):
    """Bind a secret to the hosts named, as `python -m coreforged_mcp.plugins.keyring.hostbind_cli bind` does."""
    _run_hostbind("cmd_bind", secret=args.secret, hosts=args.hosts, custom=args.custom)


def _cmd_keyring_unbind(args):
    """Take the hosts named off a secret's binding, or clear the binding when none is named, as
    `python -m coreforged_mcp.plugins.keyring.hostbind_cli unbind` does."""
    _run_hostbind("cmd_unbind", secret=args.secret, hosts=args.hosts)


def _cmd_keyring_add(args):
    """Add (or --replace) a secret to the KeyRing and grant it to a caller.

    Delegates to plugins/keyring/cfkr_intake.py's cmd_add -- the exact function
    `python -m coreforged_mcp.plugins.keyring.intake add` dispatches to -- so
    the crypto, storage and never-echo-value behavior are identical, not
    reimplemented. This entrypoint exists because a pipx-installed gateway has
    no system `coreforged_mcp` on PYTHONPATH: `python -m coreforged_mcp...`
    raises ModuleNotFoundError there, while `coreforged-mcp` (this script)
    always runs inside whatever environment it was installed into and can
    reach its own package. Reaches cfkr_intake.py
    the same way cmd_allow_domain/cmd_remove_domain/cmd_list_domains already
    reach plugins/keyring (sys.path insert + bare import), not a dotted
    import -- that is the proven-working route into this plugin from cfmcp_cli.py.
    """
    _run_intake("cmd_add", argparse.Namespace(
        name=args.name,
        from_file=args.from_file,
        prompt=args.prompt,
        from_clipboard=getattr(args, "from_clipboard", False),
        client_id=getattr(args, "client_id", None),
        prompt_secret=getattr(args, "prompt_secret", False),
        grant=args.grant,
        service=args.service,
        description=args.description,
        replace=args.replace,
    ))


# What `setup --plugin` says for a product that isn't installed.
SETUP_NOT_INSTALLED = ("{name} isn't installed on this computer, so there is no setup to run. Add it from your "
                       "CoreForged menu (coreforged-mcp menu), then run this again.")


def cmd_setup(args):
    """Run the setup wizard."""
    plugin_name = getattr(args, "plugin", None)
    if plugin_name:
        _run_plugin_setup(plugin_name, auto=args.auto)
        return
    from coreforged_mcp.cfmcp_setup_wizard import run_setup
    run_setup(auto=args.auto)


def _check_kit_before_setup(plugin_name: str, copy: dict) -> None:
    """Before an installed copy's setup is imported: once a release key is pinned (cfmcp_kit_signature.enforcing), a
    CoreForged kit whose files aren't the ones the key signed is refused, by name and with the way to fetch the signed
    copy, and the setup never runs (exit 1). With no key pinned, or for a plugin that isn't a kit, nothing changes."""
    from coreforged_mcp import cfmcp_kit_signature as kit_signature

    if not kit_signature.is_kit(plugin_name) or not kit_signature.enforcing():
        return
    plugin_dir = copy.get("_plugin_dir", "")
    try:
        kit_signature.check_installed(plugin_dir, plugin_name)
    except kit_signature.KitRefused as refused:
        print(kit_signature.setup_refusal(plugin_name, plugin_dir, refused.code), file=sys.stderr)
        sys.exit(1)


def _run_plugin_setup(plugin_name: str, auto: bool = False):
    """Dispatch setup to a plugin's own setup module: the one of the copy with the higher version.

    The gateway can carry a copy of a plugin and the buyer can have installed one under the same name. Which copy's
    setup runs is cfmcp_plugin_copy.choose_copy's answer: the copy with the higher
    plugin.json version, the installed copy when the versions are equal, a version that can't be read counting as older,
    and only the bundled copy for the KeyRing. That copy's setup runs, and the other copy's never does, so a newer wizard
    is not left behind an older one. Docking doesn't follow the version: the installed copy docks, as it always did
    (cfmcp_plugin_copy.dock_copy), because the higher version wins at setup only, and the note this prints says so.
    A bundled plugin's setup imports as a package module. A plugin installed with install-plugin lives in
    ~/.coreforged/plugins/<dir>/, outside any package, so its setup.py is found there by the plugin's manifest name and
    loaded by path. Either runs with a character the console can't encode printed as '?' (_replace_unencodable_output).
    The wheel carries no product, so a product with no copy in either place is said to be not installed.
    """
    from coreforged_mcp.cfmcp_plugin_copy import choose_copy, setup_note
    bundled = _copy_in(_BUNDLED_PLUGINS, plugin_name, "bundled")
    installed = _copy_in(os.path.join(os.path.expanduser("~"), ".coreforged", "plugins"), plugin_name, "user")
    used = choose_copy(plugin_name, bundled, installed)
    loss = setup_note(plugin_name, bundled, installed)
    if loss:
        print(loss)
    if used is not None and used is not bundled:
        _check_kit_before_setup(plugin_name, used)
    with _replace_unencodable_output():
        mod = None
        if used is not None and used is bundled:
            mod = _import_bundled_setup(used)
        elif used is not None:
            mod = _load_setup_at(used["_plugin_dir"], plugin_name)
        if mod is None:
            # The wheel carries no product, so a product with no copy anywhere is one the buyer hasn't installed.
            from coreforged_mcp.cfmcp_product_install import catalog
            product = next((p for p in catalog() if p.plugin == plugin_name and not p.bundled), None)
            if used is None and product is not None:
                print(SETUP_NOT_INSTALLED.format(name=product.name))
            else:
                print(f"Plugin '{plugin_name}' does not have a setup module.")
            return
        mod.run_setup(auto=auto)


@contextlib.contextmanager
def _replace_unencodable_output():
    """While a plugin's setup runs, sys.stdout and sys.stderr print a character their encoding can't encode as '?'
    instead of raising UnicodeEncodeError.

    A wizard's words are its plugin's own, and this door runs every product's, now and later. On Windows, output piped
    to another program (an AI tool's shell captures it that way) is encoded with the legacy code page when neither
    PYTHONIOENCODING nor UTF-8 mode says otherwise, and that code page can lack a character a wizard prints, such as an
    arrow or a check mark: the first print of one stopped the wizard with a traceback. The encoding stays as it is, so
    every character it has prints as itself. Each stream gets its own setting back when the setup returns, and a stream
    that can't be reconfigured is left as it is.
    """
    changed = []
    for stream in (sys.stdout, sys.stderr):
        old = getattr(stream, "errors", None)
        if not old or old == "replace" or not hasattr(stream, "reconfigure"):
            continue
        try:
            stream.reconfigure(errors="replace")
        except (OSError, ValueError):
            continue
        changed.append((stream, old))
    try:
        yield
    finally:
        for stream, old in changed:
            try:
                stream.reconfigure(errors=old)
            except (OSError, ValueError):
                pass


def _copy_in(root: str, plugin_name: str, source: str) -> dict | None:
    """The manifest of the copy of ``plugin_name`` under ``root``, found as the gateway's discovery finds one (see
    _plugin_folder), with its folder and ``source`` ("bundled" or "user") recorded the way discovery records them; None
    when there is no such copy. A manifest that isn't a JSON object counts as one with no version."""
    folder = _plugin_folder(root, plugin_name)
    if folder is None:
        return None
    try:
        with open(os.path.join(folder, "plugin.json"), encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, ValueError):
        return None
    manifest = dict(manifest) if isinstance(manifest, dict) else {}
    manifest["_plugin_dir"] = folder
    manifest["_source"] = source
    return manifest


def _import_bundled_setup(copy: dict):
    """The setup module of the bundled copy ``copy``, imported as the package module it is, or None."""
    import importlib
    try:
        return importlib.import_module(f"coreforged_mcp.plugins.{os.path.basename(copy['_plugin_dir'])}.setup")
    except ImportError:
        return None


def _plugin_folder(root: str, plugin_name: str) -> str | None:
    """The directory under ``root`` of the plugin whose plugin.json names ``plugin_name``.

    Matches the gateway's discovery: entries starting with '_' are skipped, and a manifest
    with no name is known by its directory. The name is compared, never joined into a path.
    When more than one manifest claims the name, the directory spelled the same wins.
    """
    if not os.path.isdir(root):
        return None
    matches = []
    for entry in sorted(os.listdir(root)):
        if entry.startswith("_"):
            continue
        path = os.path.join(root, entry)
        manifest_path = os.path.join(path, "plugin.json")
        if not os.path.isfile(manifest_path):
            continue
        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
        except (OSError, ValueError):
            continue
        name = manifest.get("name", entry) if isinstance(manifest, dict) else entry
        if name == plugin_name:
            if entry == plugin_name:
                return path
            matches.append(path)
    return matches[0] if matches else None


def _load_setup_at(plugin_dir: str, plugin_name: str):
    """The setup module in ``plugin_dir``, an installed plugin's folder, loaded by path, or None when it has no setup.py."""
    import importlib.util
    setup_path = os.path.join(plugin_dir, "setup.py")
    if not os.path.isfile(setup_path):
        return None
    safe = re.sub(r"[^A-Za-z0-9_]", "_", plugin_name)
    from coreforged_mcp import cfmcp_kit_signature as kit_signature
    if kit_signature.is_kit(plugin_name):  # its setup, and every module it imports from the kit, read the source
        kit_signature.load_from_source(plugin_dir)
    name = f"_coreforged_user_plugin_{safe}_setup"
    spec = importlib.util.spec_from_file_location(name, setup_path, loader=kit_signature.loader_for(name, setup_path))
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    # The plugin's own modules import as siblings, as they do when the gateway docks it.
    if plugin_dir not in sys.path:
        sys.path.insert(0, plugin_dir)
    spec.loader.exec_module(mod)
    return mod


def _cmd_scan(args):
    from coreforged_mcp.cfmcp_consolidate import cmd_scan
    cmd_scan(args)


def _cmd_consolidate(args):
    from coreforged_mcp.cfmcp_consolidate import cmd_consolidate
    return cmd_consolidate(args)


def cmd_health(args):
    """Show secret health dashboard — expired, stale, missing credentials."""
    from coreforged_mcp.cfmcp_health import run_health_check, format_health_report
    from coreforged_mcp.cfmcp_menu import record_tool_use, get_menu

    result = run_health_check()
    print(format_health_report(result))

    record_tool_use("health")
    menu = get_menu("health")
    if menu:
        print(menu)


def cmd_rotate_key(args):
    """Rotate the master encryption key with automatic backup."""
    from coreforged_mcp.cfmcp_rotate import rotate_master_key, format_rotation_report
    from coreforged_mcp.cfmcp_menu import record_tool_use, get_menu

    result = rotate_master_key(dry_run=args.dry_run)
    print(format_rotation_report(result))

    if result["status"] == "rotated":
        record_tool_use("rotate")
        menu = get_menu("rotate")
        if menu:
            print(menu)


class SecretInputError(Exception):
    """A visible prompt could not run (stdin is not a real terminal), or the read was cancelled."""


def show_typing_enabled(flag=None) -> bool:
    """Whether to echo what is typed: an explicit --show flag, or COREFORGED_SHOW_TYPING set truthy."""
    import os
    if flag:
        return True
    return os.environ.get("COREFORGED_SHOW_TYPING", "").strip().lower() in ("1", "true", "yes", "on")


def stdin_is_terminal() -> bool:
    """True only when stdin is a real terminal a person types at -- not a pipe, a file, NUL, or a
    replaced sys.stdin. On Windows isatty() is true for NUL too, so the console mode is read as well."""
    import os
    import sys
    stream = sys.stdin
    if stream is None or stream is not sys.__stdin__:
        return False
    try:
        fd = stream.fileno()
        if not os.isatty(fd):
            return False
    except (AttributeError, OSError, ValueError):
        return False
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        import msvcrt
        handle = msvcrt.get_osfhandle(fd)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetConsoleMode.restype = wintypes.BOOL
        mode = wintypes.DWORD()
        return bool(kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (ImportError, OSError, AttributeError, ValueError):
        return False


def read_secret(prompt, *, show=None):
    """Read a secret at ``prompt``. Hidden by default (getpass, no echo). With ``show`` (from --show) or
    COREFORGED_SHOW_TYPING set, print one line that the input will be shown, then read it with echo --
    but only at a real terminal; otherwise raise SecretInputError rather than hang or echo to a log."""
    import getpass
    if not show_typing_enabled(show):
        import warnings
        with warnings.catch_warnings():
            # A terminal that can't hide input makes getpass warn and read with echo on; treat that
            # warning as a refusal, as the keyring's intake does, so a secret is never echoed into a log.
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                return getpass.getpass(prompt)
            except getpass.GetPassWarning:
                raise SecretInputError(
                    "this terminal cannot hide what you type, so nothing was read. Use PowerShell, cmd "
                    "or macOS Terminal, or pass --show to type it where it is visible.") from None
            except (EOFError, KeyboardInterrupt):
                raise SecretInputError("cancelled; nothing was read.") from None
    if not stdin_is_terminal():
        raise SecretInputError(
            "showing what you type needs a real terminal, and stdin here is not one (a pipe, a file, "
            "NUL, or an agent shell). Run it in PowerShell, cmd or a terminal, or leave the show option off.")
    print("Note: what you type next will be shown on screen.")
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        raise SecretInputError("cancelled; nothing was read.") from None


def _key_passphrase(prompt, show=None):
    """The passphrase for a key export/import: from COREFORGED_KEY_PASSPHRASE for automation, else a
    prompt. Hidden by default; with --show or COREFORGED_SHOW_TYPING the input is echoed, but only at a
    real terminal. Keeps the passphrase out of argv and shell history."""
    import os
    env = os.environ.get("COREFORGED_KEY_PASSPHRASE")
    if env:
        return env
    return read_secret(prompt, show=show)


def cmd_export_key(args):
    """Export the master key to a passphrase-protected file, so it can move to another machine."""
    from coreforged_mcp.plugins.keyring.cfkr_crypto import export_master_key, StoreDecryptError
    try:
        passphrase = _key_passphrase("Passphrase to protect the export: ", show=getattr(args, "show", False))
    except SecretInputError as e:
        print(str(e))
        return 1
    if not passphrase:
        print("A passphrase is required.")
        return 1
    try:
        path = export_master_key(passphrase, args.path)
    except StoreDecryptError:
        print("There is no master key on this machine to export.")
        return 1
    except (ValueError, OSError) as e:
        print(str(e))
        return 1
    print(f"Master key exported to {path}. Keep the passphrase safe -- it is the only way to open this file.")


def cmd_import_key(args):
    """Import a passphrase-protected master key export onto this machine's keystore."""
    from coreforged_mcp.plugins.keyring.cfkr_crypto import import_master_key
    try:
        passphrase = _key_passphrase("Passphrase for the export: ", show=getattr(args, "show", False))
    except SecretInputError as e:
        print(str(e))
        return 1
    try:
        import_master_key(passphrase, args.path)
    except (ValueError, OSError) as e:
        print(str(e))
        return 1
    print("Master key imported into this machine's keystore.")


# What decode's summary prints in place of the statuses wrong_shard (WS1 and WS1b; F22) and damaged. The statuses stay as they
# are inside the code, where tests and the decoder's vectors pin them; a code the buyer typed is named as the one that failed.
DECODE_LOCKED = "locked (no Activation code on this computer opened it)"
DECODE_LOCKED_TYPED = "locked (the Activation code you typed didn't open it)"
DECODE_DAMAGED = "damaged (unzip the kit again into the same folder and replace the files when asked)"


def _decode_status_word(status: str, typed: bool) -> str:
    """The word decode's summary prints for a file's ``status``: wrong_shard reads as locked, damaged carries its cure, any
    other status as it is."""
    if status == "damaged":
        return DECODE_DAMAGED
    if status != "wrong_shard":
        return status
    return DECODE_LOCKED_TYPED if typed else DECODE_LOCKED


def cmd_decode(args):
    """Decrypt a .gbk/.guidebook file, or a directory/zip of guide files, using identity shard."""
    from coreforged_mcp.cfmcp_guidebook_decode import (
        NEWER_STORE_NOTE, claimed_records, decode_guide, decode_path,
        peek_plugin_name, pick_identity_for, ScanRefused)
    import sys as _sys

    product_explicit = bool(args.product)
    per_file = None  # claimed records: a folder or zip gives each of its files the one whose key opens it
    if args.shard and args.product:
        choices = [(args.shard, args.product)]
    else:
        records, newer = claimed_records()
        if newer is not None:
            if not records:
                # A newer KeyRing wrote the store, so no identity was read from it: not the same as none claimed.
                print(f"Error: the KeyRing store can't be read: {newer}.", file=sys.stderr)
                print("Update CoreForged (pipx upgrade coreforged-mcp, or pip install -U coreforged-mcp), then run this "
                      "again.", file=sys.stderr)
                _sys.exit(1)
            # identity.json holds the shard claim stored beside the store, so decode goes on with it, and says so.
            print(NEWER_STORE_NOTE, file=sys.stderr)
        if not records:
            print("No identity found. Run 'coreforged-mcp claim' first.")
            _sys.exit(1)
        # Each claimed product has its own shard, and a guide is decoded with the record whose key opens it. Named
        # --product: that product's own record. Nothing named: every record, and below, the one that opens the guide,
        # file by file in a folder or zip. --shard named alone: the record it belongs to, or, when it is recorded for
        # no product, the shard with each claimed product, and the guide picks.
        if args.shard:
            choices = per_file = ([r for r in records if r[0] == args.shard]
                                  or [(args.shard, product) for _, product in records])
        elif args.product:
            per_file = [r for r in records if r[1] == args.product]
            if not per_file:
                claimed = ", ".join(product for _, product in records)
                print(f"Error: no Activation code for '{args.product}' is claimed on this machine (claimed here: {claimed}). "
                      "Run 'coreforged-mcp claim' first.", file=sys.stderr)
                _sys.exit(1)
            choices = per_file
        else:
            choices = per_file = records
    shard, product_slug = choices[0]

    if len(shard) != 64:
        print(f"Activation code must be 64 hex characters, got {len(shard)}")
        _sys.exit(1)

    # A directory or .zip holds many guide files (its guide + journey/*.md) — decrypt
    # every encrypted one in place and report a summary. A single file keeps the
    # original behavior: decrypted text goes to stdout, nothing is written to disk.
    if os.path.isdir(args.guidebook) or args.guidebook.endswith(".zip"):
        try:
            results = decode_path(args.guidebook, shard, product_slug, choices=per_file)
        except ScanRefused as e:
            print(f"Error: {e}", file=sys.stderr)
            _sys.exit(1)
        # No product was named and nothing in the folder opened: every file reports
        # wrong_shard, which looks like a bad shard when the folder may be another
        # product's. The hint says so, names the folder's plugin.json and lists the
        # products claimed. It doesn't fire when the caller
        # named a product -- an explicit --product that's still wrong is a plain
        # wrong_shard/wrong_product call for the caller to re-check.
        if results and not product_explicit and all(r["status"] == "wrong_shard" for r in results):
            print(
                f"\nThe guide files in '{args.guidebook}' don't open for any product claimed on this machine. "
                "Run 'coreforged-mcp claim' for the product this folder holds.",
                file=sys.stderr,
            )
            hint = peek_plugin_name(args.guidebook)
            if hint:
                print(f"  The folder's plugin.json names it '{hint}'.", file=sys.stderr)
            print(f"  Products claimed on this machine: {', '.join(product for _, product in records)}",
                  file=sys.stderr)
            _sys.exit(1)

        if not results:
            print(f"No encrypted guide files found under {args.guidebook}")
            return
        ok = [r for r in results if r["status"] == "decoded"]
        print(f"Decrypted {len(ok)} of {len(results)} file(s):")
        for r in results:
            print(f"  {r['file']}: {_decode_status_word(r['status'], bool(args.shard))}")
        # decode_path lists only the files it tried, and any status but decoded (wrong_shard, damaged, error) is a file
        # it left encrypted: the run fails then, and main() makes the 1 its exit status.
        if len(ok) < len(results):
            return 1
        return

    with open(args.guidebook, encoding="utf-8") as f:
        source = f.read()

    shard, product_slug = pick_identity_for(source, choices)
    decoded = decode_guide(source, shard, product_slug)
    _sys.stdout.buffer.write(decoded.encode("utf-8"))
    # decode_guide marks each part it could not decrypt in the text it returns, and has said so on stderr.
    if "[DECRYPTION FAILED" in decoded:
        return 1


def cmd_dashboard(args):
    """Generate a personalized KeyRing dashboard from your ring data."""
    from coreforged_mcp.cfmcp_menu import record_tool_use, get_menu
    from datetime import date

    output = args.output or os.path.join(
        os.path.expanduser("~"), ".coreforged", "keyring-dashboard.html"
    )
    os.makedirs(os.path.dirname(output), exist_ok=True)

    # Read key metadata from the manifest (names and descriptions only, never a secret value). It is the
    # one the server and `keyring add` read: the user's copy, else a copy beside the code under the buyer's
    # name (a bare install), else the packaged template (cfkr_keyring_paths.resolve_path).
    keyring_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins", "keyring")
    sys.path.insert(0, keyring_dir)
    from cfkr_keyring_paths import resolve_path
    manifest = None
    manifest_path = resolve_path("secret_manifest.json", keyring_dir)
    if os.path.isfile(manifest_path):
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)

    if not manifest or not manifest.get("secrets"):
        print("  No keyring data found. Run 'coreforged-mcp setup' and")
        print("  'coreforged-mcp consolidate' to populate your ring first.")
        sys.exit(1)

    secrets = manifest["secrets"]
    today = date.today()
    keys_data = []
    for name in sorted(secrets):
        info = secrets[name]
        added = info.get("added", "unknown")
        age_days = -1
        if added and added != "unknown":
            try:
                age_days = (today - date.fromisoformat(added)).days
            except ValueError:
                pass
        keys_data.append({
            "name": name,
            "service": info.get("service", "unknown"),
            "description": info.get("description", name),
            "status": info.get("status", "unknown"),
            "added": added,
            "last_accessed": info.get("last_accessed", "never"),
            "access_count": info.get("access_count", 0),
            "rotation_status": info.get("rotation_status", "fresh"),
            "age_days": age_days,
            "expires": info.get("expires"),
            "exposed": info.get("exposed", False),
            "exposure_events": info.get("exposure_events", 0),
        })

    # Find the dashboard template: the packaged one, which carries the KeyRing's cfkr_ prefix, or in a checkout of the
    # repo the staging copy, which isn't shipped and keeps its name. The page written for the buyer keeps its name too.
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    template_candidates = [
        os.path.join(pkg_dir, "templates", "cfkr_keyring-dashboard.html"),
        os.path.join(os.path.dirname(os.path.dirname(pkg_dir)), "staging", "keyring-dashboard.html"),
    ]
    template_path = None
    for candidate in template_candidates:
        if os.path.isfile(candidate):
            template_path = candidate
            break

    if not template_path:
        print("  Dashboard template not found.")
        print("  Reinstall coreforged-mcp or check your installation.")
        sys.exit(1)

    with open(template_path, encoding="utf-8") as f:
        html = f.read()

    keys_json = json.dumps(keys_data, separators=(",", ":"))
    html = html.replace("const KEYS = [];", f"const KEYS = {keys_json};", 1)

    with open(output, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"  Dashboard generated: {len(keys_data)} keys")
    print(f"  Output: {output}")
    print()
    print("  Open in your browser to view.")

    record_tool_use("dashboard")
    menu = get_menu("dashboard")
    if menu:
        print(menu)


def _get_version():
    from coreforged_mcp import __version__
    return __version__


def _which_product() -> str:
    """The gate command's help for its product: the kits whose steps the terminal serves in this home (cfmcp_gate.gate_kits,
    in the product table's order), each by the name it answers to and the name the terminal shows for it."""
    from coreforged_mcp.cfmcp_gate import gate_kits
    from coreforged_mcp.cfmcp_terminal import _SHORT_NAMES
    names = [f"{product.principal or product.plugin} ({_SHORT_NAMES.get(product.plugin, product.name)})"
             for product, _journey in gate_kits()]
    if not names:
        return "Which product: none of your products has steps to answer."
    return "Which product: " + (", ".join(names[:-1]) + " or " if len(names) > 1 else "") + names[-1]


def main():
    parser = argparse.ArgumentParser(
        prog="coreforged-mcp",
        description="CoreforgedMCP — one MCP server to dock them all",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_get_version()}")
    parser.add_argument("--quiet", action="store_true", help="Suppress first-run welcome")
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="Start the gateway server")
    _add_run_arguments(run_parser)
    status_parser = sub.add_parser("status", help="Show discovered plugins and loadouts")
    status_parser.add_argument("--loadout", help="Show what this loadout would dock and the caller it declares")
    sub.add_parser("tools", help="List the tools this project's loadout docks, one line each")
    call_parser = sub.add_parser("call", help="Run one tool the way the MCP server would, and print its result")
    call_parser.add_argument("tool", help="the tool's name, as `coreforged-mcp tools` lists it")
    call_parser.add_argument("arguments", nargs="?", default=None,
                             help="the tool's arguments as one JSON object (none, if left out)")
    _add_dock_commands(sub)
    gate_parser = sub.add_parser("gate", help="Answer a step that's yours, in your own terminal")
    product_arg = gate_parser.add_argument("product", help="Which product")

    def _gate_help(format_help=gate_parser.format_help) -> str:
        product_arg.help = _which_product()  # read when the help is shown, so no other command loads a kit
        return format_help()

    gate_parser.format_help = _gate_help
    gate_parser.add_argument("gate", nargs="?", default=None,
                             help=GATE_STEP_HELP_DRAFT)
    gate_parser.add_argument("--all", action="store_true",
                             help=GATE_ALL_HELP_DRAFT)
    gate_parser.add_argument("path", nargs="?", default=None,
                             help="Which way, if the step has more than one. Leave it out if you're not sure.")
    import_seeds = sub.add_parser("import-seeds", help="Put a seed file's entries in a product's ledger as proposals, for your own yes, in your own terminal")
    import_seeds.add_argument("product", help="Which product")
    import_seeds.add_argument("file", help='The seed file: JSON with a list of entries under "seeds"')
    import_seeds.add_argument("property", nargs="?", default=None, help="The GA4 property (the journey's, if left out)")
    paid_media = sub.add_parser("paid-media", help="Approve Paid Media's Google Ads changes in your own terminal")
    paid_media_sub = paid_media.add_subparsers(dest="pm_command")
    paid_media_apply = paid_media_sub.add_parser("apply", help="Show a batch of Google Ads changes, and approve it")
    paid_media_apply.add_argument("batch", help="the batch's code, from the line Paid Media showed you")
    paid_media_sub.add_parser("writes-on", help="Switch Paid Media's Google Ads writes back on")
    paid_media_sub.add_parser("daily-total", help="Set the most your account's daily budgets may add up to")
    init_parser = sub.add_parser("init", help="Add CoreforgedMCP to .mcp.json in the current directory, or with "
                                              "--client to that client's own config file")
    init_parser.add_argument("--loadout", help="Set COREFORGED_LOADOUT in the generated entry (e.g. analytics)")
    init_parser.add_argument("--caller", help=INIT_CALLER_HELP)
    init_parser.add_argument("--client", choices=CLIENTS,
                             help="write the entry into this client's own config file, in its own format")
    init_parser.add_argument("--print", dest="print_only", action="store_true",
                             help="print the entry and the file it belongs in, and write nothing")

    setup_parser = sub.add_parser("setup", help="Guided first-time setup wizard")
    setup_parser.add_argument("--auto", action="store_true", help="Non-interactive mode (apply safe defaults)")
    setup_parser.add_argument("--plugin", type=str, default=None, help="Run setup for a specific plugin (e.g. digital-analytics)")

    passthrough = sub.add_parser("passthrough", help="Approve, or take back, the values a proxied plugin is given "
                                                     "from your computer each time it starts (run it yourself)")
    passthrough.add_argument("action", choices=["approve", "revoke"])
    passthrough.add_argument("plugin", help="The proxied plugin's name")

    install = sub.add_parser("install-plugin", help="Install a plugin from a zip file")
    install.add_argument("path", help="Path to plugin .zip file")
    install.add_argument("--key", help="License key for paid plugins. Left out at a terminal, install-plugin asks "
                                       "for it, hidden as you type unless you choose to see it (--show)")
    install.add_argument("--show", action="store_true",
                         help="Show the key as you type it when install-plugin asks, at a real terminal")
    install.add_argument(
        "--no-skills", action="store_true",
        help="Don't install the plugin's bundled skills/*.md to ~/.claude/skills/",
    )
    install.add_argument(
        "--replace-skills", action="store_true",
        help="Also replace a skill in ~/.claude/skills/ that has the same name as one of the plugin's, when it is one you "
             "wrote or changed. A skill this kit shipped earlier is replaced without this flag when a signed record "
             "of the kit on this PC lists it",
    )
    install_bundle = sub.add_parser("install-bundle", help=INSTALL_BUNDLE_HELP_DRAFT)
    install_bundle.add_argument("path", help=INSTALL_BUNDLE_PATH_HELP_DRAFT)
    install_bundle.add_argument("--no-skills", action="store_true", help=INSTALL_BUNDLE_NO_SKILLS_HELP_DRAFT)
    install_bundle.add_argument("--replace-skills", action="store_true", help=INSTALL_BUNDLE_REPLACE_SKILLS_HELP_DRAFT)

    claim_parser = sub.add_parser("claim", help="Claim an Activation code from your activation page; with no Activation code, "
                                                "open your CoreForged menu")
    claim_parser.add_argument("shard", nargs="?", metavar="ACTIVATION_CODE",
                              help="Activation code (64-char hex from your activation page). Optional: without one, "
                                   "your CoreForged menu opens, where you paste it")
    claim_parser.add_argument(
        "--force",
        action="store_true",
        help="Reserved; currently has no effect (claim always updates the stored identity)",
    )
    claim_parser.add_argument(
        "--path",
        help="Directory or .zip holding the product's guide and journey files to decrypt in place "
             "(default: current directory — run claim from the folder you unzipped the product into)",
    )

    unclaim_parser = sub.add_parser("unclaim", help="Remove identity (factory reset)")
    unclaim_parser.add_argument("--product", help="Remove only this product's identity (e.g. digital-analytics-manager)")

    welcome_parser = sub.add_parser(_WELCOME_NAMES[0], aliases=_WELCOME_NAMES[1:], help=WELCOME_HELP,
                                    description=WELCOME_HELP)
    welcome_parser.add_argument("--no-browser", action="store_true", help=NO_BROWSER_HELP)
    email_parser = sub.add_parser(_EMAIL_NAMES[0], aliases=_EMAIL_NAMES[1:], help=EMAIL_HELP, description=EMAIL_HELP)
    email_parser.add_argument("--no-browser", action="store_true", help=NO_BROWSER_HELP)

    allow_domain = sub.add_parser("allow-domain", help="Add a domain to the KeyRing allowlist")
    allow_domain.add_argument("domain", help="Domain to allow (e.g. api.example.com)")

    remove_domain = sub.add_parser("remove-domain", help="Remove a domain from the KeyRing allowlist")
    remove_domain.add_argument("domain", help="Domain to remove")

    sub.add_parser("list-domains", help="List all allowed domains for KeyRing requests")
    sub.add_parser("health", help="Secret health dashboard — expired, stale, missing credentials")

    rotate = sub.add_parser("rotate-key", help="Rotate the master encryption key")
    rotate.add_argument("--dry-run", action="store_true", help="Show what would happen without rotating")

    export_key = sub.add_parser("export-key", help="Export the master key to a passphrase-protected file, to move machines")
    export_key.add_argument("path", help="Where to write the encrypted key export")
    export_key.add_argument("--show", action="store_true",
                            help="Show the passphrase as you type it (needs a real terminal)")
    import_key = sub.add_parser("import-key", help="Import a passphrase-protected master key export onto this machine")
    import_key.add_argument("path", help="The encrypted key export to read")
    import_key.add_argument("--show", action="store_true",
                            help="Show the passphrase as you type it (needs a real terminal)")

    keyring = sub.add_parser("keyring", help="Manage KeyRing secrets")
    keyring_sub = keyring.add_subparsers(dest="keyring_command", required=True)
    keyring_add = keyring_sub.add_parser(
        "add", help="Add (or --replace) a secret to the KeyRing and grant it to a caller"
    )
    keyring_add.add_argument("name", help="the secret's name, e.g. cf-ga4-credentials")
    keyring_source = keyring_add.add_mutually_exclusive_group(required=True)
    keyring_source.add_argument("--from-file", help="file holding the value (UTF-8 text)")
    keyring_source.add_argument(
        "--prompt", action="store_true",
        help="type or paste the value at a hidden prompt; run it yourself in PowerShell, cmd or "
             "macOS Terminal, never through an agent's shell",
    )
    keyring_source.add_argument(
        "--from-clipboard", action="store_true",
        help="read the key from your clipboard, then clear it; run it yourself in PowerShell, cmd or macOS "
             "Terminal, never through an agent's shell",
    )
    keyring_source.add_argument(
        "--prompt-secret", action="store_true",
        help="with --client-id: type or paste the OAuth client's secret at a hidden prompt",
    )
    keyring_add.add_argument(
        "--client-id",
        help="the Google Ads OAuth client's ID, for a client Google no longer lets you download as JSON",
    )
    keyring_add.add_argument("--grant", required=True, help="the caller (COREFORGED_CALLER) that may use it")
    keyring_add.add_argument("--service", help="service recorded in the manifest (default: inferred, else 'unknown')")
    keyring_add.add_argument("--description", help="description recorded in the manifest")
    keyring_add.add_argument("--replace", action="store_true", help="overwrite a secret already on the ring")
    keyring_sub.add_parser(
        "list", help="List the keys on the KeyRing: names, who may use each, and when each was added (never a value)"
    )
    keyring_oauth = keyring_sub.add_parser(
        "oauth", help="Consent in your browser; the refresh token goes straight to the KeyRing"
    )
    keyring_oauth.add_argument("provider", choices=["google-ads"], help="the OAuth provider")
    keyring_oauth.add_argument("--grant", required=True, help="the caller (COREFORGED_CALLER) that may use it")
    keyring_oauth.add_argument(
        "--testing", action="store_true",
        help="the OAuth consent screen is in Testing: record the refresh token's 7-day expiry",
    )
    keyring_oauth.add_argument("--timeout", type=int, default=300,
                               help="seconds to wait for the consent (30-1800, default 300)")
    keyring_oauth.add_argument("--no-browser", action="store_true",
                               help="print the consent address instead of opening a browser")
    keyring_oauth.add_argument("--account", help="the Google account you will sign in with (asked when left out)")
    keyring_oauth.add_argument("--paste", action="store_true",
                               help="finish in a browser on another computer: sign in there, then paste the address "
                                    "it ends on")
    keyring_oauth.add_argument("--diagnosis",
                               help="after a sign-in that did not finish: what went wrong and what is different now")
    keyring_remove = keyring_sub.add_parser(
        "remove", help="Remove one secret from the KeyRing by its exact name (value, manifest entry and grants)"
    )
    keyring_remove.add_argument("name", help="the exact name of the secret to remove; patterns are never accepted")
    keyring_revoke_grant = keyring_sub.add_parser(
        "revoke-grant",
        help="Take back one secret's grant from one caller; the secret and its other grants stay as they are",
    )
    keyring_revoke_grant.add_argument("name", help="the exact name of the secret whose grant is taken back")
    keyring_revoke_grant.add_argument("--grant", required=True,
                                      help="the caller (COREFORGED_CALLER) that loses its grant of it")
    keyring_bind = keyring_sub.add_parser("bind", help=KEYRING_BIND_HELP, description=KEYRING_BIND_HELP)
    keyring_bind.add_argument("secret", metavar="SECRET")
    keyring_bind.add_argument("hosts", nargs="+", metavar="HOST")
    keyring_bind.add_argument("--custom", action="store_true",
                              help="also mark the secret custom, opening the generic caller-directed "
                                   "path (off by default; refused with a wildcard host)")
    keyring_unbind = keyring_sub.add_parser("unbind", help=KEYRING_UNBIND_HELP, description=KEYRING_UNBIND_HELP)
    keyring_unbind.add_argument("secret", metavar="SECRET")
    keyring_unbind.add_argument("hosts", nargs="*", metavar="HOST")
    keyring_sub.add_parser(
        "sign-control",
        help="Sign (or re-sign) the KeyRing's own control files so an edit on disk is refused (a real terminal only)",
        description="Sign (or re-sign) the KeyRing's grants, host bindings, caller map and CLI adapters. "
                    "After signing, an edit to any of them on disk is refused until you re-sign here. "
                    "Run it yourself in PowerShell, cmd or macOS Terminal, never through an agent's shell.")
    for command, text in (
            ("set-caller", "Make NAME the KeyRing's default caller, the one a launch may name without asking "
                           "(a real terminal only)"),
            ("allow-caller", "Let a launch that names NAME use its keys, for good or, with --for, for a set time "
                             "(a real terminal only)"),
            ("revoke-caller", "End NAME's standing yes (a real terminal only)")):
        caller_parser = keyring_sub.add_parser(command, help=text, description=text)
        caller_parser.add_argument("name", metavar="NAME")
        if command == "allow-caller":
            caller_parser.add_argument("--for", dest="duration", metavar="DURATION",
                                       help="keep the yes only this long, such as 8h, 30m or 2d")
    keyring_proxy = keyring_sub.add_parser(
        "proxy", help="Serve a service's API on this computer with a key the KeyRing holds, which no script sees"
    )
    proxy_sub = keyring_proxy.add_subparsers(dest="proxy_service", required=True)
    proxy_anthropic = proxy_sub.add_parser(
        "anthropic", help="Take your Anthropic API key from your .env file, or a hidden prompt, onto the KeyRing"
    )
    proxy_anthropic.add_argument("--env-file", help="the .env file that holds the key (default: the one "
                                                    "python-dotenv's load_dotenv() finds from this folder)")
    proxy_anthropic.add_argument("--env-var", default="ANTHROPIC_API_KEY",
                                 help="the variable in it that holds the key (default: ANTHROPIC_API_KEY)")
    proxy_anthropic.add_argument(
        "--prompt", action="store_true",
        help="type or paste the key at a hidden prompt instead; run it yourself in PowerShell, cmd or macOS "
             "Terminal, never through an agent's shell",
    )
    proxy_anthropic.add_argument("--remove-from-file", action="store_true",
                                 help="once the ring holds the key, take its line out of the .env file without asking")
    proxy_anthropic.add_argument("--replace", action="store_true",
                                 help="put this key on the ring in place of a different one already there")
    proxy_anthropic.add_argument("--setup-only", action="store_true",
                                 help="put the key on the ring, then stop instead of serving")
    proxy_anthropic.add_argument("--port", type=_positive_int, default=None,
                                 help="the port to serve on, on 127.0.0.1 (default: a free one)")
    proxy_anthropic.add_argument("--cap-tokens", type=_positive_int, default=None,
                                 help="the session's cap on tokens (default: the proxy's own)")
    proxy_anthropic.add_argument("--cap-messages", type=_positive_int, default=None,
                                 help="the session's cap on requests (default: the proxy's own)")
    proxy_anthropic.add_argument("--max-tokens-ceiling", type=_positive_int, default=None,
                                 help="the most max_tokens one request may ask for (default: the proxy's own)")

    scan = sub.add_parser("scan", help="Discover credentials in your filesystem")
    scan.add_argument("--dir", action="append", help="Directories to scan (repeatable; default: home + common dev dirs)")
    scan.add_argument("--verbose", action="store_true", help="Show files as they are scanned")

    consolidate = sub.add_parser("consolidate", help="Scan and load credentials onto your KeyRing")
    consolidate.add_argument("--dir", action="append", help="Directories to scan (repeatable; default: home + common dev dirs)")
    consolidate.add_argument("--verbose", action="store_true", help="Show files as they are scanned")
    consolidate.add_argument("--dry-run", action="store_true", help="Show what would be written without writing")
    consolidate.add_argument("--force", action="store_true", help="Use first value found when keys conflict")

    decode = sub.add_parser("decode", help="Decrypt a .gbk guidebook file, or a product directory/.zip, using your Activation code")
    decode.add_argument("guidebook", help="Path to a .gbk/.guidebook file, or a directory/.zip to decrypt in place")
    decode.add_argument("--activation-code", dest="shard", metavar="ACTIVATION_CODE",
                        help="Activation code (default: from your KeyRing)")
    decode.add_argument("--shard", dest="shard", help=argparse.SUPPRESS)  # the old name for it, still taken, and not shown
    decode.add_argument("--product", help="Product slug (default: from identity)")

    dashboard = sub.add_parser("dashboard", help="Generate personalized KeyRing dashboard")
    dashboard.add_argument("--output", help="Output path (default: ~/.coreforged/keyring-dashboard.html)")

    args = parser.parse_args()

    if args.command != "run":
        import coreforged_mcp
        coreforged_mcp._route = "cli"

    if args.command in _SHOWS_THE_X64_NOTE:
        _show_x64_note()

    from coreforged_mcp.cfmcp_welcome import show_welcome
    if args.command not in _KEEPS_STDOUT_CLEAN and not getattr(args, "print_only", False):
        show_welcome(quiet=args.quiet)

    commands = {
        "run": cmd_run,
        "status": cmd_status,
        "tools": cmd_tools,
        "call": cmd_call,
        **dict.fromkeys(("dock", "dock-allow", "dock-revoke"), cmd_dock_yes),
        **dict.fromkeys(("dock-keep", "dock-clear"), cmd_dock_held),
        "gate": cmd_gate,
        "import-seeds": cmd_import_seeds,
        "paid-media": cmd_paid_media,
        "init": cmd_init,
        "setup": cmd_setup,
        "passthrough": cmd_passthrough,
        "install-plugin": cmd_install_plugin,
        "install-bundle": cmd_install_bundle,
        "claim": cmd_claim,
        "unclaim": cmd_unclaim,
        **dict.fromkeys(_WELCOME_NAMES, cmd_welcome),
        **dict.fromkeys(_EMAIL_NAMES, cmd_email),
        "allow-domain": cmd_allow_domain,
        "remove-domain": cmd_remove_domain,
        "list-domains": cmd_list_domains,
        "keyring": cmd_keyring,
        "scan": _cmd_scan,
        "consolidate": _cmd_consolidate,
        "health": cmd_health,
        "rotate-key": cmd_rotate_key,
        "export-key": cmd_export_key,
        "import-key": cmd_import_key,
        "decode": cmd_decode,
        "dashboard": cmd_dashboard,
    }

    if args.command in commands:
        rc = commands[args.command](args)
        if isinstance(rc, int) and not isinstance(rc, bool) and rc:
            sys.exit(rc)  # a command that refused says so in its exit status
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
