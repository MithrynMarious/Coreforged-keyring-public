"""The person's yes for an agent's dock, given at a real terminal.

`coreforged-mcp dock <product>` gives a yes for one dock, `dock-allow <product> [--for <duration>]` a standing yes, for
good or until a time, and `dock-revoke <product>` ends one. Each shows what it will do, takes y/N at a real console,
and writes through cfmcp_docked's signed writer, which the running gateway reads at the agent's next dock. A yes for
one dock is kept for a short while (ONCE_FOR) and spent by the next dock.

The menu's Dock button and its switch don't write a yes: they open a terminal window on the person's desktop running
the matching command (open_terminal). The window's own prompt is the gate, so the request on its command line carries
no secret. With no desktop, or no terminal to open, the menu shows the command to run instead.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

ONCE_FOR = datetime.timedelta(minutes=10)
_DURATION = re.compile(r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")
_MAX_FOR = datetime.timedelta(days=366)
KINDS = ("dock", "dock-allow", "dock-revoke")
# A window the menu opened closes the moment its command ends, on Windows and on Linux, so it waits for Enter after
# its last line, whatever that line was (WAIT_FLAG). A person's own terminal never does.
WAIT_LINE = "Press Enter to close this window."
WAIT_FLAG = "--wait-for-enter"


# What a new yes says while standing yeses are held (cfmcp_docked.held_standing).
CHANGED_WHILE_WRITTEN = ("error: another program changed the standing yes while your change was being written, so it "
                         "wasn't signed and nothing in it counts. Its yeses are held now: review them with "
                         "`coreforged-mcp dock-keep` or `coreforged-mcp dock-clear`, then run this again.")
# What it says when the standing yes was changed or removed under the write, and nothing of it is held.
CHANGED_NOTHING_HELD = ("error: another program changed or removed the standing yes while your change was being "
                        "written, so it wasn't signed and nothing in it counts; no standing yes counts now. Run "
                        "this again.")
# What `dock` says when the buyer turned the product off, and what `dock-revoke` says of the held
# yeses it went over.
TURNED_OFF_FIRST = ("error: {name} ({plugin}) is turned off, and this command can't turn it on. Ask Claude to open your CoreForged menu "
                    "and turn it on there, then run this again if you still want it. Nothing was changed.")
REVOKED_HELD = ("CoreForged couldn't check the file that keeps your switches, so it cleared the held switches for "
                "{products}. Every product stays off until you ask Claude to open your CoreForged menu and turn it on there.")
HELD_FIRST = ("error: some standing yeses are held, and a new yes would replace them. Keep them with `coreforged-mcp "
              "dock-keep`, or clear them with `coreforged-mcp dock-clear`, then run this again. Nothing was changed.")


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def parse_duration(text) -> datetime.timedelta | None:
    """A time like 8h, 30m, 2d or 1h30m, more than none and at most a year; None for a time that isn't one."""
    match = _DURATION.fullmatch((text or "").strip().lower())
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    span = datetime.timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)
    return span if datetime.timedelta(0) < span <= _MAX_FOR else None


def product_name(plugin: str) -> str | None:
    """The buyer's name for the product whose plugin is ``plugin``, or None for a name that isn't a product's."""
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    return next((product.name for product in _PRODUCTS.values() if product.plugin == plugin), None)


def command_for(args: list[str]) -> str:
    return "coreforged-mcp " + " ".join(shlex.quote(arg) for arg in args)


def open_terminal(args: list[str]) -> dict:
    """Open a terminal window on the person's desktop running `coreforged-mcp <args>`: {"opened", "command"}, where
    command is what to run when no window opened. Nothing a test or a scratch run opens a window (cfmcp_window_guard).
    The
    window waits for Enter after its last line (WAIT_FLAG); the command shown is the one a person runs, which doesn't."""
    shown = command_for(args)
    from coreforged_mcp import cfmcp_window_guard
    if cfmcp_window_guard.why_not("open_terminal"):
        return {"opened": False, "command": shown}
    argv = [sys.executable, "-m", "coreforged_mcp.cfmcp_cli", *args, WAIT_FLAG]
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    try:
        if os.name == "nt":
            subprocess.Popen(argv, creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)
        elif sys.platform == "darwin":
            script = f"tell application \"Terminal\" to do script {json.dumps(shlex.join(argv))}"
            subprocess.Popen(["osascript", "-e", script], **quiet)
        else:
            term = next((shutil.which(t) for t in ("x-terminal-emulator", "gnome-terminal", "konsole", "xterm")
                         if shutil.which(t)), None)
            if term is None or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
                return {"opened": False, "command": shown}
            subprocess.Popen([term, "-e", *argv], **quiet)
    except OSError:
        return {"opened": False, "command": shown}
    return {"opened": True, "command": shown}


