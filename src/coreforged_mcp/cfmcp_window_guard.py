"""The one check every place that opens a window on the owner's desktop asks first (wb56, DAM-patch-v0.6).

A window opens for a person at their own account, and for nobody else. why_not() says no, and logs why, when any of
these
holds:

  (a) A switch is set: COREFORGED_NO_BROWSER, the one switch every page honours, or the older CFMCP_NO_BROWSER or EOM's
      EOM_NO_BROWSER. It is the owner's word, and it holds whatever launcher the opener has.
  (b) The home folder this process works under is not the account's own. The account's own is what the system gives the
      user the process runs as (on Windows the shell's profile folder for the process's token, elsewhere the passwd
      entry's home), never an environment variable. A gateway started with a scratch or test home opens nothing,
      whatever its environment says.
  (c) A test run is in this process: pytest is imported, or PYTEST_CURRENT_TEST is set.

Why (b): on 2026-11-27 a test started a gateway child with a rebuilt environment, so with no switch in it, and a pytest
temp home. The child opened DAM's progress page in a real browser. Chrome wasn't running, so Chrome itself started under
that home, and it stayed the Magistrate's browser overnight: his downloads went to Temp and his signed-in identities
looked gone.

A buyer's gateway runs under the account's own home with no switch, so for a buyer none of this changes what opens.

(b) and (c) stand guard at the real launcher. A test that replaces what a window opens through, webbrowser.open,
subprocess.Popen (the browser's children start through it) or, for the default browser on Windows, os.startfile, has put
a fake in the way, and merged tests check each opener's launch path that way after deleting the switch, so (b) and (c)
leave a launch whose chain a test has replaced to its fakes. (a) never stands aside. One opener keeps an older rule
(strict_in_tests): open_page has refused under a test run whatever its launcher, since the shared page, and
test_shared_progress_page and test_w2_one_no_browser_switch pin that and clear it on purpose.

A stand-in that records a call and then calls through to the real launcher is the one thing no check here can see.
tests/window_fixtures.py sits under it: an audit hook that stops a real os.startfile and a real console launch.

The openers keep their own launch calls (test_w2_one_no_browser_switch pins where webbrowser.open is called). This
module
only decides. It starts nothing.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import webbrowser

log = logging.getLogger("coreforged_mcp.window_guard")

SWITCH = "COREFORGED_NO_BROWSER"
SWITCHES = (SWITCH, "CFMCP_NO_BROWSER", "EOM_NO_BROWSER")

# The launchers a window opens through, as the standard library names them: (__module__, __qualname__).
_STDLIB_LAUNCHERS = {("webbrowser", "open"), ("subprocess", "Popen"), ("nt", "startfile")}


def _browser_chain() -> tuple:
    """webbrowser.open, then what its first browser starts through. On Windows the default browser opens through
    ShellExecute (os.startfile) with no subprocess.Popen on the way, so a fake Popen there replaces nothing."""
    order = getattr(webbrowser, "_tryorder", None)
    if os.name == "nt" and (order is None or order[:1] == ["windows-default"]):
        return (webbrowser.open, os.startfile)
    return (webbrowser.open, subprocess.Popen)


# What each kind of window passes through on its way to the desktop, read when the opener asks, so a fake shows.
_CHAINS = {"browser": _browser_chain, "console": lambda: (subprocess.Popen,)}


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


def _is_standard(launcher) -> bool:
    """Is ``launcher`` the standard library's own webbrowser.open or subprocess.Popen, the ones that can open a
    window?"""
    return (getattr(launcher, "__module__", None), getattr(launcher, "__qualname__", None)) in _STDLIB_LAUNCHERS


def _launch_is_real(kind: str) -> bool:
    """Would a window really open if the opener went ahead: is every launcher on its way the standard library's own?"""
    return all(_is_standard(launcher) for launcher in _CHAINS[kind]())


def refusal(kind: str = "browser", *, modules=None, strict_in_tests: bool = False) -> str | None:
    """Why no window may open now, or None when one may. ``kind`` is "browser" (a page, through webbrowser.open) or
    "console" (a terminal, through subprocess.Popen). ``modules`` is where a test run shows (sys.modules): a page passes
    its own. ``strict_in_tests`` keeps (c) for a launch a test has replaced too (open_page's older rule)."""
    for name in SWITCHES:
        value = os.environ.get(name)
        if value:
            return f"{name} is 1" if value == "1" else f"{name} is set"
    if kind not in _CHAINS:
        return f"the guard doesn't know a {kind!r} window"
    in_a_test = bool(os.environ.get("PYTEST_CURRENT_TEST")) or "pytest" in (sys.modules if modules is None else modules)
    if in_a_test and strict_in_tests:
        return "a test run is in this process"
    if not _launch_is_real(kind):
        return None  # a fake stands where the window would open: (b) and (c) have nothing real to guard
    if in_a_test:
        return "a test run is in this process"
    own = real_profile()
    if own is None:
        return "the system didn't say whose home folder this is"
    if not _same_folder(os.path.expanduser("~"), own):
        return "this process's home folder is not the account's own"
    return None


def why_not(opener: str, kind: str = "browser", *, modules=None, strict_in_tests: bool = False) -> str | None:
    """refusal(), with a log line that names ``opener`` and the reason when there is one. None: the opener may start its
    window. A reason: it starts nothing and says so in its own words."""
    reason = refusal(kind, modules=modules, strict_in_tests=strict_in_tests)
    if reason:
        log.log(logging.INFO if reason.split(" ", 1)[0] in SWITCHES else logging.WARNING,
                "%s opens no window: %s", opener, reason)
    return reason
