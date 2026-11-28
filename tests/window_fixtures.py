"""The belt (wb56, DAM-patch-v0.6): no test reaches a real window launch, whatever it replaced or calls through to.

cfmcp_window_guard asks (a) the switch, and in a process where this belt answers it asks nothing else: a real launch is
impossible here, so an opener may call its launcher, which a test has replaced with a fake. Where no belt answers it
asks (c) a test run and (b) the home folder. Four parts make a real launch impossible, installed as this module is
imported (conftest.py imports it before any test module is collected):

1. webbrowser has no browser registered (_tryorder = [], _browsers = {}). A call that reaches the real
   webbrowser.open finds none and answers False. A test that registers a browser of its own still can.
2. An audit hook raises RealWindowLaunch on a launch that would open a window for a person: os.startfile (which
   webbrowser's windows-default browser opens a page through), a Popen of the console the menu opens (its command
   line holds --wait-for-enter), and a Popen of a browser's launcher (msedge, chrome, firefox, xdg-open and the others
   in BROWSERS, with the programs the BROWSER variable names). The exception is a RuntimeError and not an OSError:
   webbrowser's controllers read an OSError as "no program for this address" and go on to the next browser.
3. The same hook answers the guard's question (BELT_EVENT) by raising BeltPresent, so the guard knows a belt is in the
   process by what it does and not by a module's name.
4. conftest.py's autouse fixture fails the test that reached a launch, by name (ATTEMPTS).

A fake raises no audit event, so a test that only replaces a launcher is never touched. The hook covers this process
only: a child a test starts is covered by the switch it is handed and by the guard's home check. It doesn't see a
program reached through a shell (cmd /c start ...), or a browser by a name that isn't in BROWSERS.
"""
import os
import sys
import webbrowser

ATTEMPTS: list[tuple[str, str]] = []  # (audit event, what was launched), for each launch the hook stopped
# cfmcp_window_guard.BELT_EVENT: what the guard asks, and only this hook answers (a test checks the two agree).
BELT_EVENT = "coreforged.window_guard.belt"
# cfmcp_dock_request.WAIT_FLAG, which only the window the menu opens for a person carries (a test checks the two agree).
CONSOLE_FLAG = "--wait-for-enter"
# The basenames, lower case and without .exe, of the programs that open a browser window.
STOCK_BROWSERS = frozenset({
    "msedge", "chrome", "chromium", "firefox", "brave", "opera", "iexplore", "safari", "open", "xdg-open",
    "sensible-browser", "x-www-browser", "gnome-open", "kfmclient", "www-browser", "google-chrome",
    "chromium-browser", "microsoft-edge", "microsoftedge", "gio", "gvfs-open", "kfm", "konqueror", "epiphany",
    "seamonkey", "mozilla", "iceweasel"})


class RealWindowLaunch(RuntimeError):
    """Not an OSError: webbrowser's controllers catch OSError and fall through to the next browser."""


class BeltPresent(Exception):
    """The belt's answer to the guard's question. Nothing else raises it."""


webbrowser._tryorder = []
webbrowser._browsers = {}


def _program_names(executable, argv) -> list[str]:
    """The names of the program a Popen starts: its executable, and the first word of its command line. On Windows
    subprocess has already joined the list into one string, which may quote the program."""
    firsts = []
    if executable:
        firsts.append(executable)
    if isinstance(argv, str):
        line = argv.lstrip()
        firsts.append(line[1:].split('"', 1)[0] if line.startswith('"') else (line.split(None, 1) or [""])[0])
    elif argv:
        firsts.append(argv[0])
    names = []
    for first in firsts:
        name = os.fsdecode(first).replace("\\", "/").rsplit("/", 1)[-1].lower()
        names.append(name[:-4] if name.endswith(".exe") else name)
    return names


def browsers_named_in(browser_variable: str) -> set[str]:
    """The programs the BROWSER variable names: its entries are separated by os.pathsep, and each is a command line
    (``name %s``, ``name --flag %s &``) whose first word is the program."""
    names = set()
    for entry in browser_variable.split(os.pathsep):
        if entry.strip():
            names.update(_program_names(None, entry))
    return names


BROWSERS = STOCK_BROWSERS | browsers_named_in(os.environ.get("BROWSER", ""))  # read once, as this module is imported


def _launch_of(event, args) -> str | None:
    """What a real window launch this audit event is, or None."""
    if event.startswith("os.startfile"):  # "os.startfile" and, from Python 3.10, "os.startfile/2"
        return "os.startfile"
    if event == "subprocess.Popen" and len(args) > 1:
        if CONSOLE_FLAG in repr(args[1]):
            return "a console that waits for Enter"
        for name in _program_names(args[0], args[1]):
            if name in BROWSERS:
                return f"a browser's launcher ({name})"
    return None


def _stop(event, args) -> None:
    if event == BELT_EVENT:
        raise BeltPresent
    try:
        launched = _launch_of(event, args)
    except Exception:  # odd arguments are none of the belt's business
        return
    if launched:
        ATTEMPTS.append((event, launched))
        raise RealWindowLaunch(f"a test reached a real window launch ({launched}): see cfmcp_window_guard")


sys.addaudithook(_stop)