def _load_the_ledger() -> None:
    """The KeyRing docked in this process, whose ledger writes each yes's line before the yes is written."""
    from coreforged_mcp import cfmcp_gateway  # noqa: F401  (booting the gateway docks the KeyRing)


def wait_for_enter() -> None:
    """Hold a window the menu opened on its last line until the person presses Enter."""
    print(WAIT_LINE, flush=True)
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        pass


# Every line the window prints, its errors and WAIT_LINE are fixed buyer text.
def ask_and_write(kind: str, plugin: str, duration: str | None = None, *, at_a_terminal=None, read=None) -> int:
    """One of KINDS, for ``plugin``: shown, then written on y at a real console. Returns the exit status. ``read`` takes the question and
    gives the line; with none, the question is asked where the answer is read (cfmcp_terminal.ask_at_the_console)."""
    from coreforged_mcp import cfmcp_docked as docked
    from coreforged_mcp import cfmcp_terminal
    request = command_for([kind, plugin] + (["--for", duration] if duration else []))
    if not (at_a_terminal or cfmcp_terminal._at_a_terminal)():
        print(f"error: `{request}` needs a person at a real terminal, and this isn't one (piped input, an agent's "
              "shell or a test runner). Open PowerShell, cmd or macOS Terminal yourself and run it there. Nothing "
              "was changed.", file=sys.stderr)
        return 1
    name = product_name(plugin)
    if name is None:
        print(f"error: '{plugin}' isn't a product's name. Nothing was changed.", file=sys.stderr)
        return 1
    if kind == "dock":  # a yes for one dock never turns on what the buyer turned off; the menu's On does
        off, trouble = docked.read_off_kinds()
        if trouble is None and off.get(plugin) == "switch":
            print(TURNED_OFF_FIRST.format(name=name, plugin=plugin), file=sys.stderr)
            return 1
    until = None
    if kind == "dock":
        until = _now() + ONCE_FOR
        what = f"let an agent dock {name} once, within the next {int(ONCE_FOR.total_seconds() // 60)} minutes"
    elif kind == "dock-allow":
        span = parse_duration(duration) if duration is not None else None
        if duration is not None and span is None:
            print(f"error: --for takes a time like 8h, 30m or 2d, at most {_MAX_FOR.days} days, not '{duration}'. "
                  "Nothing was changed.", file=sys.stderr)
            return 1
        until = _now() + span if span else None
        what = (f"let an agent dock {name} whenever a task needs it, "
                + (f"until {until:%Y-%m-%d %H:%M} UTC" if until else "with no time limit"))
    else:
        what = f"turn {name} off. It stays off until you turn it on in your CoreForged menu"
    shown = f"This will {what} ({plugin}).\n"
    print(shown, end="")
    not_dropped = cfmcp_terminal._dropped_before_asking()
    if not_dropped:
        print(f"Error: {not_dropped}. Nothing was changed.", file=sys.stderr)
        return 1
    ask = read or (lambda question: cfmcp_terminal.ask_at_the_console(question, context=shown))
    if ask("Type y to agree, anything else to cancel: ").strip().lower() not in ("y", "yes"):
        print("Nothing was changed.")
        return 1
    _load_the_ledger()
    went_over = {}
    try:
        if kind == "dock-revoke":
            went_over = docked.held_standing()  # the held yeses the rewrite clears: they never counted, and the buyer is told
            docked.turn_off(plugin, by="terminal", over_held=True)  # the named product gets the buyer's own off whatever the file holds, so the watch undocks it
        else:
            docked.allow_at_a_terminal(plugin, once=kind == "dock",
                                       until=until.isoformat(timespec="seconds") if until else None)
    except (docked.StandingYesRefused, ValueError, OSError) as e:
        retired = docked.retired_words(e)  # the signature was retired before the error, so the yes no longer counts
        if retired and getattr(e, "code", None) != "changed":  # "changed" keeps its own lines, true after a retire
            print(f"error: {retired}.", file=sys.stderr)
            return 1
        if getattr(e, "code", None) == "held":
            print(HELD_FIRST, file=sys.stderr)
            return 1
        if getattr(e, "code", None) == "changed":
            print(CHANGED_WHILE_WRITTEN if docked.held_standing() else CHANGED_NOTHING_HELD, file=sys.stderr)
            return 1
        print(f"error: the yes wasn't written ({getattr(e, 'code', type(e).__name__)}). Nothing was changed.",
              file=sys.stderr)
        return 1
    print("Done." if kind == "dock-revoke" else "Done: the agent's next dock of it goes ahead.")
    if kind == "dock-revoke" and went_over:
        print(REVOKED_HELD.format(products=", ".join(product_name(held) or held for held in went_over)))
    return 0
