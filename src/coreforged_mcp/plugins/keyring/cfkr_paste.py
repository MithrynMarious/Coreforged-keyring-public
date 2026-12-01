"""A key pasted onto the KeyRing: what the person at the terminal sees, the clipboard, the check, the list.

`keyring add NAME --grant CALLER` takes the key from a paste: it asks for it, says how many characters landed and
how they end, and the clipboard route (`--from-clipboard`) reads the key from the clipboard and clears it once the key
is stored. Once a key is stored, a name that has a check here is tried at once with one call to its own service, so a
key that is wrong is found while the owner is still at the terminal.

Nothing here prints, logs or sends a value except the one call a check makes to the one host it is for. The count of
characters and the last four of a pasted key go to the screen of the terminal the person is at, and nowhere else: the
commands that print them need a real terminal, and none of what they print reaches an AI's reply. A check's refusal
says what Google said, with the key taken out of it.

The checks are a table (KEY_CHECKS): a name that gains an entry is checked the same way, with no change to the command.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

LAST = 4  # how many characters at the end of a pasted key the person is shown
LAST_FROM = 12  # a value shorter than this is shown no end at all: a short secret would show most of itself

PASTE_PROMPT = "Paste your key and press Enter (it won't show)"
PASTE_PROMPT_SHOWN = "Paste your key and press Enter (what you paste will be shown)"
EMPTY_PASTE = ("nothing was pasted (the prompt got an empty line), so nothing was stored. Copy the key, run the command "
               "again and paste it when it asks.")
EMPTY_CLIPBOARD = ("the clipboard holds no text, so nothing was stored. Copy the key, then run the command again; or run "
                   "it without --from-clipboard and paste the key at the prompt.")
CHECK_DAM_STATUS = "Then check that dam_status shows it as configured."
WINDOWS_HISTORY = ("Windows keeps its own copy in the clipboard history (Win+V) if you turned that on; clear it there "
                   "too.")


def _ellipsis() -> str:
    """The ellipsis the line uses, or three dots where the screen's encoding can't show it."""
    try:
        "…".encode(getattr(sys.stdout, "encoding", None) or "utf-8")
    except (UnicodeEncodeError, LookupError):
        return "..."
    return "…"


def trimmed(text) -> str:
    """A paste without the newline or the spaces around it: what a hidden prompt hands back after Enter, or what a copy
    from a web page carries at its ends."""
    return text.strip() if isinstance(text, str) else ""


def received(value: str) -> str:
    """What the person sees after a paste: how many characters landed and, when the key is long enough, how it ends.
    Only the last four are ever shown, and a short value shows none, so the line can't give away a short secret."""
    count = len(value)
    if count >= LAST_FROM:
        return f"Received {count} characters, ending {_ellipsis()}{value[-LAST:]}"
    return f"Received {count} characters."


# --- the clipboard -------------------------------------------------------------------------------

class Unreadable(Exception):
    """The clipboard can't be read or cleared here. The message says why, and never what the clipboard held."""


def _win_api():
    """(user32, kernel32): a seam, so the Windows route can run against stand-ins."""
    import ctypes
    return ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)


def _open_windows_clipboard(user32) -> None:
    from ctypes import wintypes
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    for _ in range(10):  # another program may hold the clipboard for a moment
        if user32.OpenClipboard(None):
            return
        time.sleep(0.05)
    raise Unreadable("another program has the clipboard open just now")


def _windows_read() -> str:
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = _win_api()
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    cf_unicodetext = 13
    _open_windows_clipboard(user32)
    try:
        if not user32.IsClipboardFormatAvailable(cf_unicodetext):
            return ""  # there is a clipboard, and it holds no text
        handle = user32.GetClipboardData(cf_unicodetext)
        if not handle:
            raise Unreadable("Windows would not hand over the clipboard's text")
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            raise Unreadable("Windows would not let the KeyRing read the clipboard's text")
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _windows_clear() -> None:
    from ctypes import wintypes
    user32, _kernel32 = _win_api()
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    _open_windows_clipboard(user32)
    try:
        if not user32.EmptyClipboard():
            raise Unreadable("Windows would not empty the clipboard")
    finally:
        user32.CloseClipboard()


