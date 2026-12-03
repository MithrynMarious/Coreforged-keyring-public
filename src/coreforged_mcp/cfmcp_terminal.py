"""The terminal route: `coreforged-mcp tools` and `coreforged-mcp call`.

An agent with a shell and no MCP connection (Zed's agent, Codex) runs the gateway's tools from the command line:
`coreforged-mcp tools` lists them and `coreforged-mcp call <tool> '<json>'` runs one. The call goes through the
gateway's own code, in this process. The gateway is imported, which docks its plugins as it does at the start of
`coreforged-mcp run`, and the tool is run by the MCP SDK's own request handling over an in-memory connection in
place of a pipe. The function that runs is the one the MCP route runs, so what it scrubs, what it refuses and what it
writes to its ledgers are the same, and so is the text that comes back.

The caller is the thing this route must not let an agent choose. On the MCP route a client starts the gateway with the
env block of the project's `coreforged` entry in `.mcp.json`, and the gateway and the KeyRing read the loadout, the
plugins and the caller from that environment (cfmcp_gateway._resolve_plugins, cfkr_server._launch_caller). This route
reads the same entry, builds the same environment, and then lets those same readers read it. It offers no flag for a
caller, a loadout or a file, and it does not look at the shell's environment, so a variable the agent sets for one
call cannot reach the gateway:

- The environment is rebuilt, not filtered. It is what the MCP SDK's stdio client hands a server (its
  get_default_environment(): PATH, HOME or USERPROFILE and the few more it names) and the five variables below, from
  the entry. Everything else the shell holds is dropped. That matters beyond the caller: the KeyRing's CLI bridge
  takes KEYRING_NODE_DIR and each adapter pin's variable from "the operator's launch environment" to choose the
  program that receives a key (cfkr_cli_bridge.py), and urllib and OpenSSL honour HTTPS_PROXY and SSL_CERT_FILE.
- An entry that sets a caller its own loadout does not declare is refused, and so is an admin principal, and a tool
  that starts another program with a key (keyring_run_cli) is not run at all: it starts that program, with the key in
  its environment, by a name looked up on PATH, and PATH is passed on (the MCP client passes it too) and is something a
  shell can change for a single call. Such a tool says so with a mark on its registration (STARTS_A_PROGRAM_WITH_A_KEY),
  and this route refuses by the mark, never by a tool's name.

What this cannot do is make the entry harder to change than the file it is. An agent that can edit `.mcp.json` can set
the loadout and the caller for its next call, where the MCP route takes a change only when the client restarts. The
route is as strong as that file; the refusals above narrow what an edit can claim, and the line printed to stderr on
every run names the caller, the loadout and the file that were used, so the transcript shows them.

A product this route docks, it docks as an agent does, through the gateway's own way for the terminal
(cfmcp_gateway.dock_for_the_terminal, never an MCP tool), so only on the user's yes: their standing yes, or, for `call`
with a person at the terminal, a y to the question this process asks there itself (_at_a_terminal). The in-memory MCP
session declares nothing it could be asked through. An agent's own shell has no terminal, so it is never asked, and its
run says which product waits for the yes. No command here gives the standing yes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import threading
from collections.abc import Mapping
from pathlib import Path

log = logging.getLogger("coreforged")

ENTRY_NAME = "coreforged"  # the key `coreforged-mcp init` writes under mcpServers

_LOADOUT = "COREFORGED_LOADOUT"
_PLUGINS = "COREFORGED_PLUGINS"
_CALLER = "COREFORGED_CALLER"
_DEFAULT_CALLER = "KEYRING_DEFAULT_CALLER"
_STORE = "KEYRING_SECRET_STORE"
# The only variables of the entry's env that this route reads: the ones the gateway and the KeyRing read to decide what
# docks, who it runs as and where the store is. Any other variable the entry sets is not passed on.
ENTRY_KEYS = (_LOADOUT, _PLUGINS, _CALLER, _DEFAULT_CALLER, _STORE)
_CALLER_KEYS = (_CALLER, _DEFAULT_CALLER)

# The principals the KeyRing keeps for the person at the terminal (cfkr_server._ADMIN_PRINCIPALS), which an agent never
# runs as. Compared in lower case, after the KeyRing has resolved the launch name through its alias map.
ADMIN_PRINCIPALS = ("_admin", "admin")
# The mark a tool carries in its registration's _meta when it starts another program with a key, which is why it runs
# only on the MCP route (the module docstring gives the reason). The KeyRing's keyring_run_cli carries it. Refusing by
# the mark and never by a name means a tool added later that does the same is refused once it carries the mark.
STARTS_A_PROGRAM_WITH_A_KEY = "coreforged.com/starts-a-program-with-a-key"

_KEYRING_MODULE = "_coreforged_plugin_keyring"  # the name the gateway gives the KeyRing when it docks it

# --- What a buyer or their agent reads. The wording is fixed. ----------------------------------------------------
USING = "Using the coreforged entry in {path} (caller: {caller}, loadout: {loadout})."
# When the entry's loadout isn't installed, the gateway starts with none, docking the KeyRing alone, and the line says
# so. The wording is fixed.
USING_DEFAULTS = ("Using the coreforged entry in {path} (caller: {caller}, loadout: none, because '{name}' isn't "
                  "installed, so a product docks when a task needs it).")
NO_ENTRY = ("No coreforged entry found in a .mcp.json here or in any folder above. In your project folder, run: "
            "coreforged-mcp init --loadout <name>")
UNREADABLE = "{path} can't be read as JSON, so this project's loadout and caller can't be known. Fix that file, then try again."
CALLER_NOT_DECLARED = ("The '{loadout}' loadout runs as the caller '{declared}', but the coreforged entry in {path} sets "
                       "{key} to '{claimed}'. Remove that entry and run: coreforged-mcp init --loadout {loadout}")
ADMIN_REFUSED = ("The terminal doesn't run tools as the admin caller ('{principal}'). Use a caller made for your product: "
                 "remove the coreforged entry from {path} and run: coreforged-mcp init --loadout <name>")
NO_PRINCIPAL = "The KeyRing's list of callers ({path}) can't be read, so the caller can't be checked. Fix that file, then try again."
MCP_ONLY_REFUSED = ("{name} isn't available from the terminal. It starts another program with a key, so it runs only "
                    "through your agent's MCP connection.")
MCP_ONLY_MARK = "[MCP connection only]"
UNKNOWN_TOOL = "No tool named '{name}' is docked for this project. List the tools with: coreforged-mcp tools"
BAD_JSON = "The arguments aren't valid JSON (line {line}, column {column}). Pass one JSON object, such as '{{\"name\": \"value\"}}'."
# Windows PowerShell 5.1 takes the double quotes out of an argument it hands a program, so '{"name": "value"}' arrives
# as {name: value}. The example below keeps its backslashes, which are what 5.1 needs.
QUOTES_STRIPPED = ("The arguments arrived without their double quotes. Windows PowerShell 5.1 removes them from a quoted "
                   r"argument. Put a backslash before each double quote, such as '{\"name\": \"value\"}', or run the "
                   "command in PowerShell 7 (pwsh).")
NOT_AN_OBJECT = "The arguments must be one JSON object."
# What the route asks and says when a product docks only on the user's yes. The wording of the two lines for a missing
# yes, and of the sentence they end with, is fixed, except that AC-1 of his DEC-013 gives `coreforged-mcp menu` in the two lines, awaiting his yes. An
# agent's shell reads the two lines as well as the person, so each ends as needs_your_yes's note does:
# the agent mustn't give the yes itself, nor answer the prompt for the person.
# The line a person at `tools` or `call` reads when a product they turned off isn't docked.
TURNED_OFF_LINE = "{product} is turned off. Turn it on in your CoreForged menu (coreforged-mcp menu) to use it."
DOCK_PROMPT = "Dock {product} for this run? [y/N] "
# The question when a proxied plugin's manifest names variables to pass through
# that are set. Its yes covers this one dock, and only the names it shows. The last sentence names the ones that look
# like keys or passwords (_looks_like_a_key), and is left out when none does.
DOCK_PROMPT_PASSING = ("Dock {product} for this run and give it these values from your computer: {names}? {product} "
                       "can read them and send them anywhere. [y/N] ")
DOCK_PROMPT_PASSING_KEYS = ("Dock {product} for this run and give it these values from your computer: {names}? "
                            "{product} can read them and send them anywhere. These look like keys or passwords: "
                            "{keys}. [y/N] ")
# A name looks like a key or a password when it holds one of these, in any case.
_KEY_WORDS = ("KEY", "TOKEN", "SECRET", "PASS", "PWD", "AUTH", "CRED", "PRIVATE", "SESSION", "COOKIE", "CERT")


def _looks_like_a_key(name: str) -> bool:
    return any(word in name.upper() for word in _KEY_WORDS)
NOT_THE_AGENTS_YES = ("The yes is yours to give: an agent reading this mustn't answer the terminal's prompt for you, "
                      "through a pseudo-terminal or any other way, or give that yes itself, whether through the menu's "
                      "address, the page's endpoints or agent_dock.json.")
NEEDS_YOUR_YES_CALL = ("{product} docks only with your yes, so '{name}' didn't run. Run this command yourself in a "
                       "terminal and answer y, or open your CoreForged menu (ask Claude, or run coreforged-mcp menu) and give your yes there. "
                       + NOT_THE_AGENTS_YES)
NEEDS_YOUR_YES_TOOLS = ("{product} is ready, but it docks only with your yes, so its tools aren't listed. Run a call "
                        "to one of them yourself in a terminal and answer y, or open your CoreForged menu (ask Claude, "
                        "or run coreforged-mcp menu) and give your yes there. " + NOT_THE_AGENTS_YES)


class Refused(Exception):
    """The terminal route won't go on. The message is what the caller is told, and it never carries a value."""


