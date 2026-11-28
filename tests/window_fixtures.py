"""A belt under cfmcp_window_guard (wb56, DAM-patch-v0.6): no test reaches a real window launch, whatever it replaced.

cfmcp_window_guard stands aside for a launcher a test replaced, so a stand-in that records a call and then calls
through to the real launcher is outside what any check in src can see.
This audit hook sits where the real launch happens:

- the real os.startfile, which webbrowser's windows-default browser opens a page through, and
- a real Popen of the console the menu opens for a person, whose command line ends with --wait-for-enter.

Each raises PermissionError and is recorded in ATTEMPTS, and conftest.py fails the test that reached one, by name. A
stand-in raises no audit event, so a test that only replaces a launcher is never touched. The hook is installed as this
module is imported, as home_fixtures' is: conftest.py imports it before any test module is collected. It covers this
process only; a child a test starts is covered by the switch it is handed and by the guard's home check.
"""
import sys

ATTEMPTS: list[tuple[str, str]] = []  # (audit event, what was launched), for each launch the hook stopped
# cfmcp_dock_request.WAIT_FLAG, which only the window the menu opens for a person carries (a test checks the two agree).
CONSOLE_FLAG = "--wait-for-enter"


def _stop(event, args) -> None:
    if event.startswith("os.startfile"):  # "os.startfile" and, from Python 3.10, "os.startfile/2"
        launched = "os.startfile"
    elif event == "subprocess.Popen" and len(args) > 1 and CONSOLE_FLAG in repr(args[1]):
        launched = "a console that waits for Enter"
    else:
        return
    ATTEMPTS.append((event, launched))
    raise PermissionError(f"a test reached a real window launch ({event}): see cfmcp_window_guard")


sys.addaudithook(_stop)
