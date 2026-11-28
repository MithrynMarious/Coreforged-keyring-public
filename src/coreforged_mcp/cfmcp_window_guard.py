"""The one check every place that opens a window on the owner's desktop asks first (wb56, DAM-patch-v0.6).

A window opens for a person at their own account, and for nobody else. why_not() says no, and logs why, when:

  (a) A switch is set, at any value: COREFORGED_NO_BROWSER, the one switch every page honours, or the older
      CFMCP_NO_BROWSER or EOM's EOM_NO_BROWSER. It is the owner's word, and it holds everywhere, always.
  (b) The home folder this process works under is not the account's own. The account's own is what the system gives
      the user the process runs as (on Windows the shell's profile folder for the process's token, elsewhere the
      passwd entry's home), never an environment variable. A gateway started with a scratch or test home opens
      nothing, whatever its environment says.
  (c) A test run is in this process and no belt is: PYTEST_CURRENT_TEST is set, or pytest is among the modules.

Why (b): on 2026-11-27 a test started a gateway child with a rebuilt environment, so with no switch in it, and a
pytest temp home. The child opened DAM's progress page in a real browser. Chrome wasn't running, so Chrome itself
started under that home, and it stayed the Magistrate's browser overnight: his downloads went to Temp and his
signed-in identities looked gone. A buyer's gateway runs under the account's own home with no switch, so for a buyer
none of this changes what opens.

A test session that has the belt is asked (a) and nothing else. The belt is tests/window_fixtures.py, and a real window
launch cannot happen under it: webbrowser has no browser registered, and an audit hook raises on os.startfile, on the
console the menu opens and on a Popen of a browser's launcher. So an opener may call its launcher, which a test has
replaced with a fake, and merged tests check each opener's launch path that way after deleting the switch. The guard
never tries to tell a fake from the real launcher. It asks the belt itself: it runs the audit event BELT_EVENT, and only
the belt's hook answers, by raising BeltPresent. A module of the belt's name that has no hook answers nothing, so it
counts for nothing, and a process with pytest and no belt is still asked (c) and (b).

One opener keeps an older rule (strict_modules): open_page has refused under a test run, by PYTEST_CURRENT_TEST or by
pytest in the page's own sys.modules, whatever its launcher, since the shared page. test_shared_progress_page and
test_w2_one_no_browser_switch pin that and clear it on purpose.

The openers keep their own launch calls (test_w2_one_no_browser_switch pins where webbrowser.open is called). This
module only decides. It starts nothing.
"""
from __future__ import annotations

import logging
import os
import sys

log = logging.getLogger("coreforged_mcp.window_guard")

SWITCH = "COREFORGED_NO_BROWSER"
SWITCHES = (SWITCH, "CFMCP_NO_BROWSER", "EOM_NO_BROWSER")
# What the guard asks the belt, and the name tests give the belt in the ``modules`` they pass to say it is loaded.
BELT_EVENT = "coreforged.window_guard.belt"
BELT_MODULE = "window_fixtures"


def _windows_profile() -> str | None:
    """The shell's Profile folder for this process's token (FOLDERID_Profile). It does not read USERPROFILE."""
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    profile_id = GUID(0x5E6C858F, 0x0E22, 0x4760, (ctypes.c_ubyte * 8)(0x9A, 0xFE, 0xEA, 0x33, 0x17, 0xB6, 0x71, 0x73))
    found = ctypes.c_void_p()
    ask = ctypes.windll.shell32.SHGetKnownFolderPath
    ask.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    ask.restype = ctypes.c_long
    status = ask(ctypes.byref(profile_id), 0, None, ctypes.byref(found))
    try:
        return ctypes.wstring_at(found.value) if status == 0 and found.value else None
    finally:
        if found.value:
            ctypes.windll.ole32.CoTaskMemFree(ctypes.c_void_p(found.value))


def real_profile() -> str | None:
    """The account's own home folder, as the system gives it to the user this process runs as; None when the system
    doesn't say. Never an environment variable: a scratch home is exactly what a variable can be made to say."""
    try:
        if os.name == "nt":
            return _windows_profile()
        import pwd
        return pwd.getpwuid(os.getuid()).pw_dir or None
    except Exception:  # no passwd entry, no shell API, no ctypes: "unknown", and unknown closes the window
        return None


def _same_folder(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)  # case, 8.3 names, junctions and symlinks all land on the one folder
    except OSError:
        return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _belt_in_force() -> bool:
    """Does a hook in this process answer for the belt? Only the belt's audit hook raises BeltPresent for BELT_EVENT."""
    try:
        sys.audit(BELT_EVENT)
    except Exception as answer:
        return type(answer).__name__ == "BeltPresent"
    return False


def refusal(*, modules=None, strict_modules=None) -> str | None:
    """Why no window may open now, or None when one may. ``modules`` is for tests: the table to look in for the belt's
    name and for pytest, in place of asking the belt and reading sys.modules. With ``strict_modules`` given, a test run
    in it (PYTEST_CURRENT_TEST, or pytest among those modules) also closes the window: open_page's older rule, with the
    page's own view of sys.modules."""
    for name in SWITCHES:
        value = os.environ.get(name)
        if value:
            return f"{name} is 1" if value == "1" else f"{name} is set"
    if strict_modules is not None and (os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in strict_modules):
        return "a test run is in this process"
    if (BELT_MODULE in modules) if modules is not None else _belt_in_force():
        return None  # a test session: the belt makes a real launch impossible, so the opener may call its fake
    if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in (sys.modules if modules is None else modules):
        return "a test run is in this process"
    own = real_profile()
    if own is None:
        return "the system didn't say whose home folder this is"
    if not _same_folder(os.path.expanduser("~"), own):
        return "this process's home folder is not the account's own"
    return None


def why_not(opener: str, *, modules=None, strict_modules=None) -> str | None:
    """refusal(), with a log line that names ``opener`` and the reason when there is one. None: the opener may start its
    window. A reason: it starts nothing and says so in its own words."""
    reason = refusal(modules=modules, strict_modules=strict_modules)
    if reason:
        log.log(logging.INFO if reason.split(" ", 1)[0] in SWITCHES else logging.WARNING,
                "%s opens no window: %s", opener, reason)
    return reason