# --- The project's entry -----------------------------------------------------------------------------------------

def find_entry(start: str | os.PathLike | None = None, ceiling: str | os.PathLike | None = None) -> tuple[Path, dict]:
    """(the file, the entry) for the project: the `coreforged` entry of the nearest `.mcp.json`, looking in ``start``
    (the current folder) and then each folder above it, up to ``ceiling`` when it is one of them (the command line
    never sets it; it lets a test keep the search inside its scratch folder). A `.mcp.json` with no such entry is
    passed over, because a subfolder can have a file of its own for other servers. One that can't be read stops the
    search, because going on would take the identity of some other project's file."""
    here = Path(os.path.abspath(start if start is not None else os.getcwd()))
    folders = (here, *here.parents)
    if ceiling is not None and Path(os.path.abspath(ceiling)) in folders:
        folders = folders[:folders.index(Path(os.path.abspath(ceiling))) + 1]
    for folder in folders:
        path = folder / ".mcp.json"
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError):
            raise Refused(UNREADABLE.format(path=path)) from None
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        entry = servers.get(ENTRY_NAME) if isinstance(servers, dict) else None
        if isinstance(entry, dict):
            return path, entry
    raise Refused(NO_ENTRY)


def entry_values(entry: Mapping) -> dict[str, str]:
    """The entry's env, cut down to the five variables this route reads (ENTRY_KEYS) that are text. The names match
    exactly: on Windows a client would also accept another spelling of one, and ignoring it here can only run with fewer
    grants than the MCP route, never more."""
    env = entry.get("env")
    if not isinstance(env, dict):
        return {}
    return {key: env[key] for key in ENTRY_KEYS if isinstance(env.get(key), str)}


def launch_env(values: Mapping[str, str], inherited: Mapping[str, str]) -> dict[str, str]:
    """The whole environment the gateway runs in: what a client passes a stdio server (``inherited``) with the entry's
    values over it. Nothing else of the shell's environment is in it."""
    return {**inherited, **values}


def launch_values_of(entry: Mapping) -> dict[str, str]:
    """The entry's values as the gateway it starts gets them: its env (entry_values), and then a --loadout in its args
    over them, read and applied the way `run` does it (cfmcp_cli.loadout_flag_of and cfmcp_cli.launch_values). So an
    entry that names its loadout in its args resolves alike on both routes. Raises Refused for a flag `run` would
    refuse, in the words `run` uses."""
    import argparse
    from coreforged_mcp import cfmcp_cli
    try:
        flag = cfmcp_cli.loadout_flag_of(entry.get("args"))
        return cfmcp_cli.launch_values(flag, entry_values(entry))
    except (argparse.ArgumentError, cfmcp_cli.UnknownLoadout) as e:
        raise Refused(str(e)) from None


def _sdk_inherited() -> dict[str, str]:
    """What the MCP SDK's stdio client passes to a server it starts, before the server's own env block: the variables
    it deems safe to inherit (PATH, the home folder and a few more), from this process's environment."""
    from mcp.client.stdio import get_default_environment
    return get_default_environment()