def _run(command, data=None):
    try:
        return subprocess.run(command, input=data, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None


_READERS = {"darwin": [["pbpaste"]]}
_READERS_OTHER = [["wl-paste", "--no-newline"], ["xclip", "-selection", "clipboard", "-o"],
                  ["xsel", "--clipboard", "--output"]]
_CLEARERS = {"darwin": [(["pbcopy"], "")]}
_CLEARERS_OTHER = [(["wl-copy", "--clear"], None), (["xclip", "-selection", "clipboard"], ""),
                   (["xsel", "--clipboard", "--clear"], None)]


class SystemClipboard:
    """This computer's clipboard. A test puts its own object where `clipboard` is, so no test reads a real one."""

    def read(self) -> str:
        if sys.platform == "win32":
            return _windows_read()
        for command in _READERS.get(sys.platform, _READERS_OTHER):
            done = _run(command)
            if done is not None and done.returncode == 0:
                return done.stdout
        raise Unreadable("this computer has no clipboard tool the KeyRing can use (it tries pbpaste, wl-paste, xclip "
                         "and xsel)")

    def clear(self) -> None:
        if sys.platform == "win32":
            _windows_clear()
            return
        for command, data in _CLEARERS.get(sys.platform, _CLEARERS_OTHER):
            done = _run(command, data)
            if done is not None and done.returncode == 0:
                return
        raise Unreadable("this computer has no clipboard tool the KeyRing can use to clear it")


clipboard = SystemClipboard()


# --- the check ------------------------------------------------------------------------------------

WORKS, REFUSED, UNCHECKED = "works", "refused", "unchecked"
PAGESPEED_NAME = "cf-pagespeed-api-key"
PAGESPEED_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
_PAGE_TO_AUDIT = "https://example.com/"
_REASON_MAX = 240
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_KEY_SHAPE = re.compile(r"AIza[0-9A-Za-z_-]{20,}")
# A seam: a test installs the call a check makes. Left as None, a check makes its call through the KeyRing's own hardened
# opener (cfkr_safe_http), except under a test run, where nothing reaches Google unless the test installed its own.
urlopen = None


class CheckResult:
    """How a key fared when it was tried: its state (works, refused or unchecked) and the words the person reads. The
    words never hold the key."""
    __slots__ = ("state", "words")

    def __init__(self, state: str, words: str):
        self.state, self.words = state, words

    def __repr__(self) -> str:
        return f"CheckResult(state={self.state!r})"


def _scrubbed(text: str, value: str) -> str:
    """``text`` as one short line with the value taken out of it, wherever Google's words might have quoted it."""
    text = text or ""
    if value:
        text = text.replace(value, "[the value]")  # first, while the value is whole
    text = _KEY_SHAPE.sub("[a key]", text)  # then any key-shaped word, whether or not it is this one
    return _CONTROL.sub(" ", text).strip()[:_REASON_MAX]  # last, so no control character hides part of a key


def _googles_reason(error: urllib.error.HTTPError, value: str) -> str:
    try:
        body = json.loads(error.read(65536).decode("utf-8", errors="replace"))
        message = body["error"]["message"]
    except Exception:
        message = ""
    return _scrubbed(message, value) or f"HTTP {error.code}"


def _the_call():
    if urlopen is not None:
        return urlopen
    if "PYTEST_CURRENT_TEST" in os.environ:
        return None  # a test run never reaches Google on its own
    import cfkr_safe_http
    return cfkr_safe_http.safe_urlopen


def check_pagespeed(value: str) -> CheckResult:
    """One PageSpeed call with the key. Whatever the outcome, the key stays stored; this only says how it fared."""
    call = _the_call()
    if call is None:
        return CheckResult(UNCHECKED, "The key could not be checked just now (no call to PageSpeed was made). It is "
                                      "stored; the first scan that uses it shows whether it works.")
    query = urllib.parse.urlencode({"url": _PAGE_TO_AUDIT, "strategy": "mobile", "category": "performance",
                                    "key": value})
    request = urllib.request.Request(f"{PAGESPEED_URL}?{query}", method="GET", headers={
        "User-Agent": "CoreforgedMCP-KeyRing/0.1 (key-check)", "Accept": "application/json"})
    try:
        response = call(request, timeout=90)
        try:
            status = getattr(response, "status", None) or response.getcode()
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()
    except urllib.error.HTTPError as e:
        status, reason = e.code, _googles_reason(e, value)
        if status in (408, 429) or status >= 500:
            return CheckResult(UNCHECKED, f"The key could not be checked just now (PageSpeed answered HTTP {status}). It "
                                          "is stored; the first scan that uses it shows whether it works.")
        return CheckResult(REFUSED, f"PageSpeed refused this key: {reason} The key is stored anyway; to put a corrected "
                                    "one in its place, run the add again with --replace.")
    except (urllib.error.URLError, OSError, ValueError):
        return CheckResult(UNCHECKED, "The key could not be checked just now (no answer from PageSpeed; is this computer "
                                      "online?). It is stored; the first scan that uses it shows whether it works.")
    if status == 200:
        return CheckResult(WORKS, "Key works: PageSpeed answered.")
    return CheckResult(UNCHECKED, f"The key could not be checked just now (PageSpeed answered HTTP {status}). It is "
                                  "stored; the first scan that uses it shows whether it works.")


# A name that gains a check here is tried the same way when its key is added.
KEY_CHECKS = {PAGESPEED_NAME: check_pagespeed}


def run_check(name: str, value: str):
    """The check for ``name`` run on ``value``, or None when the name has none."""
    check = KEY_CHECKS.get(name)
    if check is None:
        return None
    try:
        return check(value)
    except Exception:  # a check never stops the add: the key is stored, and nothing it raised is quoted
        return CheckResult(UNCHECKED, "The key could not be checked just now. It is stored; the first scan that uses it "
                                      "shows whether it works.")


# --- the list ------------------------------------------------------------------------------------

def _plain(text) -> str:
    return _CONTROL.sub("?", str(text))


def listing_lines(rows: list) -> list:
    """The lines `keyring list` prints for ``rows`` (name, granted_to, added, expires): names, who may use each and the
    dates, never a value. An empty ring says so."""
    if not rows:
        return ["The KeyRing holds no keys yet.", "Add one with: coreforged-mcp keyring add NAME --grant CALLER"]
    width = max(len(_plain(r["name"])) for r in rows)
    lines = [f"The KeyRing holds {len(rows)} key{'s' if len(rows) != 1 else ''} (names, who may use each, and when it "
             "was added; never a value):"]
    for r in rows:
        who = ", ".join(_plain(g) for g in r["granted_to"]) or "nobody"
        when = f"added {_plain(r['added'])}" if r.get("added") else "date added not recorded"
        line = f"  {_plain(r['name']).ljust(width)}  granted to {who}  {when}"
        if r.get("expires"):
            line += f"  expires {_plain(r['expires'])}"
        lines.append(line)
    return lines