# --- Who this run is ---------------------------------------------------------------------------------------------

def check_identity(path: Path, values: Mapping[str, str], loadouts: Mapping, principal: str | None) -> None:
    """Refuse a run that is not an agent's to make. ``loadouts`` are the profiles the gateway holds once it has loaded
    (its own merge of the bundled file and the buyer's), and ``principal`` is who the KeyRing will serve, after its
    alias map (None when no KeyRing is docked).

    A loadout that declares a caller (cfmcp_loadouts.json: analytics is dam, paid-media is pmm) is the only one an entry
    may name for it: `init` writes it from the loadout, so an entry that says another has been edited since. A loadout
    that declares none keeps whatever caller the entry sets, which is the KeyRing's own grant model. An admin
    principal is refused whatever the entry or the loadout says."""
    loadout = values.get(_LOADOUT, "").strip()
    profile = loadouts.get(loadout) if loadout else None
    declared = profile.get("caller") if isinstance(profile, dict) else None
    if isinstance(declared, str) and declared.strip():
        for key in _CALLER_KEYS:
            claimed = values.get(key, "").strip()
            if claimed and claimed != declared.strip():
                raise Refused(CALLER_NOT_DECLARED.format(
                    loadout=loadout, declared=declared.strip(), path=path, key=key, claimed=claimed))
    if principal is not None and principal.strip().lower() in ADMIN_PRINCIPALS:
        raise Refused(ADMIN_REFUSED.format(principal=principal, path=path))


class Project:
    """The gateway as this project's entry would start it, docked and checked, and what to say about it."""

    def __init__(self, path: Path, values: Mapping[str, str], gateway_module, principal: str | None):
        self.path, self.values, self.gateway_module, self.principal = path, dict(values), gateway_module, principal

    @property
    def server(self):
        return self.gateway_module.gateway

    def summary(self) -> str:
        caller = self.principal or "none"
        if self.values.get(_PLUGINS, "").strip():
            return USING.format(path=self.path, caller=caller, loadout="plugins " + self.values[_PLUGINS].strip())
        loadout = self.values.get(_LOADOUT, "").strip()
        # The gateway's own test (cfmcp_gateway._resolve_plugins): a loadout it doesn't hold docks the KeyRing alone.
        if loadout and loadout not in self.gateway_module._loadouts:
            return USING_DEFAULTS.format(path=self.path, caller=caller, name=loadout)
        return USING.format(path=self.path, caller=caller, loadout=loadout or "none")

    def not_installed(self) -> list[str]:
        """One line for each product the entry's loadout or plugins name that isn't installed here, so isn't docked,
        in the gateway's own words (cfmcp_gateway._not_installed_now): the wheel carries no product, and a tool of one
        would otherwise only be missing from the list."""
        gateway = self.gateway_module
        missing = gateway._not_installed_now(gateway._discover_plugins())
        return [f"{entry['error']} {entry['fix']}" for entry in missing.values()]


# The one variable of the shell's that the rebuilt environment keeps (wb56). It only ever turns windows off, so it can't
# change who runs or what docks, and a gateway that lost it here opened a real browser from a test on 2026-11-27.
KEPT_FROM_SHELL = ("COREFORGED_NO_BROWSER",)


def kept_from_shell(shell: Mapping[str, str]) -> dict[str, str]:
    """What of ``shell``'s environment the rebuilt one keeps: KEPT_FROM_SHELL's names, when the shell holds them."""
    return {name: shell[name] for name in KEPT_FROM_SHELL if name in shell}


def open_project(start: str | os.PathLike | None = None) -> Project:
    """Find the project's entry, put the gateway's environment together from it, import the gateway (which docks its
    plugins) and refuse an identity that is not an agent's to run as. Raises Refused. The gateway is imported only
    after the environment is in place, because docking reads it."""
    path, entry = find_entry(start)
    values = launch_values_of(entry)
    env = launch_env(values, _sdk_inherited())
    kept = kept_from_shell(os.environ)
    os.environ.clear()
    os.environ.update(env)
    os.environ.update(kept)

    # The gateway logs its docking at INFO; a command line has no use for that, and a warning still reaches stderr.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="[coreforged] %(message)s")
    import coreforged_mcp
    from coreforged_mcp import cfmcp_gateway
    coreforged_mcp._route = "cli"

    principal = _launch_principal()
    check_identity(path, values, cfmcp_gateway._loadouts, principal)
    return Project(path, values, cfmcp_gateway, principal)


def _launch_principal() -> str | None:
    """Who the docked KeyRing serves, from its own reader of the environment; None when no KeyRing is docked. A KeyRing
    that can't say is not guessed at."""
    find = getattr(sys.modules.get(_KEYRING_MODULE), "_launch_caller", None)
    if not callable(find):
        return None
    try:
        return find()
    except Exception:
        mod = sys.modules.get(_KEYRING_MODULE)
        path = getattr(mod, "_CALLER_ALIASES_PATH", "the callers file")
        raise Refused(NO_PRINCIPAL.format(path=path)) from None


# --- Talking to the gateway the way a client does ----------------------------------------------------------------

def _text(blocks) -> str:
    """What a client shows of a result's content: a text block's text, and any other block as its JSON."""
    parts = []
    for block in blocks:
        if getattr(block, "type", None) == "text":
            parts.append(block.text)
        else:
            parts.append(block.model_dump_json(exclude_none=True))
    return "\n".join(parts)


def _run_in_session(server, work):
    """Run ``work(session)``, a coroutine function, against ``server`` over an in-memory connection, and return what it
    returns. The session is the SDK's client session, and the server end is the gateway's own request handling, so a
    request goes through the same initialize, validation and result-building steps as it does over a pipe. Its client
    declares no way to answer the gateway's questions to the user, so the gateway never asks through it:
    a question at the terminal is this process's own (dock_ready)."""
    import anyio
    from mcp.shared.memory import create_connected_server_and_client_session

    async def go():
        async with create_connected_server_and_client_session(server) as session:
            return await work(session)

    return anyio.run(go)


# --- Whether a person is here to say yes -----------------------------------------------------------------------------

_IS_WINDOWS = os.name == "nt"
_isatty = os.isatty  # a seam, as the KeyRing's intake has one, so each case can be tested without a terminal


def _windows_console(fd: int) -> bool:
    """True when ``fd`` is a console's handle. On Windows os.isatty is true for every character device, NUL included,
    so it can't tell a console from `< NUL` on its own (the KeyRing's intake checks the same way)."""
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes
        handle = msvcrt.get_osfhandle(fd)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetConsoleMode.restype = wintypes.BOOL
        mode = wintypes.DWORD()
        return bool(kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (ImportError, OSError, AttributeError, ValueError):
        return False


def _at_a_terminal() -> bool:
    """Whether a person is at this run's terminal, so `call` may ask them: stdin and stdout are both the process's own
    and both a terminal, and on Windows a console's. An agent's own shell gives neither, and piped input makes stdin no
    terminal, so a command run there is never asked and refuses what needs a person's word. This tells a real console from a
    pipe. It doesn't tell a person from code that runs as the owner, which can step around this check, as around any check in a
    process."""
    for stream, own in ((sys.stdin, sys.__stdin__), (sys.stdout, sys.__stdout__)):
        if stream is None or stream is not own:
            return False
        try:
            fd = stream.fileno()
            if not _isatty(fd):
                return False
        except (AttributeError, OSError, ValueError):
            return False
        if _IS_WINDOWS and not _windows_console(fd):
            return False
    return True


def ask_at_the_console(prompt: str, *, context: str = "") -> str:
    """input(prompt) for a question a command line asks of a person it has already checked is at a terminal (_at_a_terminal), with
    the question shown on the console the answer is read from whatever stdout and stderr are: the KeyRing's one rule for that
    (cfkr_intake.ask_where_the_answer_is_read), reached by its folder as the CLI's keyring commands reach cfkr_intake. ``context``
    is what the command has printed for the person to read before the question; it is written ahead of the question only where
    stdout is not that console. Like input() it raises EOFError when no answer can be had, here also when there is no console to
    write the question to. It checks nothing about who is at the console: that is the caller's check, and the same boundary as
    _at_a_terminal's."""
    folder = os.path.join(os.path.dirname(__file__), "plugins", "keyring")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import cfkr_intake
    return cfkr_intake.ask_where_the_answer_is_read(prompt, context=context)


# How much longer than the gateway's own wait for an answer (cfmcp_gateway._CONSENT_TIMEOUT_S) the terminal waits for
# the person's line, so the gateway's no_answer is the answer that counts when none comes in time.
_TERMINAL_MARGIN_S = 2


def _drop_typeahead() -> None:
    """Drop what was typed at the terminal before its question shows, so a key pressed early, for something else, can't
    answer it: on POSIX the terminal's input queue (termios.tcflush), on Windows the console's input
    buffer (FlushConsoleInputBuffer). Only at a real terminal, the only place the question shows: stdin that is no
    terminal, such as a pipe or NUL, is left as it is. Raises when a terminal's input can't be dropped."""
    try:
        fd = sys.stdin.fileno()
        if not _isatty(fd):
            return
    except (AttributeError, OSError, ValueError):
        return
    if _IS_WINDOWS:
        if not _windows_console(fd):
            return
        import ctypes
        import msvcrt
        flush = ctypes.WinDLL("kernel32", use_last_error=True).FlushConsoleInputBuffer
        flush.argtypes, flush.restype = [ctypes.c_void_p], ctypes.c_long  # HANDLE and BOOL, as wintypes has them
        if not flush(msvcrt.get_osfhandle(fd)):
            raise OSError("the console's input wasn't dropped")
    else:
        import termios
        termios.tcflush(fd, termios.TCIFLUSH)


# What a yes the command line asks with input() says when what was typed before it can't be dropped.
NOT_DROPPED = "what was typed before the terminal's question couldn't be dropped ({kind}), so it isn't asked"


def _dropped_before_asking() -> str | None:
    """Drop what was typed before a yes the command line asks with input() (_drop_typeahead), just before it shows, so
    a key pressed early can't answer it: None once it is dropped, else NOT_DROPPED with the error's type, never its
    text, and then the yes isn't asked and nothing it would give is taken."""
    try:
        _drop_typeahead()
    except Exception as e:
        return NOT_DROPPED.format(kind=type(e).__name__)
    return None


async def _ask_the_terminal(prompt: str, wait: float) -> str | None:
    """The person's answer to ``prompt``: the prompt on stderr, so stdout keeps the tool's output alone, and one line
    read from stdin, "" at the end of input, or None when no line comes within ``wait`` seconds. What was typed before
    the prompt shows is dropped first (_drop_typeahead), so only a line typed for it answers it; when that can't be
    done, nothing is asked and the answer is None. The line is read in a thread of its own, straight from stdin's file
    descriptor, so the event loop goes on meanwhile and Ctrl+C ends the wait, and a read still waiting when the run ends
    holds none of sys.stdin's locks."""
    loop = asyncio.get_running_loop()
    line = loop.create_future()

    def read() -> None:
        try:
            said = os.read(sys.stdin.fileno(), 1024).decode("utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            said = ""
        try:
            loop.call_soon_threadsafe(lambda: line.done() or line.set_result(said))
        except RuntimeError:  # the run has ended, and no one waits for the line
            pass

    try:
        _drop_typeahead()
    except Exception as e:  # never its text
        log.warning("What was typed before the terminal's question couldn't be dropped (%s), so it isn't asked",
                    type(e).__name__)
        return None
    print(prompt, end="", file=sys.stderr, flush=True)
    threading.Thread(target=read, name="coreforged-terminal-yes", daemon=True).start()
    try:
        return await asyncio.wait_for(line, wait)
    except (TimeoutError, asyncio.TimeoutError):  # Python 3.10's wait_for raises asyncio's own
        return None


def _the_person_at_the_terminal(gateway_module):
    """The question `call` asks the person at its terminal, as the ``ask`` of the gateway's dock_for_the_terminal: one
    line (DOCK_PROMPT, naming the product by its name in the product table, nothing else) and one line read back, for
    a little longer than the gateway waits (_TERMINAL_MARGIN_S). Its answer is None, their yes, for y or yes in any
    case, and covers this one dock; no_answer when no line comes in time, or none can be asked for (_ask_the_terminal);
    and declined for anything else, the end of input included. Nothing it answers gives the standing yes."""

    async def ask(plugin_name: str, *passthrough: str) -> str | None:
        product = gateway_module._product_name(plugin_name)
        from coreforged_mcp.cfmcp_passthrough import value_looks_like_a_key
        keys = [name for name in passthrough if _looks_like_a_key(name) or value_looks_like_a_key(os.environ.get(name))]
        if not passthrough:
            prompt = DOCK_PROMPT.format(product=product)
        elif keys:
            prompt = DOCK_PROMPT_PASSING_KEYS.format(product=product, names=", ".join(passthrough), keys=", ".join(keys))
        else:
            prompt = DOCK_PROMPT_PASSING.format(product=product, names=", ".join(passthrough))
        said = await _ask_the_terminal(prompt, gateway_module._CONSENT_TIMEOUT_S + _TERMINAL_MARGIN_S)
        if said is None:
            return "no_answer"
        return None if said.strip().lower() in ("y", "yes") else "declined"

    return ask


async def _list_all(session) -> list:
    tools, cursor = [], None
    while True:
        page = await session.list_tools(cursor) if cursor else await session.list_tools()
        tools.extend(page.tools)
        cursor = page.nextCursor
        if not cursor:
            return tools


def _summary(description: str | None) -> str:
    """A description's first paragraph on one line: a docstring wraps its first sentence over several lines."""
    first = next((p for p in re.split(r"\n\s*\n", (description or "").strip()) if p.strip()), "")
    return " ".join(first.split())


def _mcp_only(tool) -> bool:
    """Whether a tool, as a client lists it, carries the mark of one that starts another program with a key."""
    return bool((getattr(tool, "meta", None) or {}).get(STARTS_A_PROGRAM_WITH_A_KEY))


def tool_line(tool) -> str:
    """One line for a tool: its name, its arguments (a trailing ? marks an optional one) and its description's first
    paragraph. A tool that runs only on the MCP route says so."""
    schema = tool.inputSchema or {}
    required = set(schema.get("required") or [])
    arguments = ", ".join(name if name in required else name + "?" for name in (schema.get("properties") or {}))
    mark = MCP_ONLY_MARK + "  " if _mcp_only(tool) else ""
    return f"{tool.name}({arguments})  {mark}{_summary(tool.description)}".rstrip()


def list_tool_lines(server) -> list[str]:
    """The lines `coreforged-mcp tools` prints, by tool name."""
    tools = _run_in_session(server, _list_all)
    return [tool_line(tool) for tool in sorted(tools, key=lambda tool: tool.name)]


def parse_arguments(text: str | None) -> dict:
    """The tool's arguments from the command line's one JSON object (none given means no arguments). A refusal says where
    the JSON went wrong, or that its double quotes were taken out, and never repeats any of it, because an argument can
    be a value."""
    if text is None or not text.strip():
        return {}
    try:
        arguments = json.loads(text)
    except (ValueError, RecursionError) as e:
        # An object with no quote of either kind left in it is one whose double quotes the shell took out. Single quotes
        # were typed, so they get the line and column like any other mistake.
        if text.startswith("{") and '"' not in text and "'" not in text:
            raise Refused(QUOTES_STRIPPED) from None
        raise Refused(BAD_JSON.format(line=getattr(e, "lineno", 1), column=getattr(e, "colno", 1))) from None
    if not isinstance(arguments, dict):
        raise Refused(NOT_AN_OBJECT)
    return arguments


def execute(server, name: str, arguments: dict) -> tuple[str, bool]:
    """Run tool ``name`` on ``server`` as a client would, and return (the text it comes back with, whether it is an
    error). Raises Refused for a tool that isn't docked and for one that runs only on the MCP route."""

    async def work(session):
        docked = {tool.name: tool for tool in await _list_all(session)}
        if name not in docked:
            return "unknown", None
        if _mcp_only(docked[name]):
            return "mcp_only", None
        return "ran", await session.call_tool(name, arguments)

    outcome, result = _run_in_session(server, work)
    if outcome == "unknown":
        raise Refused(UNKNOWN_TOOL.format(name=name))
    if outcome == "mcp_only":
        raise Refused(MCP_ONLY_REFUSED.format(name=name))
    return _text(result.content), bool(result.isError)


def _listed_tools(manifest: dict) -> list:
    """The tools a product's plugin.json lists, under "structure", as Paid Media's does. Digital Analytics Manager's
    lists none, so its plugin.json can't say which tool is its."""
    structure = manifest.get("structure")
    tools = structure.get("tools") if isinstance(structure, dict) else None
    return tools if isinstance(tools, list) else []


def _lists_tool(manifest: dict, tool: str) -> bool:
    """Whether a product's plugin.json lists ``tool`` among its tools."""
    return tool in _listed_tools(manifest)


def dock_ready(project: Project, tool: str | None = None) -> list[str]:
    """Dock what a run needs, as an agent on the MCP route docks it: before `tools`, each product ready to dock (the
    gateway's ready_to_dock, which coreforged_status gives: claimed here, installed as the buyer's own copy, not
    proxied, not docked), and before `call <tool>`, when the gateway hasn't got that tool, the first of those whose
    plugin.json names it, or, when none does, each of those whose plugin.json lists no tools at all, which can't say
    which tool is its (Digital Analytics Manager's). A product that lists its tools and not this one stays undocked,
    and so does one that isn't ready: their tools are absent. Each run starts a gateway of its own, which with no
    loadout docks the KeyRing alone, so without this no product's tool is there.

    Each docks through the gateway's own way for the terminal (dock_for_the_terminal), with coreforged_dock's gate and
    steps, so only on the user's yes: their standing yes, or, for `call` with a person at the terminal (_at_a_terminal),
    a y to the question this process asks there (_the_person_at_the_terminal). `tools` never asks. Returns the products
    left undocked for want of that yes (needs_your_yes), by plugin name, in the order they were tried."""
    gateway_module = project.gateway_module
    if tool is not None and project.server._tool_manager.get_tool(tool) is not None:
        return []
    registry = gateway_module._discover_plugins()
    ready = gateway_module._ready_to_dock(registry)
    if tool is not None:
        named = [name for name in ready if _lists_tool(registry[name], tool)][:1]
        ready = named or [name for name in ready if not _listed_tools(registry[name])]
    waiting = []
    if ready:
        ask = _the_person_at_the_terminal(gateway_module) if tool is not None and _at_a_terminal() else None

        async def dock_each():
            for name in ready:
                answer = await gateway_module.dock_for_the_terminal(name, ask)
                if answer.get("code") == "needs_your_yes":
                    waiting.append(name)
                elif answer.get("code") == "turned_off":  # the person at the terminal is told why nothing docked
                    print(TURNED_OFF_LINE.format(product=gateway_module._product_name(name)), file=sys.stderr)

        asyncio.run(dock_each())
    return waiting


# --- The two commands --------------------------------------------------------------------------------------------

def run_tools() -> int:
    """`coreforged-mcp tools`: the tools the project's entry docks, one line each, and on stderr a line for each product
    ready to dock that waits for the user's yes (it never asks). Returns the exit status."""
    try:
        project = open_project()
        print(project.summary(), file=sys.stderr)
        for line in project.not_installed():
            print(line, file=sys.stderr)
        for name in dock_ready(project):
            print(NEEDS_YOUR_YES_TOOLS.format(product=project.gateway_module._product_name(name)), file=sys.stderr)
        for line in list_tool_lines(project.server):
            print(line)
    except Refused as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


def run_call(tool: str, arguments_text: str | None) -> int:
    """`coreforged-mcp call <tool> '<json>'`: run one tool as the MCP route would and print the result: to stdout when
    the tool succeeded, to stderr (with exit status 1) when it came back as an error. When the tool isn't there because
    the user's yes is missing, a line naming each product that waits for it, and exit status 1. Returns the exit
    status."""
    try:
        arguments = parse_arguments(arguments_text)
        project = open_project()
        print(project.summary(), file=sys.stderr)
        for line in project.not_installed():
            print(line, file=sys.stderr)
        waiting = dock_ready(project, tool)
        if waiting and project.server._tool_manager.get_tool(tool) is None:
            for name in waiting:
                print("error: " + NEEDS_YOUR_YES_CALL.format(product=project.gateway_module._product_name(name),
                                                             name=tool), file=sys.stderr)
            return 1
        text, is_error = execute(project.server, tool, arguments)
    except Refused as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(text, file=sys.stderr if is_error else sys.stdout)
    return 1 if is_error else 0


# The kits whose steps the terminal has always named by a shorter name than the product table's. Any other kit it serves is
# named as the table names it. The kits it serves are the table's kits whose journey declares GATES (cfmcp_gate.gate_kits).
_SHORT_NAMES = {"digital-analytics": "Digital Analytics", "paid-media": "Paid Media"}


def _gate_kit(product: str):
    """The (Product, journey module) pair the terminal serves under ``product`` (a plugin's name or its principal), or None."""
    from coreforged_mcp.cfmcp_gate import gate_kit
    return gate_kit(product)


def _display_name(product: str) -> str:
    """How the terminal names a product to the buyer: the shorter name above, else the product table's, else as typed."""
    kit = _gate_kit(product)
    return product if kit is None else _SHORT_NAMES.get(kit[0].plugin, kit[0].name)


def _served_names() -> str:
    """What follows an unknown product's name: the kits the terminal serves, each by the name it answers to (its principal,
    such as dam or pmm), or that there are none."""
    from coreforged_mcp.cfmcp_gate import gate_kits
    names = [repr(product.principal or product.plugin) for product, _journey in gate_kits()]
    if not names:
        return "None of your products has steps to answer."
    return "Use " + (", ".join(names[:-1]) + " or " if len(names) > 1 else "") + names[-1] + "."


def _early_sign_off(product: str, gate_name: str) -> str | None:
    """The words for a sign-off typed before the work it waits on is done, or None when this answer can count. The check and
    the words are the welcome page's own (cfmcp_welcome_page._early_sign_off), so the terminal and the page never judge a yes
    differently. A journey that can't say what is left raises, and the caller records nothing."""
    kit = _gate_kit(product)
    if kit is None:
        return None
    from coreforged_mcp.cfmcp_welcome_page import _early_sign_off as page_says
    return page_says(kit[0].plugin, gate_name)


def _came_early(product: str, gate_name: str) -> bool:
    """True when the answer just typed can't count yet, after printing why: the page's words for a sign-off typed before the
    work it waits on is done (_early_sign_off), or the usual failure line for a journey that can't say what is left. The caller
    returns 1 and records nothing. False when the answer can count. A way with a pause asks this at each of its two prompts,
    since the work can reopen between the owner's two answers."""
    try:
        early = _early_sign_off(product, gate_name)
    except Exception as e:  # the journey can't say what is left, so nothing counts and this never says it does
        print(f"\nThat didn't work: {getattr(e, 'strerror', None) or str(e) or 'unknown error'}")
        return True
    if early is None:
        return False
    print(f"\n{early}")
    return True


def _seed_shape_check(journey):
    """The shape checks an AI's proposal passes (its server's _ledger_checked), loaded from the folder the product's journey is in: an email address, an IP address, an ID or a key is refused. None when they can't be
    loaded, and then nothing is imported."""
    import importlib.util
    folder = os.path.dirname(os.path.abspath(journey.__file__))
    server_file = os.path.join(folder, "server.py")
    if not os.path.isfile(server_file):
        return None
    if folder not in sys.path:
        sys.path.insert(0, folder)
    try:
        spec = importlib.util.spec_from_file_location("_coreforged_seed_import_checks", server_file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception:
        return None
    return getattr(module, "_ledger_checked", None)


def _typed_count(name: str, count: int) -> bool:
    """The question an import asks before it writes anything, the way a gate asks for its answer: the file's name and how many seeds it holds, and the owner types that number to go ahead. Any other answer, and no
    answer, imports nothing. The caller has checked that someone is at a terminal (_at_a_terminal), and the answer is as good as that check. What was typed
    before the question shows is dropped first (_dropped_before_asking), so only a count typed for it answers it; when that can't be done, nothing is asked."""
    shown = f"{name} holds {count} seed{'' if count == 1 else 's'}. Each would go into DAM's ledger as a proposal, and none counts for anything until you say yes to it on its own card."
    print(shown)
    not_dropped = _dropped_before_asking()  # a count typed before the question shows can't answer it
    if not_dropped:
        print(f"Error: {not_dropped}. Nothing was imported.", file=sys.stderr)
        return False
    try:
        typed = ask_at_the_console(f"Type {count} to import {'it' if count == 1 else 'them'}, or anything else to import nothing: ", context=shown)
    except EOFError:  # no answer can be had
        print("No answer came, so nothing was imported.")
        return False
    if str(typed).strip() != str(count):
        print(f"That wasn't {count}, so nothing was imported.")
        return False
    return True


def run_import_seeds(product: str, seed_file: str, property_id: str | None = None) -> int:
    """`coreforged-mcp import-seeds <product> <file> [property]`: the owner puts a seed file's entries in the product's ledger as proposals, each waiting for their own yes (coreforged-mcp gate <product> ledger).
    Only behind _at_a_terminal(), as a gate is: an AI's shell can't run it, and no tool can, so the entries are the owner's to bring in. Before it writes anything it shows the file's name and its seed count and waits for the owner to type that count (_typed_count): any other answer, or none,
    imports nothing. Returns 0 when it imported, 1 otherwise."""
    if not _at_a_terminal():
        print("Importing seeds is yours to do. Open your own terminal or PowerShell and run the same command there.", file=sys.stderr)
        return 1
    kit = _gate_kit(product)
    importer = getattr(kit[1], "import_seed_file", None) if kit is not None else None
    if not callable(importer):
        print(f"error: {_display_name(product)} has no seed import.", file=sys.stderr)
        return 1
    check = _seed_shape_check(kit[1])
    if check is None:
        print("error: the checks that keep an email address, an ID or a key out of the ledger couldn't be loaded, so nothing was imported.", file=sys.stderr)
        return 1
    try:
        result = importer(seed_file, property_id, check=check, confirm=_typed_count)
    except (ValueError, OSError) as e:  # a refused file or seed says what is wrong, in words
        print(f"error: {e}", file=sys.stderr)
        return 1
    if result.get("declined"):  # _typed_count has said why
        return 1
    proposed = result["proposed"]
    print(imported_line(result))
    if proposed:
        print(f"Each waits for your own yes, one card at a time: coreforged-mcp gate {product} ledger")
    return 0


def imported_line(result: dict) -> str:
    """What an import says it did, as the terminal and the menu both say it: how many entries went in as proposals, from which file, for which property, and how many were already there and left alone."""
    proposed, skipped = result["proposed"], result["skipped"]
    return f"Imported {len(proposed)} entries from {result['file']} as proposals for property {result['property']}." + (f" {len(skipped)} already there, left alone." if skipped else "")


def run_gate(product: str, gate_name: str, path_name: str) -> int:
    """`coreforged-mcp gate <product> <gate> [path]`: the buyer answers a step at the terminal.

    Only runs behind _at_a_terminal(), which stops a run with no person at a real terminal (an AI's shell, a pipe, a test runner)
    and not code that runs as the owner. The buyer types their answer; the gate reads it loosely
    and prints the verdict. A kit's sign-off typed before the work it waits on is done is answered as the page answers it
    (_early_sign_off): said so, and recorded nowhere. Returns 0 on pass, 1 otherwise."""
    if not _at_a_terminal():
        print("This step is yours to answer. Open your own terminal or PowerShell "
              "and run the same command there.", file=sys.stderr)
        return 1

    from coreforged_mcp.cfmcp_gate import gate_wait, read_answer, resolve_gate_path

    display = _display_name(product)

    try:
        gates = _load_product_gates(product)
    except (ImportError, AttributeError, KeyError) as e:
        # A KeyError's str is its message in quotes; the buyer reads the message as it was written.
        print(f"error: {e.args[0] if isinstance(e, KeyError) and e.args else e}", file=sys.stderr)
        return 1

    from coreforged_mcp.cfmcp_gate import REOPENED
    if gate_name == REOPENED:
        return _confirm_at_terminal(product, gates)

    questions = _load_product_questions(product)  # discovery's questions answer here as gates do
    if gate_name not in gates and gate_name not in questions:
        asked = f" Its questions are: {', '.join(questions)}." if questions else ""
        print(f'{display} has no step called "{gate_name}". '
              f"Its steps are: {', '.join(gates)}.{asked}",
              file=sys.stderr)
        return 1

    gate = gates[gate_name] if gate_name in gates else questions[gate_name]
    if gate.idle:  # nothing to ask now: said as it is, and no "Your answer:" follows it. A records failure is said as a failure.
        print(gate.idle, file=sys.stderr if gate.idle_failed else sys.stdout)
        return 1 if gate.idle_failed else 0
    if gate.overview is not None:  # what else is waiting beside this question, listed before it is asked
        try:
            listed = gate.overview()
        except Exception:
            listed = ""
        if listed:
            print(f"\n{listed}")

    journey_state = _read_product_journey(product)
    from coreforged_mcp.cfmcp_gate import waiting_on_question
    waiting = waiting_on_question(gate, journey_state)
    if waiting is not None:
        # Its way follows an answer not given yet, so it asks for that, whatever way is named: no way passes the gate
        # before the answer is recorded.
        print(f"\n  {waiting['assumption']}\n")
        print(f"This step waits on your answer to that question. To answer it here, run: "
              f"coreforged-mcp gate {product} {waiting['asking'][0]}")
        return 1
    if not path_name or (path_name == "default" and "default" not in gate.paths):
        # cmd_gate names the way "default" when the buyer names none; the journey picks it then
        path_name = resolve_gate_path(gate, journey_state)

    if path_name not in gate.paths:
        print(f'Step "{gate_name}" has no way called "{path_name}". '
              f"Its ways are: {', '.join(gate.paths)}.",
              file=sys.stderr)
        return 1

    check = gate.paths[path_name]

    if "tty" not in check.sources:
        print(f'Step "{gate_name}" doesn\'t take a typed answer on this path. '
              f"It resolves from a product check directly from the product working, not your words in the terminal.",
              file=sys.stderr)
        return 1

    journey_state = _read_product_journey(product)
    result = gate_wait(gate, path_name, journey_state)
    words = None  # what the buyer typed at the prompt, kept beside the verdict in their journey file only

    if result["waiting"]:
        import asyncio
        _GATE_TERMINAL_WAIT_S = 300.0
        from coreforged_mcp.cfmcp_gate import (FAILS_ON_DRAFT, asked_as, pause_passed, pause_pending, read_pause, typed_ua,
                                               unclear_line)
        paused = not gate.question and pause_pending(gate, path_name, journey_state)  # its first prompt first (5c)
        first = check.pause if paused else asked_as(check)
        prompt = f"\n  {first}\n\n  Your answer: "  # the question's own words, no remembered line
        answer = asyncio.run(_ask_the_terminal(prompt, _GATE_TERMINAL_WAIT_S))
        if answer is not None:
            answer = answer.strip()
        if answer and _came_early(product, gate_name):  # a sign-off typed before the work it waits on is done: said so as the
            return 1                                    # page says it, and kept nowhere
        if answer and not gate.question and typed_ua(check, answer):  # the one failure typed words decide
            result = {"verdict": "error", "assumption": FAILS_ON_DRAFT["ua_id"], "source": "tty", "waiting": False}
            words, answer = answer, None
        if answer and paused:  # yes asks the way's own prompt next, a number is the count, and no is not yet
            reading = read_pause(answer)
            if reading == "yes" and _get_product_journey_path(product):  # a yes ends the pause; a number is the count
                pause_passed(_get_product_journey_path(product), gate, "tty")
            if reading == "yes":
                answer = asyncio.run(_ask_the_terminal(f"\n  {asked_as(check)}\n\n  Your answer: ",
                                                       _GATE_TERMINAL_WAIT_S))
                answer = answer.strip() if answer is not None else None
                if answer and _came_early(product, gate_name):  # the work may have reopened since the first yes: checked again
                    return 1
            elif reading in ("no", "unclear"):
                if reading == "no":
                    print(f"\n{check.pause_help}")  # the help line, then the not-yet line below
                result = {"verdict": "not_yet" if reading == "no" else "unclear", "source": "tty", "waiting": False,
                          "assumption": check.pause_help if reading == "no" else (check.pause_again or check.pause)}
                answer = None
        if answer and gate.question:  # a discovery question: its choice or its yes or no
            from coreforged_mcp.cfmcp_gate import question_reply, read_question
            verdict, value = read_question(gate, answer)
            result = {"verdict": verdict, "assumption": question_reply(gate, verdict, value), "source": "tty",
                      "waiting": False, "value": value}
        elif answer:
            verdict, assumption = read_answer(answer, check.expects)
            assumption = unclear_line(check, verdict, assumption)  # the way's own line
            result = {"verdict": verdict, "assumption": assumption, "source": "tty", "waiting": False}
            words = answer

    if result["verdict"] in ("pass", "refuse", "error"):
        from coreforged_mcp.cfmcp_gate import _record
        journey_path = _get_product_journey_path(product)
        if journey_path:  # a step's verdict under gate_verdicts, or a question's answer in the buyer's store
            _record(journey_path, gate, result["verdict"], result.get("source"), words=words,
                    value=result.get("value"), path=path_name)

    verdict = result["verdict"]
    assumption = result.get("assumption", "")

    if verdict == "pass":
        if assumption:
            print(f"\n{assumption}")
        print('That counts. Now go back to your AI chat and say "carry on".')
    elif verdict == "not_yet":
        print("\nNot yet. Run this again when it's ready.")
    elif verdict == "refuse":
        print("\nGot it. We'll take another way.")
    elif verdict == "error":
        reason = assumption or "unknown error"
        print(f"\nThat didn't work: {reason}")
    elif verdict == "unclear":
        print(f"\n{assumption}")
    else:
        print(f"\n{assumption}")

    return 0 if verdict == "pass" else 1


def _confirm_at_terminal(product: str, gates: dict) -> int:
    """`coreforged-mcp gate <product> reopened`: one confirm for all, typed at the buyer's
    own terminal. It asks the confirm's question, and a yes counts every human step the journey finished before the reopen rule shipped.
    Its other lines are run_gate's. Returns 0 on pass, 1 otherwise."""
    import asyncio
    from coreforged_mcp.cfmcp_gate import (
        NOTHING_TO_CONFIRM_DRAFT, confirm_check, confirm_reopened, reopen_on_read, reopened_waiting,
    )
    journey_path = _get_product_journey_path(product)
    covered = reopened_waiting(reopen_on_read(journey_path, gates)) if journey_path else []
    if not covered:
        print(NOTHING_TO_CONFIRM_DRAFT)
        return 1
    kit = _gate_kit(product)
    labels = getattr(kit[1], "STEP_LABELS", None) if kit is not None else None
    answer = asyncio.run(_ask_the_terminal(f"\n  {confirm_check(covered, labels).buyer_does}\n\n  Your answer: ", 300.0))
    answer = answer.strip() if answer else ""
    if not answer:
        print("\nNot yet. Run this again when it's ready.")
        return 1
    try:
        result = asyncio.run(confirm_reopened(None, journey_path, gates, labels, tty_answer=answer))
    except OSError as e:  # the passes didn't reach the disk, so nothing counts and this never says it does
        print(f"\nThat didn't work: {e.strerror or e}")
        return 1
    if result["verdict"] == "pass":
        print(f"\n{result['assumption']}")
        print('That counts. Now go back to your AI chat and say "carry on".')
        return 0
    if result["verdict"] == "refuse":
        print("\nGot it. Those steps stay waiting until you confirm them.")  # what the buyer hears when they refuse
    elif result["verdict"] == "not_yet":
        print("\nNot yet. Run this again when it's ready.")
    else:
        print(f"\n{result['assumption']}")
    return 1


def _load_product_gates(product: str) -> dict:
    """Load a product's GATES dict by its slug. The product is one the terminal serves, found where the buyer has it:
    docked, or installed in their home (this terminal is a process of its own, with nothing docked), or in the source
    tree (cfmcp_gate.gate_kit). A name no served kit answers to raises KeyError, naming the kits that do. A kit in the table whose
    installed copy gives no journey raises KeyError saying why: the copy didn't pass its check, or couldn't be loaded."""
    kit = _gate_kit(product)
    if kit is None:
        from coreforged_mcp.cfmcp_gate import refused_kit
        refused = refused_kit(product)
        if refused is not None:  # in the table, and its installed copy gave no journey: not an unknown product
            from coreforged_mcp.cfmcp_gate import copy_failed_its_check
            why = "didn't pass its check" if copy_failed_its_check(refused.plugin) else "couldn't be loaded"
            raise KeyError(f"The installed copy of {_SHORT_NAMES.get(refused.plugin, refused.name)} {why}, "
                           "so its steps can't be answered here.")
        raise KeyError(f"Unknown product {product!r}. {_served_names()}")
    return kit[1].GATES


def _load_product_questions(product: str) -> dict:
    """A product's discovery questions, found where its gates are; {} for a product, or an
    installed copy from before discovery questions existed, that declares none."""
    kit = _gate_kit(product)
    questions = getattr(kit[1], "QUESTIONS", None) if kit is not None else None
    return questions if isinstance(questions, dict) else {}


def _get_product_journey_path(product: str) -> str | None:
    """Return the path to a product's journey file, the one its own journey declares, or None for unknown products."""
    kit = _gate_kit(product)
    return kit[1].JOURNEY_PATH if kit is not None else None


def _read_product_journey(product: str) -> dict:
    """Read a product's journey state from disk."""
    from coreforged_mcp.cfmcp_gate import read_journey
    path = _get_product_journey_path(product)
    if path is None:
        return {}
    return read_journey(path)
