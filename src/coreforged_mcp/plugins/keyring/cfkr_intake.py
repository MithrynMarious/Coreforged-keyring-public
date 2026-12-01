#!/usr/bin/env python3
"""Add a secret to the KeyRing and grant it to a caller.

The door for a machine's own key, such as a second machine's service-account key:

    python -m coreforged_mcp.plugins.keyring.intake add example-service-sa-key \\
        --from-file /path/to/key.json --grant teammate

A short value (a token, an account ID) is typed or pasted at a hidden prompt instead, in a
terminal the person opened themselves:

    python -m coreforged_mcp.plugins.keyring.intake add cf-gads-customer-id --prompt --grant pmm

An OAuth refresh token comes from a consent in the browser and goes straight to the ring;
nobody types it:

    python -m coreforged_mcp.plugins.keyring.intake oauth google-ads --grant pmm [--testing]

A secret leaves the ring only by name, on purpose: its value, its manifest entry and its grants
all go (cfkr_remove.py). Taking a key off lowers exposure, so unlike the two above it is never
refused for an out-of-date DAM:

    python -m coreforged_mcp.plugins.keyring.intake remove cf-gads-customer-id

A grant leaves one caller only by name too: `revoke-grant` takes one secret's grant from one caller, and the secret, its
manifest entry and every other grant stay as they were. Like `remove` it lowers exposure, so it is never refused for an
out-of-date DAM, and it takes back a grant `add` now refuses (one named after its own secret) as well as any other:

    python -m coreforged_mcp.plugins.keyring.intake revoke-grant cf-gads-customer-id --grant pmm

`add` refuses a value that is the secret's own name, and a grant to a caller of that name (`oauth` refuses the grant too):
a name pasted where the key or the caller belongs. Neither is stored, and no line it prints holds the value.

The value is encrypted into the store the keyring server reads (KEYRING_SECRET_STORE when
set, else ~/.coreforged/keyring). It is never printed, logged or echoed: the output names
only the secret, the store and the grant. The grant goes to the principal the launch name
maps to (caller_aliases.json), which is the one the server checks when it is launched with
COREFORGED_CALLER set to that name. Every add and replace writes a line, without the value,
to the checkout ledger. A name declared in adapters/ (the Google Ads names, and DAM's GA4,
Search Console and PageSpeed names) is checked against its declaration and bound to its host
before it is stored. While a copy of DAM from before it required the KeyRing is installed, both
commands refuse a name the ring doesn't hold, before anything else, and name the free DAM upgrade;
a name already on the ring can still be replaced (cfkr_intake_gate.py).

This file was intake.py before the cfkr_ prefix, and `-m coreforged_mcp.plugins.keyring.intake`
still runs it (cfkr_old_names.py).
"""
from __future__ import annotations

import argparse
import datetime
import getpass
import json
import os
import re
import sys
import warnings

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)

from cfkr_crypto import (  # noqa: E402
    StoreDecryptError, StoreVersionError, StoreWriteRefused, decrypt_store, not_written_message, update_store)
from cfkr_keyring_paths import principal_for, resolve_path, store_words, user_keyring_dir  # noqa: E402
import cfkr_intake_gate  # noqa: E402
import cfkr_remove  # noqa: E402
import cfkr_held_names as held_names  # noqa: E402
import cli_adapters  # noqa: E402
import cfkr_declarations as declarations  # noqa: E402
import cfkr_oauth_loopback as oauth_loopback  # noqa: E402
import cfkr_paste as keypaste  # noqa: E402

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_CALLER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@+-]{0,127}$")
_SERVICE = re.compile(r"^[a-z0-9_-]+$")
_MAX_BYTES = 64 * 1024
# 'default' is the principal a launch with no COREFORGED_CALLER runs as, and _default is
# what an unlisted caller falls back to, so a grant to either would hand the key to any
# process on the machine. keyring_run_cli never serves the admin principal.
_NOT_A_CALLER = {"default", "_default", "admin", "_admin"}
_OAUTH_PROVIDERS = ("google-ads",)
_OAUTH_TIMEOUT = (30, 1800)  # seconds a consent may take, least and most
_TESTING_REFRESH_DAYS = 7  # Google: a consent screen in Testing issues 7-day refresh tokens
_KEEP = object()

# What a person reads while a Google sign-in is set up, stopped or finished (the words go to the owner's sheet).
OAUTH_WHICH_ACCOUNT_DRAFT = (
    "This sign-in needs a Google account that already has access to your Google Ads accounts. If you use more than one "
    "Google account (one your AI assistant acts as, one for the business), choose the one that has that access.")
OAUTH_ASK_ACCOUNT_DRAFT = "Which Google account will you sign in with? Type its address, or press Enter to stop: "
OAUTH_SIGNING_IN_AS_DRAFT = "Signing in as {account}. Sign in with exactly that account, and no other."
OAUTH_THIS_COMPUTER_DRAFT = ("Finish the sign-in in the browser on THIS computer: Google sends its answer back to this "
                             "computer only.")
OAUTH_PASSKEY_DRAFT = ('If Google asks for a passkey or security key this computer does not have, choose "Try another '
                       'way".')
OAUTH_PASTE_DRAFT = ("If your browser is on another computer (a virtual machine's host, a remote desktop), sign in "
                     "there anyway. When its page says it can't be reached, copy the whole address from its address bar "
                     "and paste it here: nothing shows as you paste. Press Enter alone to give up.")
OAUTH_DONE_DRAFT = ("Sign-in finished: Google's answer reached the KeyRing, and the refresh token is stored. No secret "
                    "was shown.")
OAUTH_STOP_DRAFT = ("Stop here, and do not try again yet. If you were stuck at Google's sign-in (a passkey or security key it "
                    "asked for, a page that would not load, no answer at all), trying again can lock the account: "
                    "repeated failed Google sign-ins can lock a Google account for days. Tell your AI assistant what "
                    "happened and ask it to find out why. The next try needs its diagnosis: add --diagnosis \"what went "
                    "wrong and what is different now\".")
OAUTH_CANCELLED_DRAFT = ("You chose Cancel on Google's page, so nothing was stored and nothing is blocked. To start again, "
                         "run the same command and choose Allow.")
OAUTH_BLOCKED_DRAFT = ("The last {provider} sign-in did not finish ({why}; {when}), so nothing was started. Repeated "
                       "failed Google sign-ins can lock the account for days: find out why it failed first. Read what "
                       "it said, tell the owner in chat what you found, then run the same command again with "
                       "--diagnosis \"what went wrong and what is different now\".")
_CLIENT_SECRET_WHAT_DRAFT = "the OAuth client's secret (its page in Google Cloud Console)"
_ACCOUNT_SHAPE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}")  # looks like an address; nothing stricter
_ATTEMPTS_FILE = "oauth_attempts.json"


class IntakeError(Exception):
    """A refusal. Its message never carries the secret value."""


def _store_path() -> tuple[str, str]:
    """(the store the server reads today, where intake writes it)."""
    configured = os.environ.get("KEYRING_SECRET_STORE", "").strip()
    if configured:
        return configured, configured
    return (resolve_path(".secrets.json", _KEYRING_DIR),
            os.path.join(user_keyring_dir(), ".secrets.json"))


def _state_path(filename: str) -> tuple[str, str]:
    """(the copy the server reads today, the copy intake writes in the user keyring dir).
    Intake seeds from the first, so a bare-plugin layout keeps its entries when the user
    dir's copy takes over."""
    return resolve_path(filename, _KEYRING_DIR), os.path.join(user_keyring_dir(), filename)


def _read_value(path: str) -> str:
    try:
        size = os.path.getsize(path)
    except OSError:
        raise IntakeError(f"'{path}' is not a readable file.") from None
    if size > _MAX_BYTES:
        raise IntakeError(f"'{path}' is {size} bytes; a KeyRing secret is at most {_MAX_BYTES}.")
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise IntakeError(f"'{path}' is not UTF-8 text.") from None
    value = text.strip()
    if not value:
        raise IntakeError(f"'{path}' is empty.")
    return value


def _store_refusal(path: str, e: Exception) -> IntakeError:
    """The refusal for a store that exists but cannot be used. A store a newer KeyRing wrote needs
    the gateway updated, and is never reported as a lost key. Anything else names only the
    exception's type, never its text."""
    if isinstance(e, StoreVersionError):
        return IntakeError(f"the store at '{path}' cannot be used: {e}.")
    return IntakeError(f"the store at '{path}' could not be decrypted ({type(e).__name__}); "
                       "nothing was written. Its master key could not be loaded.")


def _load_store(path: str) -> dict:
    """The secrets in the store at ``path``. A store that exists but cannot be read is
    refused, never replaced: that would drop every key already on the ring."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        json.loads(raw)
    except (OSError, ValueError) as e:
        raise IntakeError(f"the store at '{path}' could not be read ({type(e).__name__}); "
                          "nothing was written.") from None
    try:
        data = decrypt_store(raw)
    except Exception as e:
        raise _store_refusal(path, e) from None
    if not isinstance(data, dict):
        raise IntakeError(f"the store at '{path}' is not a JSON object; nothing was written.")
    return data


def _write_store(path: str, changes: dict, remove=(), seed: str | None = None) -> dict:
    """Put ``changes`` into the store, remove the names in ``remove``, and change nothing else.
    crypto.update_store re-reads the store under its lock and applies only this, so a key another
    writer added meanwhile (the gateway and this command can run at once) is kept. A store that
    cannot be read, or that a newer KeyRing wrote, is refused and left as it is. ``seed`` is the
    store a bare-plugin layout starts from when ``path`` doesn't exist yet."""
    try:
        return update_store(path, changes, remove, seed=seed)
    except StoreWriteRefused as e:
        raise IntakeError(f"{e}.") from None
    except StoreDecryptError as e:
        raise _store_refusal(path, e) from None
    except OSError as e:
        # update_store retried a refused replace for two seconds (on Windows a program that has the store open
        # holds it) and gave up, or the folder can't be written. The old store is as it was. claim and consolidate
        # say the same, in the same words (cfkr_crypto.not_written_message).
        raise IntakeError(not_written_message(path, e)) from None


def _read_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise IntakeError(f"'{path}' could not be read ({type(e).__name__}); nothing was written.") from None
    if not isinstance(data, dict):
        raise IntakeError(f"'{path}' is not a JSON object; nothing was written.")
    return data


def _write_json(path: str, doc: dict) -> None:
    import cfkr_control_signing as control_signing
    try:
        control_signing.check_before_write(path)  # a control file edited on disk is refused, never blessed
    except control_signing.ControlFileRefused as e:
        raise IntakeError(str(e)) from None
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    data = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").replace("\n", os.linesep).encode("utf-8")
    with open(tmp, "wb") as f:  # the text file's bytes, and the only bytes signed
        f.write(data)
    os.replace(tmp, path)
    try:
        control_signing.record_write(path, data)  # the change a person just made reads back
    except control_signing.ControlFileRefused as e:
        raise IntakeError(str(e)) from None


def _cli_services_for(name: str) -> list[str]:
    return sorted(s for s, cfg in cli_adapters.load().adapters.items() if cfg["secret_name"] == name)


def _manifest_with(doc: dict, name: str, service: str, description: str | None,
                   declared=None, via: str = "intake", expires=_KEEP) -> dict:
    secrets = doc.setdefault("secrets", {})
    today = datetime.date.today().isoformat()
    if isinstance(secrets, list):
        old = next((e for e in secrets if isinstance(e, dict) and e.get("name") == name), None)
        entry = old if old is not None else {"name": name}
        if old is None:
            secrets.append(entry)
    elif isinstance(secrets, dict):
        entry = secrets.setdefault(name, {})
        if not isinstance(entry, dict):
            entry = secrets[name] = {}
    else:
        raise IntakeError("the manifest's 'secrets' entry is neither a map nor a list; nothing was written.")
    # Keep what the entry already says (hosts, custom, expires); record the intake.
    entry["service"] = service
    fallback = declared.label if declared is not None else f"{service} key (intake)"
    entry["description"] = description or entry.get("description") or fallback
    if declared is not None:
        # A declared name is bound by its declaration: its one host, and never the generic
        # caller-directed path, whatever an older entry says.
        entry["hosts"] = list(declared.hosts)
        entry.pop("custom", None)
    if expires is None:
        entry.pop("expires", None)
    elif expires is not _KEEP:
        entry["expires"] = expires
    entry.setdefault("added", today)
    entry["updated"] = today
    entry["via"] = via
    return doc


def _permissions_with(perms: dict, principal: str, name: str) -> dict:
    perms.setdefault("_default", [])
    grants = perms.get(principal)
    if not isinstance(grants, list):
        grants = []
    if name not in grants:
        grants.append(name)
    perms[principal] = grants
    return perms


def _intake_open(name: str) -> None:
    """Refuse a key the ring doesn't hold while an out-of-date DAM copy is installed. Replacing
    the value of a name already on the ring adds no key, so a token can be renewed
    and a key rotated meanwhile. It runs first, so nothing is read, typed or consented to before the
    refusal; the ring is read only when such a copy is installed."""
    refusal = cfkr_intake_gate.intake_refusal()
    if refusal and name not in _load_store(_store_path()[0]):
        raise IntakeError(f"{refusal} Nothing was read or stored.")


def _manifest_names(doc: dict) -> set:
    """The secret names a manifest lists: its 'secrets' entry is a map keyed by name, or a list of entries that each
    carry a 'name' (_manifest_with reads and writes either)."""
    secrets = doc.get("secrets")
    if isinstance(secrets, dict):
        return {name for name in secrets if isinstance(name, str)}
    if isinstance(secrets, list):
        return {e["name"] for e in secrets if isinstance(e, dict) and isinstance(e.get("name"), str)}
    return set()


def _names_on_the_ring() -> set:
    """Every secret name the ring holds: those in the store and those the manifest lists. Names only, never a value. A
    store or a manifest that can't be read is refused, as it is everywhere else in this file."""
    names = set(_load_store(_store_path()[0]))
    names |= _manifest_names(_read_json(_state_path("secret_manifest.json")[0]))
    return names


def _same_name(a, b) -> bool:
    """Whether ``a`` and ``b`` are one name: as written, or differing only in case or in the space around them."""
    return isinstance(a, str) and isinstance(b, str) and a.strip().casefold() == b.strip().casefold()


def _grant_principal(caller: str, secret: str | None = None) -> str:
    """The principal a grant to ``caller`` lands on, or IntakeError. ``secret`` is the secret the grant is for: a caller
    that is its own name, or the name of any secret on the ring (in the store or the manifest), is refused, given as
    that or mapped to it. A name pasted where the caller belongs would otherwise make a caller of a key's name, and
    the restart line that follows would name it."""
    if not _CALLER.match(caller):
        raise IntakeError(f"'{caller}' is not a caller name.")
    principal = principal_for(caller, _aliases_path())
    if caller.lower() in _NOT_A_CALLER or principal.lower() in _NOT_A_CALLER or principal == "*":
        raise IntakeError(f"'{caller}' is not a caller you can grant to: a key goes to a named "
                          "caller, which the gateway is launched as (COREFORGED_CALLER).")
    if secret is not None and _same_name(caller, secret):
        raise IntakeError(
            f"'{caller}' is the secret's own name, so it is not a caller you can grant to: a key goes to the named "
            "caller the gateway is launched as (COREFORGED_CALLER), not to the key's own name. Nothing was stored.")
    if secret is not None and _same_name(principal, secret):
        raise IntakeError(
            f"the launch name '{caller}' maps to '{principal}', which is the secret's own name, so it is not a caller "
            "you can grant to: a key goes to the named caller the gateway is launched as (COREFORGED_CALLER). Nothing "
            "was stored.")
    if secret is None:
        return principal
    names = _names_on_the_ring()  # the secret being added may be new, and its own name was refused above
    matched = next((name for name in names if _same_name(caller, name)), None)  # the ring's own spelling, for `remove`
    if matched is not None:
        raise IntakeError(
            f"'{caller}' is the name of a secret on the KeyRing, so it is not a caller you can grant to: a key goes to "
            "the named caller the gateway is launched as (COREFORGED_CALLER), not to a key's name. Launch the gateway "
            "as another caller and grant to that one, or remove that secret"
            f"{_command_in_brackets(matched)} and add it again under another name. Removing a secret "
            "deletes its value, so keep the key itself first. Nothing was stored.")
    matched = next((name for name in names if _same_name(principal, name)), None)
    if matched is not None:
        raise IntakeError(
            f"the launch name '{caller}' maps to '{principal}', which is the name of a secret on the KeyRing, so it is "
            "not a caller you can grant to: a key goes to the named caller the gateway is launched as "
            "(COREFORGED_CALLER). Launch the gateway as another caller and grant to that one, or remove that secret"
            f"{_command_in_brackets(matched)} and add it again under another name. Removing a secret "
            "deletes its value, so keep the key itself first. Nothing was stored.")
    return principal


def _refuse_the_name_as_the_key(name: str, value: str) -> None:
    """A value that is the secret's own name is a name pasted where the key belongs, and it would be stored as the key.
    It is refused without saying the value, which here is the name; nothing has been stored yet."""
    if _same_name(value, name):
        raise IntakeError(
            "the value you gave matches the secret's own name, so it is not a key. Copy the key itself, not its "
            "name, and run the command again. Nothing was stored.")


# --- Declared names (adapters/) --------------------------------------------------------------

def _google_ads():
    """adapters/cfkr_google_ads.py, loaded by its path under a name of its own, so another
    'adapters' package on sys.path can never stand in for the declarations. The loader is
    cfkr_declarations.py's, shared with the CLI adapter registry."""
    return declarations.google_ads()


def _declaration(name: str):
    """The declaration for ``name`` in any adapter (the Google Ads names, and DAM's GA4, Search
    Console and PageSpeed names), or None. A retired name is refused with its reason, and a
    name that differs from a declared one only in case is refused, so neither can slip past
    the declarations as a plain secret."""
    found, decl, why = declarations.lookup(name)
    if why is not None:
        raise IntakeError(f"'{found}' is retired, so the KeyRing does not store it: {why}.")
    if decl is not None and found != name:
        raise IntakeError(f"'{name}' differs from the declared name '{found}' only in case; "
                          f"use '{found}'.")
    return decl


# --- The hidden prompt ----------------------------------------------------------------

def _windows_console_input(fd: int) -> bool:
    """True when ``fd`` is a console input handle. On Windows os.isatty is true for every
    character device, NUL included, so it cannot tell a console from `< NUL` on its own."""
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


_IS_WINDOWS = os.name == "nt"
_isatty = os.isatty  # a seam, so each condition below can be tested without a terminal


def _stdin_is_terminal() -> bool:
    """True only when stdin is this process's own console: not a pipe, not a file, not NUL, not a replaced sys.stdin. Git Bash's
    own window (mintty) and agent shells give a pipe, so they count as not a terminal. This tells a real console from a pipe. It
    doesn't tell a person from a program that holds the console, or from code that runs as the owner."""
    stream = sys.stdin
    if stream is None or stream is not sys.__stdin__:
        return False
    try:
        fd = stream.fileno()
        if not _isatty(fd):
            return False
    except (AttributeError, OSError, ValueError):
        return False
    if _IS_WINDOWS:
        return _windows_console_input(fd)
    return True


def _require_terminal(what: str) -> None:
    if not _stdin_is_terminal():
        raise IntakeError(
            f"{what} needs a person at a real terminal, and stdin here is not one (piped input, "
            "Git Bash's own window and agent shells all count as not one). Open PowerShell, cmd "
            "or macOS Terminal yourself and run the same command there. Nothing was read or stored.")


def _stdout_hides_the_console() -> bool:
    """True when stdin and stdout are this process's own and os.isatty says stdout is not a terminal at all: a pipe, a file or a
    socket, such as an AI's shell reads. Nothing else gives True here. os.isatty is true for every character device on Windows, NUL
    included, and for any terminal on any system, the one stdin isn't among them, so a stdout sent to NUL or to another terminal
    gives False: _question_misses_the_console covers those. A replaced sys.stdin or sys.stdout (a test's capture) gives False. This
    is a seam tests supply, beside _stdin_is_terminal."""
    if sys.stdin is not sys.__stdin__ or sys.stdout is not sys.__stdout__ or sys.stdout is None:
        return False
    try:
        return not _isatty(sys.stdout.fileno())
    except (AttributeError, OSError, ValueError):
        return True


def _windows_console_output(fd: int) -> bool:
    """True when ``fd`` is a screen buffer of this process's console, where text written to it shows. On Windows os.isatty is true
    for every character device, NUL included, and GetConsoleMode is true for the console's input buffer too, so neither tells a stdout
    that shows from one sent to NUL or to CONIN$. GetConsoleScreenBufferInfo does: it works for a screen buffer and for nothing else."""
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes
        handle = msvcrt.get_osfhandle(fd)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetConsoleScreenBufferInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        kernel32.GetConsoleScreenBufferInfo.restype = wintypes.BOOL
        info = ctypes.create_string_buffer(22)  # a CONSOLE_SCREEN_BUFFER_INFO: only whether the call works is read
        return bool(kernel32.GetConsoleScreenBufferInfo(handle, info))
    except (ImportError, OSError, AttributeError, ValueError):
        return False


def _same_terminal_as_stdin(fd: int) -> bool:
    """True when ``fd`` is the terminal device stdin is: the same device number, not just a terminal. False when it can't tell."""
    try:
        return os.fstat(fd).st_rdev == os.fstat(sys.stdin.fileno()).st_rdev
    except (AttributeError, OSError, ValueError):
        return False


def _output_shows_on_the_console(fd: int) -> bool:
    """True when what is written to ``fd`` appears on the console stdin comes from: on Windows a screen buffer of this process's
    console (_windows_console_output), elsewhere the terminal device stdin is (_same_terminal_as_stdin). os.isatty is only the first
    test, since it is true for NUL and every other character device on Windows, and for any terminal elsewhere. False when it
    can't tell."""
    try:
        if not _isatty(fd):
            return False
    except (OSError, ValueError):
        return False
    return _windows_console_output(fd) if _IS_WINDOWS else _same_terminal_as_stdin(fd)


def _question_misses_the_console() -> bool:
    """True when input() would not put its question on the console stdin comes from, so the question has to be written there
    itself (_console_writer). input() writes to stdout or to stderr, so both must be that console for the question to show: a
    stdout or a stderr that is a pipe, a file, NUL or another terminal each gives True, and so does what _stdout_hides_the_console
    gives True for. A replaced sys.stdin, sys.stdout or sys.stderr (a test's capture) is not this case. It says nothing of who is
    at the console."""
    if _stdout_hides_the_console():
        return True
    if sys.stdin is not sys.__stdin__ or sys.stdout is not sys.__stdout__ or sys.stderr is not sys.__stderr__:
        return False
    try:
        return not (_output_shows_on_the_console(sys.stdout.fileno()) and _output_shows_on_the_console(sys.stderr.fileno()))
    except (AttributeError, OSError, ValueError):  # a stream with no file descriptor shows nothing
        return True


def _console_writer():
    """The terminal stdin is, open for writing, or None when it can't be opened. On Windows that is CONOUT$, the screen of the
    console this process is attached to; elsewhere it is the device stdin reads (os.ttyname of stdin), not /dev/tty, which is the
    controlling terminal and can be another terminal when stdin was redirected from a terminal device. It doesn't check that anyone
    is looking at that console. This is a seam tests supply."""
    try:
        path = "CONOUT$" if _IS_WINDOWS else os.ttyname(sys.stdin.fileno())
        return open(path, "w", encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        return None


def _stdout_shows_on_the_console() -> bool:
    """True when the process's own stdout is a screen of the console stdin comes from, so what a command printed there is already in
    front of the person. False for any other stdout, for a replaced one (a test's capture), and when it can't tell."""
    if sys.stdin is not sys.__stdin__ or sys.stdout is not sys.__stdout__ or sys.stdout is None:
        return False
    try:
        return _output_shows_on_the_console(sys.stdout.fileno())
    except (AttributeError, OSError, ValueError):
        return False


def ask_where_the_answer_is_read(prompt: str, *, context: str = "") -> str:
    """The line typed in answer to ``prompt``, for a question its caller has already decided to ask: the caller has checked that stdin
    is a terminal (cfmcp_terminal._at_a_terminal or _stdin_is_terminal) and dropped what was typed before, and this checks neither. The
    question goes through input() when stdout and stderr are both the console stdin comes from. When either is anything else
    (_question_misses_the_console) it is written to that console itself (_console_writer) and the answer is read from stdin. Then
    ``context``, the lines the caller has already printed for the person to read before the question, is written ahead of it when
    stdout is not that console; where stdout is the console they are in front of the person already. It raises EOFError, as input() does
    at the end of input, when no console could be written to, the write failed, or no line came, so a caller that takes the end of
    input for a no needs no new branch; a KeyboardInterrupt passes. It doesn't tell a person from a program that holds the console, and
    it doesn't stop code that runs as the owner (see _ask_typed). The gateway's yes prompts and the KeyRing's take their question to the
    console here (cfmcp_terminal.ask_at_the_console reaches it from the gateway)."""
    if not _question_misses_the_console():
        return input(prompt)
    writer = _console_writer()
    if writer is None:
        raise EOFError("no console to write the question to")
    try:
        with writer:
            writer.write(prompt if _stdout_shows_on_the_console() else context + prompt)
            writer.flush()
        line = sys.stdin.readline()
    except OSError:
        raise EOFError("the question could not be written to the console") from None
    if not line:
        raise EOFError("no answer came at the console")
    return line.rstrip("\r\n")


def _console_answer(prompt: str) -> str | None:
    """The line typed at the console in answer to ``prompt``, or None when none could be had. It asks only when stdin is this
    process's own terminal (_stdin_is_terminal), and it drops what was typed before the question shows (cfmcp_terminal.
    _dropped_before_asking): a key pressed early, or written ahead by another program, is not taken as the answer, and when it
    can't be dropped nothing is asked. The question goes through input() when stdout and stderr are both that console. When either is
    anything else (_question_misses_the_console) it is written to the console stdin comes from (_console_writer) and the answer is
    read from stdin, and when that console can't be opened nothing is asked. All this tells is a console from a pipe, and a typed
    answer from none. It doesn't tell a person from a program that holds the console, and it doesn't stop code that runs as the
    owner (see _ask_typed). This is the seam tests supply, beside _stdin_is_terminal."""
    if not _stdin_is_terminal():
        return None
    from coreforged_mcp import cfmcp_terminal
    if cfmcp_terminal._dropped_before_asking():
        return None
    try:
        return ask_where_the_answer_is_read(prompt)
    except (EOFError, KeyboardInterrupt, OSError):
        if not _question_misses_the_console():  # input() left the cursor after its prompt
            print()
        return None


def _ask_typed(prompt: str, expected: str, nothing: str) -> None:
    """One typed answer at the console, asked after the terminal check has passed and before anything is written or
    signed. A terminal check alone can be passed by a console nobody sits at, so the person's typed answer is asked as well. Both
    stop a command that is run with no person at a real terminal (an AI's shell, a pipe, a test runner). Neither stops code that
    runs as the owner, which can set the seams above, call the function the command calls, or drive a console of its own, as it
    can step around any check in a process. Raises IntakeError, saying ``nothing`` was done, unless the person types
    ``expected``. No answer at all, Enter alone (stop) and any other text are each refused."""
    answer = _console_answer(prompt)
    if answer is None:
        raise IntakeError(f"no answer could be read at the console, so {nothing}. To go on, run the command again and "
                          "type your answer when it asks.")
    typed = answer.strip()
    if not typed:
        raise IntakeError(f"you stopped, so {nothing}.")
    if typed != expected:
        raise IntakeError(f"what you typed isn't '{expected}', so {nothing}. To go on, run the command again and type "
                          "it exactly as shown.")


def _show_typing() -> bool:
    """Whether a key's value should be echoed as it is typed -- the opt-in via COREFORGED_SHOW_TYPING."""
    return os.environ.get("COREFORGED_SHOW_TYPING", "").strip().lower() in ("1", "true", "yes", "on")


def _prompt_hidden(name: str, declared, what: str | None = None) -> str:
    """One value from a prompt, hidden by default. With COREFORGED_SHOW_TYPING set it is echoed as typed,
    but only at a real terminal; otherwise it refuses rather than echo to a log. If the terminal cannot
    hide input, getpass warns and would read with echo on; that warning is an error here."""
    plain = what is None  # the key asked for by its own name; another value's words (a client's secret) keep their own
    what = what or (declared.label if declared is not None else "the value")
    if _show_typing():
        _require_terminal(f"showing {what} as you type")
        print(f"Paste or type {what} for '{name}', then press Enter. Note: what you type will be shown.")
        if plain:
            print(keypaste.PASTE_PROMPT_SHOWN)
        try:
            return input("  value (shown): ")
        except (EOFError, KeyboardInterrupt):
            raise IntakeError("cancelled; nothing was stored.") from None
    print(f"Paste or type {what} for '{name}', then press Enter. What you type is not shown.")
    if plain:
        print(keypaste.PASTE_PROMPT)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("  value (hidden): ")
        except getpass.GetPassWarning:
            raise IntakeError("this terminal cannot hide what you type, so nothing was read or "
                              "stored. Use PowerShell, cmd or macOS Terminal.") from None
        except (EOFError, KeyboardInterrupt):
            raise IntakeError("cancelled; nothing was stored.") from None


def _plain_value(value: str) -> str:
    """The check a prompted value with no declaration gets: something, on one line."""
    text = value.strip()
    if not text:
        raise IntakeError("nothing was entered, so nothing was stored.")
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in text):
        raise IntakeError("expected one line of text with no control characters; nothing was stored.")
    if len(text.encode("utf-8")) > _MAX_BYTES:
        raise IntakeError(f"a KeyRing secret is at most {_MAX_BYTES} bytes; nothing was stored.")
    return text


# --- The ledger --------------------------------------------------------------------------------

def _ledger_path() -> str:
    """The checkout ledger the server writes and keyring_checkout_history reads."""
    return os.path.join(user_keyring_dir(), "checkout_ledger.jsonl")


def _open_ledger():
    """Open the ledger before anything is written: no ledger line, no intake."""
    path = _ledger_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return open(path, "a", encoding="utf-8")
    except OSError as e:
        raise IntakeError(f"the checkout ledger at '{path}' could not be opened ({type(e).__name__}); "
                          "nothing was written.") from None


def _ledger_write(handle, entry: dict) -> None:
    import coreforged_mcp
    line = {"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(), "route": coreforged_mcp._route, **entry}
    try:
        with handle:
            handle.write(json.dumps(line) + "\n")
    except OSError:
        print(f"warning: the key is stored, but its line in the checkout ledger "
              f"({_ledger_path()}) could not be written.", file=sys.stderr)


def _commit(store_target: str, changes: dict, writes: list[tuple[str, dict]], entry: dict,
            seed: str | None = None) -> None:
    """Write the store, then the manifest and grants, then the ledger line. The ledger is
    opened first, so a ledger that cannot be written stops the intake before anything else.
    The store gets only ``changes``, on top of what it holds when the lock is taken."""
    ledger = _open_ledger()
    try:
        _write_store(store_target, changes, seed=seed)
        for path, doc in writes:
            _write_json(path, doc)
    except BaseException:
        ledger.close()
        raise
    _ledger_write(ledger, entry)
    _back_on_the_ring(changes)


def _back_on_the_ring(changes: dict) -> None:
    """The names just stored are on the ring, so they leave the record of the names it let go (cfkr_held_names). The key
    is stored whatever happens here; a record that can't be updated keeps the name in it, which only makes putting it
    back ask for a terminal again."""
    try:
        held_names.record_back(changes)
    except held_names.HeldNamesRefused as e:
        names = ", ".join(f"'{n}'" for n in changes)
        print(f"warning: the key is stored. The next time {names} is changed, the KeyRing will ask you to type its "
              f"name at a terminal, because its list of removed keys could not be updated: {e.why}", file=sys.stderr)


# --- keyring add ----------------------------------------------------------------------------

def _quoted(arg) -> str:
    """``arg`` as it can stand in a command typed at PowerShell, cmd or a Unix shell: as it is when it holds only plain
    characters, else in double quotes (a space, &, %, $, ^ or a quote would change what the shell runs)."""
    text = str(arg)
    return text if re.fullmatch(r"[A-Za-z0-9_@+=:,./\\-]+", text) else '"' + text.replace('"', '\\"') + '"'


def _add_command(args) -> str:
    """The `keyring add` command to run at a terminal: this one, as it was given, with the --service and --description
    that were given."""
    parts = ["coreforged-mcp keyring add", _quoted(getattr(args, "name", "NAME")), "--grant",
             _quoted(getattr(args, "grant", None) or "CALLER")]
    from_file = getattr(args, "from_file", None)
    if getattr(args, "prompt", False):
        parts.append("--prompt")
    else:
        parts += ["--from-file", _quoted(from_file) if from_file else "PATH"]
    for flag, key in (("--service", "service"), ("--description", "description")):
        value = getattr(args, key, None)
        if value:
            parts += [flag, _quoted(value)]
    if getattr(args, "replace", False):
        parts.append("--replace")
    return " ".join(parts)


def _names_let_go() -> frozenset:
    """The names the ring held and let go of. A record that does not verify refuses, before anything else is read."""
    try:
        return held_names.removed()
    except held_names.HeldNamesRefused as e:
        raise IntakeError(str(e)) from None


def _put_back_prompt(name: str) -> str:
    return (f"'{name}' was on this ring before. To put it back, type its name, {name}, not the key itself, and press "
            "Enter. To stop, press Enter alone: ")


# What the terminal check and the typed name below stop is a command run with no person at a real terminal (an AI's shell, a
# pipe, a test runner). Code that runs as the owner can step around them, as around any check in a process.
def _gate_a_replace(name: str, replace: bool, command: str) -> None:
    """Writing a value over a key the ring holds, or over a name it held before, takes a person at a real terminal and one
    typed answer there: the key's name. ``replace`` is --replace as it was given, so the gate needs neither the store, the
    value file nor the records; the one thing it reads is the record of the names the ring let go (cfkr_held_names). A
    refusal, at any step, reads nothing from the value's source and writes and signs nothing."""
    put_back = name in _names_let_go()
    if not (replace or put_back):
        return
    if put_back:
        why = f"'{name}' was on this ring before and was removed, so putting it back"
        aside = ""
        ask = _put_back_prompt(name)
    else:
        why = "--replace writes over a key already on the ring, so it"
        aside = f"If '{name}' is a new key, leave out --replace. "
        ask = (f"--replace writes over a key already on the ring. To go on, type the key's name, {name}, not the key "
               "itself, and press Enter. To stop, press Enter alone: ")
    try:
        _require_terminal(why)
    except IntakeError:
        raise IntakeError(f"{why} needs a person at a real terminal, and stdin here is not one (piped input, Git "
                          "Bash's own window and agent shells all count as not one). Open PowerShell, cmd or macOS "
                          f"Terminal yourself and run this there:\n    {command}\n{aside}Nothing was read or stored."
                          ) from None
    _ask_typed(ask, name, "nothing was read or stored")


def _replace_needs_terminal(args) -> None:
    """``add --replace`` swaps the value of a key already on the ring and leaves the grants it had, and putting back a
    name the ring held before does the same to a key that was taken off: each takes a person at a real terminal, whatever
    the value's source, and one typed answer there (_gate_a_replace). The flag and the record are what is checked, so this
    runs before the store, the value file or the records are read. A new key from a file, added without --replace, needs
    no terminal."""
    _gate_a_replace(str(getattr(args, "name", "NAME")), bool(getattr(args, "replace", False)), _add_command(args))


def _oauth_client_json(client_id: str, secret: str) -> str:
    """The Desktop app client JSON that --from-file takes, built from the client's ID and the secret typed at the hidden
    prompt. The declaration's own check still runs on it, so a Web client or a malformed ID is refused as before."""
    return json.dumps({"installed": {
        "client_id": client_id.strip(), "client_secret": secret.strip(),
        "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"]}}, separators=(",", ":"))


def _stored_line(name: str, caller: str, store_target: str) -> str:
    """The line that says a key is stored: its name, who it is granted to, and which store it went into (where the store's
    setting came from, and its folder), for the owner to compare with the store the gateway reads. No value."""
    return f"Stored {name}, granted to {caller} (store: {store_words(store_target)})"


def _read_back(name: str, principal: str, value: str) -> list:
    """What the ring does not hold of the key just stored, read again from the files the gateway reads: the store (with
    the value), the manifest (the name) and the grants (the name, for ``principal``). Facts only, never a value. Empty
    when all three are as they should be."""
    problems = []
    try:
        held = _load_store(_store_path()[0]).get(name)
    except IntakeError as e:
        return [f"the store could not be read back ({e})"]
    if held is None:
        problems.append("the store the gateway reads does not hold it")
    elif held != value:
        problems.append("the store holds a different value under that name")
    try:
        if name not in _manifest_names(_read_json(_state_path("secret_manifest.json")[0])):
            problems.append("the manifest does not list it")
        grants = _read_json(_state_path("permissions.json")[0]).get(principal)
    except IntakeError as e:
        return problems + [f"the records could not be read back ({e})"]
    if not (isinstance(grants, list) and name in grants):
        problems.append(f"the grants do not give it to '{principal}'")
    return problems


def _clipboard_text(name: str, caller: str) -> str:
    """The text on the clipboard, or a refusal that stores nothing and points to the paste prompt."""
    try:
        return keypaste.clipboard.read()
    except keypaste.Unreadable as e:
        raise IntakeError(f"the clipboard can't be read here ({e}), so nothing was stored. Paste the key at the prompt "
                          f"instead: coreforged-mcp keyring add {_quoted(name)} --grant {_quoted(caller)}") from None


def _clear_the_clipboard() -> None:
    """Empty the clipboard once the key is stored, and say so. A clipboard that can't be emptied is said too: the key
    is stored either way."""
    try:
        keypaste.clipboard.clear()
    except keypaste.Unreadable as e:
        print(f"The key is stored, but the clipboard could not be cleared ({e}). Clear it yourself.")
        return
    print("Clipboard cleared." + (f" {keypaste.WINDOWS_HISTORY}" if os.name == "nt" else ""))


def cmd_list(args) -> int:
    """Print the keys on the ring: each name, who it is granted to and the date it was added. It reads the manifest and
    the grants the gateway lists from; the store is not opened and no value is read."""
    manifest = _read_json(_state_path("secret_manifest.json")[0])
    grants = _read_json(_state_path("permissions.json")[0])
    secrets = manifest.get("secrets")
    if isinstance(secrets, dict):
        entries = [(n, e if isinstance(e, dict) else {}) for n, e in secrets.items() if isinstance(n, str)]
    elif isinstance(secrets, list):
        entries = [(e["name"], e) for e in secrets if isinstance(e, dict) and isinstance(e.get("name"), str)]
    else:
        entries = []
    rows = []
    for name, entry in sorted(entries, key=lambda item: item[0]):
        who = sorted("any caller" if principal == "_default" else principal
                     for principal, names in grants.items()
                     if isinstance(principal, str) and isinstance(names, list) and name in names)
        rows.append({"name": name, "granted_to": who, "added": entry.get("added"), "expires": entry.get("expires")})
    for line in keypaste.listing_lines(rows):
        print(line)
    return 0


def cmd_add(args) -> int:
    _replace_needs_terminal(args)
    _intake_open(args.name)
    name, caller = args.name, args.grant
    from_file = getattr(args, "from_file", None)
    prompt = bool(getattr(args, "prompt", False))
    from_clipboard = bool(getattr(args, "from_clipboard", False))
    client_id = getattr(args, "client_id", None)
    prompt_secret = bool(getattr(args, "prompt_secret", False))
    if client_id is not None or prompt_secret:
        # Google no longer offers a download of an existing OAuth client's JSON, so the client can also be added from its
        # ID and its secret: the ID here, the secret at the hidden prompt.
        if from_file or prompt or from_clipboard or not (client_id and prompt_secret):
            raise IntakeError("--client-id and --prompt-secret go together, in place of --from-file and --prompt: the "
                              "client's ID on the command line, its secret at a hidden prompt.")
        if args.name != _google_ads().OAUTH_CLIENT:
            raise IntakeError(f"--client-id is for the Google Ads OAuth client, named {_google_ads().OAUTH_CLIENT}; "
                              f"'{args.name}' takes its value from --from-file or --prompt.")
        prompt = True  # the secret is typed at the hidden prompt, as --prompt types a value
    if from_clipboard:
        if from_file or prompt:
            raise IntakeError("give the value one way: --from-file PATH, --from-clipboard or --prompt.")
    elif bool(from_file) == prompt:
        raise IntakeError("give the value one way: --from-file PATH or --prompt.")
    if not _NAME.match(name):
        raise IntakeError(f"'{name}' is not a secret name (letters, digits, '.', '_' and '-').")
    principal = _grant_principal(caller, name)
    declared = _declaration(name)
    if declared is not None and not declared.typed:
        raise IntakeError(f"'{name}' is written only by `coreforged-mcp keyring oauth`; it is never "
                          "typed or read from a file.")
    uses = _cli_services_for(name)
    if declared is not None:
        if args.service and args.service != declared.service:
            raise IntakeError(f"'{name}' is declared with service '{declared.service}'; "
                              "--service cannot change it.")
        service = declared.service
    else:
        service = args.service or (uses[0] if uses else "unknown")
    if not _SERVICE.match(service) or service == "git-signing":
        raise IntakeError(f"'{service}' is not a service intake records.")

    # Read and check everything before writing anything, so a refusal leaves no half-intake.
    # A prompt comes last, so nobody types a secret only to have it refused for another reason.
    if prompt or from_clipboard:
        _require_terminal("--from-clipboard" if from_clipboard else "--prompt")
        if from_clipboard and _stdout_hides_the_console():
            raise IntakeError("--from-clipboard shows how the paste ended on the screen of the terminal you are at, and "
                              "this command's output is not going to one (it is redirected). Run it yourself in "
                              "PowerShell, cmd or macOS Terminal. Nothing was read or stored.")
        value = None
    else:
        value = _read_value(from_file)
        _refuse_the_name_as_the_key(name, value)
    store_source, store_target = _store_path()
    secrets = _load_store(store_source)
    replaced = name in secrets
    if replaced and not args.replace:
        raise IntakeError(f"'{name}' is already on the ring; pass --replace to overwrite it.")
    manifest_source, manifest_target = _state_path("secret_manifest.json")
    manifest = _manifest_with(_read_json(manifest_source), name, service, args.description, declared)
    perms_source, perms_target = _state_path("permissions.json")
    perms = _permissions_with(_read_json(perms_source), principal, name)
    if prompt or from_clipboard:
        if from_clipboard:
            value = _clipboard_text(name, caller)
        elif client_id:
            value = _prompt_hidden(name, declared, what=_CLIENT_SECRET_WHAT_DRAFT)
        else:
            value = _prompt_hidden(name, declared)
        if from_clipboard:  # a newline or spaces around a copy are not part of the key
            value = keypaste.trimmed(value)
            if not value:
                raise IntakeError(keypaste.EMPTY_CLIPBOARD)
        _refuse_the_name_as_the_key(name, value)  # a name pasted as the key is refused before a word of it is shown
        if keypaste.trimmed(value) and not client_id:
            print(keypaste.received(keypaste.trimmed(value)), flush=True)  # the owner's own screen: the count and the last four
        if client_id:
            value = _oauth_client_json(client_id, value)
        if len(value.encode("utf-8", errors="replace")) > _MAX_BYTES:
            raise IntakeError(f"a KeyRing secret is at most {_MAX_BYTES} bytes; nothing was stored.")
        if declared is None:
            value = _plain_value(value)
    if declared is not None:
        try:
            value = declared.validate(value)
        except ValueError as e:
            raise IntakeError(f"{e} Nothing was stored.") from None

    # The records are read again under their lock, after the prompt: writing back the copies read before it could
    # restore a grant or an entry that a removal took away while the person typed. So is everything that decides the
    # write: the paths, because on a ring with no store yet they point at the plugin folder's copies while a writer that
    # got in first has made the user folder's; and the name, which that writer may have taken.
    import cfkr_crypto as crypto
    with crypto.records_lock():
        store_source, store_target = _store_path()
        manifest_source, manifest_target = _state_path("secret_manifest.json")
        perms_source, perms_target = _state_path("permissions.json")
        replaced = _name_is_on_the_ring(name, store_source)
        if replaced and not args.replace:
            raise IntakeError(f"'{name}' is already on the ring; pass --replace to overwrite it.")
        manifest = _manifest_with(_read_json(manifest_source), name, service, args.description, declared)
        perms = _permissions_with(_read_json(perms_source), principal, name)
        _commit(store_target, {name: value}, [(manifest_target, manifest), (perms_target, perms)],
                {"status": "replaced" if replaced else "added", "agent": "intake", "secret": name,
                 "service": service, "via": "clipboard" if from_clipboard else "prompt" if prompt else "file",
                 "grant": principal},
                seed=store_source)

    # Read it back from the files the gateway reads, before anything says it is stored: a write that did not land where
    # the gateway looks is an error here, not a success line.
    problems = _read_back(name, principal, value)
    if problems:
        raise IntakeError("the key is NOT on the KeyRing as it should be: " + "; ".join(problems) + ". Nothing can use "
                          "it until that is put right. Run the same command again with --replace; if it says this again, "
                          "tell your AI assistant what this line says, and never the key.")

    print(f"{'replaced' if replaced else 'added'} '{name}' in the KeyRing store (encrypted): {store_target}")
    alias = f" (the launch name '{caller}' maps to it)" if principal != caller else ""
    print(f"granted '{name}' to '{principal}'{alias}")
    if declared is not None:
        print(f"bound to {declared.host} (service {service}); it goes only in {declared.destination}")
    if uses:
        print(f"CLI service(s) that use it: {', '.join(uses)}")
    print(_stored_line(name, caller, store_target))
    if from_clipboard:
        _clear_the_clipboard()
    outcome = keypaste.run_check(name, value)  # the key stays stored whatever this says
    if outcome is not None:
        print(outcome.words)
    if declarations.is_anthropic_name(name):
        # Only the KeyRing's Anthropic proxy sends this key, so the proxy, not the gateway, is what to start.
        if not prompt and not from_clipboard:
            print(f"Delete the source file, which still holds the key: {os.path.abspath(from_file)}")
        print("Then start the program that sends this key to Anthropic: coreforged-mcp keyring proxy anthropic")
        return 0
    status_check = f" {keypaste.CHECK_DAM_STATUS}" if declared is not None and declared.service in _DAM_SERVICES else ""
    print(f"CoreForged reads the KeyRing on every call, so a gateway that already runs as the caller {caller} has the new "
          f"key now. It sees the key only when it runs as that caller, which COREFORGED_CALLER names (or KEYRING_DEFAULT_CALLER, "
          f"when COREFORGED_CALLER isn't set); to set it, run coreforged-mcp init --caller {caller} and restart the program "
          f"you use to access your AI.{status_check}")
    if not prompt and not from_clipboard:
        print(f"Then delete the source file: {os.path.abspath(from_file)}")
    return 0


# --- add_secret: a key from the menu --------------------------------------------------------------------------------

# The reason a key was not stored, as add_secret gives it. A page can show its own words for each.
ADD_REFUSALS = (
    "bad_name", "bad_grant", "bad_service", "bad_description", "bad_value", "value_too_long", "value_is_a_name",
    "value_rejected", "already_on_ring", "was_removed", "oauth_only", "declared_name", "service_mismatch",
    "intake_closed", "refused", "failed")
# What the menu shows when a key is not stored, by reason (the words go to the owner's sheet). {name} is the key's name,
# which was checked to be one before it is shown, never the value.
ADD_REFUSAL_DRAFT = {
    "bad_name": "That is not a key name (letters, digits, '.', '_' and '-').",
    "bad_grant": "That is not a caller a key can be granted to: a key goes to the named caller the gateway is launched "
                 "as, never to 'default' or to a key's own name.",
    "bad_service": "That is not a service name the KeyRing records.",
    "bad_description": "A description is one line of at most {limit} characters.",
    "bad_value": "The key is empty or holds characters that can't be part of a key, so nothing was stored.",
    "value_too_long": "A KeyRing secret is at most {limit} bytes; nothing was stored.",
    "value_is_a_name": "The key you gave matches the key's name or the caller's, so it is not a key. Copy the key "
                       "itself. Nothing was stored.",
    "already_on_ring": "'{name}' is already on the KeyRing, so it was not changed: a key is never replaced from the "
                       "menu. To replace it, run coreforged-mcp keyring add {name} --replace --prompt --grant "
                       "YOUR-CALLER at a terminal.",
    "was_removed": "'{name}' was on this KeyRing before and was removed. Putting it back takes you at a real terminal, "
                   "typing its name there: coreforged-mcp keyring add {name} --prompt --grant YOUR-CALLER. Nothing was "
                   "stored.",
    "oauth_only": "'{name}' is written only by `coreforged-mcp keyring oauth`; it is never typed in.",
    "service_mismatch": "'{name}' is declared with service '{service}'; the service can't be changed.",
    "failed": "Something went wrong while storing the key, so it may not be stored. Check the list of keys before you "
              "try again.",
}
# The reasons whose words are the check's own (a declaration's expectation, the old-DAM gate's upgrade line, a control
# file's refusal), shown with the value taken out of them.
_SAYS_ITS_OWN = frozenset({"value_rejected", "declared_name", "intake_closed", "refused"})
_MENU_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")  # every control character but tab, newline, return
_DESCRIPTION_MAX = 200


class AddSecretResult:
    """What add_secret answers: whether the key was stored and, when it was not, why. It never holds the value, so its
    repr and everything built from it (as_dict) can't show it. reason is one of ADD_REFUSALS; detail is the type of an
    unexpected error, never its text; grant is the principal the key was granted to. A plain class, not a dataclass: this
    module is also run under a name that is not in sys.modules, and a dataclass looks its module up there."""
    __slots__ = ("ok", "reason", "message", "name", "service", "grant", "detail")
    __hash__ = None

    def __init__(self, ok: bool, reason: str | None = None, message: str = "", name: str | None = None,
                 service: str | None = None, grant: str | None = None, detail: str | None = None):
        self.ok, self.reason, self.message = ok, reason, message
        self.name, self.service, self.grant, self.detail = name, service, grant, detail

    def as_dict(self) -> dict:
        return {field: getattr(self, field) for field in self.__slots__}

    def __eq__(self, other) -> bool:
        return isinstance(other, AddSecretResult) and self.as_dict() == other.as_dict()

    def __repr__(self) -> str:
        return "AddSecretResult(" + ", ".join(f"{field}={getattr(self, field)!r}" for field in self.__slots__) + ")"


class _Refusal(Exception):
    """A refusal inside add_secret, with its reason. It never leaves add_secret: the caller gets an AddSecretResult. Its
    words are the reason's ADD_REFUSAL_DRAFT line, filled in with ``fields``, unless a check's own are given."""

    def __init__(self, reason: str, message: str | None = None, **fields):
        super().__init__(reason)
        self.reason = reason
        self.message = message if message is not None else ADD_REFUSAL_DRAFT[reason].format(**fields)


def _without_the_value(text: str, value) -> str:
    """``text`` with the value taken out of it, wherever a message from a check below might have quoted it."""
    if not isinstance(value, str) or not value.strip():
        return text
    for shape in {value, value.strip()}:
        if len(shape) >= 8:
            text = text.replace(shape, "[the value]")
        else:  # a short value is taken out only where it stands alone, so the message around it stays readable
            text = re.sub(r"(?<![A-Za-z0-9])" + re.escape(shape) + r"(?![A-Za-z0-9])", "[the value]", text)
    return text


def _cmd_add_check(reason: str, check, *args, **fields):
    """One of cmd_add's own checks, run as it runs it. Its refusal (an IntakeError) is ours, under ``reason``: in its own
    words where that reason says so, else in the reason's line, which quotes nothing a person typed."""
    try:
        return check(*args)
    except IntakeError as e:
        raise _Refusal(reason, str(e) if reason in _SAYS_ITS_OWN else None, **fields) from None


def _name_is_on_the_ring(name: str, store_source: str) -> bool:
    return name in _load_store(store_source)


def add_secret(name, value, *, service, grant, description=None, replace_name=None) -> AddSecretResult:
    """Put a new key on the ring from the menu's form, and say whether it went. It makes the checks `keyring add` makes,
    in its order: a name the ring let go of, the old-DAM gate, the name, the caller and its principal, a declared name
    and its service, a name already on the ring (refused before the value is looked at, as add refuses it before it asks
    for one), then the value (the name is not the key; a declared name's own check).
    The value is read as `--from-file` reads one: trimmed, and it may run over several lines. A service left out is
    found as the command line finds it.

    It never replaces a key: a name on the ring is refused (``already_on_ring``), also when the same name lands between
    the check and the write (the check is made again under the records' lock, with the paths worked out again there; so are the names the ring let go of). A name the ring let go of is refused too
    (``was_removed``): putting one back takes a person at a real terminal and the name typed there, which a page is not.
    The key is committed as `add` commits one, with ``via`` "menu" in the ledger and the manifest, and it is listed and
    served at once (the server reads its paths on every call).

    Nothing leaves here that holds the value: it is in no log line, no refusal, no repr and no exception message. A
    check's own words are scrubbed of it, an error nobody planned for is named by its type alone (``failed``), and
    nothing is printed. The answer is an AddSecretResult; this never raises for a refusal or a failed write."""
    try:
        return _add_secret(name, value, service, grant, description, replace_name)
    except _Refusal as r:
        return AddSecretResult(False, r.reason, _without_the_value(r.message, value))
    except IntakeError as e:  # a refusal from a step no check above names: the one the command line would give
        return AddSecretResult(False, "refused", _without_the_value(str(e), value))
    except Exception as e:  # never its text: an error from a write can quote what it was handed
        return AddSecretResult(False, "failed", ADD_REFUSAL_DRAFT["failed"], detail=type(e).__name__)


def _add_secret(name, value, service, grant, description, replace_name=None) -> AddSecretResult:
    if not (isinstance(name, str) and _NAME.match(name)):
        raise _Refusal("bad_name")
    if not (isinstance(grant, str) and _CALLER.match(grant)):
        raise _Refusal("bad_grant")
    if service is not None and not isinstance(service, str):
        raise _Refusal("bad_service")
    service = service.strip() if service else None
    if description is not None:
        if (not isinstance(description, str) or len(description) > _DESCRIPTION_MAX
                or _MENU_CONTROL.search(description) or "\n" in description or "\r" in description):
            raise _Refusal("bad_description", limit=_DESCRIPTION_MAX)
        description = description.strip() or None
    replace = False  # a key already on the ring is written over only when the person types its name back, as --replace asks
    if replace_name is not None:
        if not (isinstance(replace_name, str) and replace_name.strip() == name):
            raise _Refusal("refused", "To replace a key, type its name exactly in the box. Nothing was changed.")
        replace = True
    if name in _cmd_add_check("refused", _names_let_go):
        raise _Refusal("was_removed", name=name)
    _cmd_add_check("intake_closed", _intake_open, name)
    principal = _cmd_add_check("bad_grant", _grant_principal, grant, name)
    declared = _cmd_add_check("declared_name", _declaration, name)
    if declared is not None and not declared.typed:
        raise _Refusal("oauth_only", name=name)
    uses = _cli_services_for(name)
    if declared is not None:
        if service and service != declared.service:
            raise _Refusal("service_mismatch", name=name, service=declared.service)
        service = declared.service
    else:
        service = service or (uses[0] if uses else "unknown")
    if not _SERVICE.match(service) or service == "git-signing":
        raise _Refusal("bad_service")

    # A name already on the ring is refused before the value is looked at, as add refuses it before it asks for one.
    if not replace and _name_is_on_the_ring(name, _store_path()[0]):
        raise _Refusal("already_on_ring", name=name)
    if not isinstance(value, str) or not value.strip():
        raise _Refusal("bad_value")
    text = value.strip()
    if _MENU_CONTROL.search(text):
        raise _Refusal("bad_value")
    if len(text.encode("utf-8", errors="replace")) > _MAX_BYTES:
        raise _Refusal("value_too_long", limit=_MAX_BYTES)
    if any(_same_name(text, other) for other in (name, grant, principal)):
        raise _Refusal("value_is_a_name")
    if declared is not None:
        try:
            text = _stored_form(name, text, declared)
        except ValueError as e:
            raise _Refusal("value_rejected", f"{e} Nothing was stored.") from None

    import cfkr_crypto as crypto
    # The records are read before the lock too, so a manifest or grants file that doesn't verify refuses before the lock
    # is taken. What decides the write is worked out again under it.
    _manifest_with(_read_json(_state_path("secret_manifest.json")[0]), name, service, description, declared, via="menu")
    _permissions_with(_read_json(_state_path("permissions.json")[0]), principal, name)
    with crypto.records_lock():
        # The paths too: on a ring with no store yet they point at the plugin folder's copy, so the store another writer
        # has just made in the user folder would be missed and written over. The names the ring let go of are asked
        # again for the same reason: one may have been removed while this waited.
        store_source, store_target = _store_path()
        manifest_source, manifest_target = _state_path("secret_manifest.json")
        perms_source, perms_target = _state_path("permissions.json")
        if name in _cmd_add_check("refused", _names_let_go):
            raise _Refusal("was_removed", name=name)
        replaced = _name_is_on_the_ring(name, store_source)
        if replaced and not replace:  # the same name landed while this waited for the lock
            raise _Refusal("already_on_ring", name=name)
        manifest = _manifest_with(_read_json(manifest_source), name, service, description, declared, via="menu")
        perms = _permissions_with(_read_json(perms_source), principal, name)
        _commit(store_target, {name: text}, [(manifest_target, manifest), (perms_target, perms)],
                {"status": "replaced" if replaced else "added", "agent": "intake", "secret": name, "service": service,
                 "via": "menu",
                 "grant": principal}, seed=store_source)
    return AddSecretResult(True, None, f"Stored '{name}' (encrypted) and granted it to '{principal}'.", name, service,
                           principal)


# --- a key pasted into the menu's form -----------------------------------------------------------------------------

class PastedKeyResult:
    """What a key pasted into the menu's form came to: whether it is stored, the lines the owner reads (what was received,
    what was stored and where, how the check fared, what to do next) and, when the name was already on the ring, that the form
    can offer the replace. Facts and words only, never the value. A plain class, as AddSecretResult is."""
    __slots__ = ("ok", "reason", "lines", "can_replace")

    def __init__(self, ok: bool, reason: str | None = None, lines=(), can_replace: bool = False):
        self.ok, self.reason, self.lines, self.can_replace = ok, reason, list(lines), can_replace

    def __repr__(self) -> str:
        return f"PastedKeyResult(ok={self.ok!r}, reason={self.reason!r})"


_DAM_SERVICES = ("ga4", "search-console", "pagespeed")


def _stored_form(name: str, value: str, declared=None) -> str:
    """The text a key is stored as: trimmed, and as its name's own declaration returns it. add_secret stores this and the
    read-back after it compares against this, so a good store can never read back as not stored."""
    text = value.strip()
    declared = declared if declared is not None else _declaration(name)
    return declared.validate(text) if declared is not None else text


def add_pasted_key(name, value, *, service, grant, replace_name=None) -> PastedKeyResult:
    """Put a key on the ring from the menu's form, with the steps and the words `keyring add` has: add_secret's checks and write
    (a name already on the ring is written over only when ``replace_name`` is that name, typed back), the read-back from the
    files the gateway reads, the line that says what was stored and in which store, and the one-call check of a key that has one.
    The answer carries the owner's lines, never the value."""
    shown = keypaste.trimmed(value)
    lines = [keypaste.received(shown)] if shown else []
    result = add_secret(name, value, service=service, grant=grant, replace_name=replace_name)
    if not result.ok:
        if result.reason == "already_on_ring":  # said by name, and the form offers the replace
            return PastedKeyResult(False, result.reason, lines + [f"{name} is already on the KeyRing, so nothing was changed."], True)
        return PastedKeyResult(False, result.reason, lines + [result.message])
    try:
        stored = _stored_form(name, value)
        problems = _read_back(name, result.grant, stored)
        store_target = _store_path()[1]
    except Exception:  # nothing it raises is quoted
        stored, problems, store_target = None, ["it could not be read back"], None
    if problems:
        return PastedKeyResult(False, "not_on_ring", lines + [
            "The key is NOT on the KeyRing as it should be: " + "; ".join(problems) + ". Nothing can use it until that is put right."])
    lines.append(_stored_line(name, grant, store_target))
    outcome = keypaste.run_check(name, stored)  # the key stays stored whatever this says
    if outcome is not None:
        lines.append(outcome.words)
    if result.service in _DAM_SERVICES:
        lines.append(keypaste.CHECK_DAM_STATUS)
    return PastedKeyResult(True, None, lines)


# --- keyring oauth -------------------------------------------------------------------

def _refresh_expiry(testing: bool, lifetime: int | None) -> str | None:
    """The date the refresh token stops working, if known: 7 days under --testing, or
    Google's refresh_token_expires_in. With both, the earlier one."""
    now = datetime.datetime.now()
    candidates = []
    if testing:
        candidates.append((now + datetime.timedelta(days=_TESTING_REFRESH_DAYS)).date())
    if lifetime:
        candidates.append((now + datetime.timedelta(seconds=lifetime)).date())
    return min(candidates).isoformat() if candidates else None


def _present_consent(no_browser: bool, paste: bool = False):
    def present(url: str, port: int) -> None:
        print("Sign in with the Google account that manages the Ads accounts, and allow Google Ads access.")
        print(OAUTH_PASSKEY_DRAFT)
        if paste:  # the answer comes back by paste, so the browser can be on any computer
            print("Open this address in the browser you will sign in with; it can be on another computer:")
            print(f"  {url}")
            return
        print(OAUTH_THIS_COMPUTER_DRAFT)
        print(f"Waiting for Google's answer on http://127.0.0.1:{port}/ (Ctrl+C: paste it from another computer's "
              "browser instead, or give up).")
        if not no_browser and oauth_loopback.open_browser(url):
            print("Google's consent page is opening in your browser.")
            return
        # The address carries the client ID (the public half of the client), this run's state
        # and the PKCE challenge; never the client secret, the verifier or a token.
        print("Open this address in a browser on this computer:")
        print(f"  {url}")
    return present


def _ask_for_the_pasted_address() -> str | None:
    """The address a person pastes after a consent finished in a browser on another computer, or None when nobody can be
    asked or they give up. It is read hidden: it holds Google's one-time answer, which is never shown, logged or echoed."""
    if sys.stdin is not sys.__stdin__ or not _stdin_is_terminal():
        return None
    print(OAUTH_PASTE_DRAFT)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass("  address (hidden): ")
    except (getpass.GetPassWarning, EOFError, KeyboardInterrupt, OSError):
        return None


def _which_google_account(named: str | None) -> str | None:
    """The Google account this sign-in is for, asked once and plainly before anything starts: the account that has access
    to the Ads accounts, which may not be the one the business logs in with. It is given with --account (the AI assistant
    asks the owner in chat first) or typed here. Whatever address the person gives is taken if it looks like one: this
    checks that someone answered, never what the answer is. Google is asked to open on that account (login_hint), so a
    second account isn't signed in by mistake. None when no answer could be read at the console: the sign-in then goes
    ahead without naming one."""
    print(OAUTH_WHICH_ACCOUNT_DRAFT)
    if named is None:
        named = _console_answer(OAUTH_ASK_ACCOUNT_DRAFT)
        if named is None:
            return None
        if not named.strip():
            raise IntakeError("you stopped, so nothing was started.")
    named = named.strip()
    if not _ACCOUNT_SHAPE.fullmatch(named):
        raise IntakeError("that is not a Google account address (like name@example.com), so nothing was started. Run "
                          "the command again with --account and the address you will sign in with.")
    print(OAUTH_SIGNING_IN_AS_DRAFT.format(account=named))
    return named


def _attempts_path() -> str:
    return os.path.join(user_keyring_dir(), _ATTEMPTS_FILE)


def _read_attempts() -> dict:
    try:
        with open(_attempts_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_attempts(doc: dict) -> None:
    """Best effort: the record only slows the next try, so a folder that can't be written never blocks a sign-in."""
    path = _attempts_path()
    try:
        if doc:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(doc, f, indent=2)
        elif os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _note_failed_sign_in(provider: str, why: str) -> None:
    """Remember that a sign-in did not finish, and why in words the flow itself wrote (never a code or a token)."""
    doc = _read_attempts()
    doc[provider] = {"failed_at": _now().isoformat(timespec="seconds"), "why": why[:200]}
    _write_attempts(doc)


def _note_signed_in(provider: str) -> None:
    doc = _read_attempts()
    if doc.pop(provider, None) is not None:
        _write_attempts(doc)


def _stop_after_a_failed_sign_in(provider: str, diagnosis) -> None:
    """After one sign-in that did not finish, the next one waits for a diagnosis: Google locks an account that fails to
    sign in again and again, and a retry made without knowing why only adds to it. The diagnosis is the AI assistant's
    own work, given with --diagnosis once it has read what went wrong and told the owner. This checks that one was
    given (a few words), never what it says; it is not stored or printed. A sign-in that finishes clears the stop."""
    last = _read_attempts().get(provider)
    if not isinstance(last, dict):
        return
    if isinstance(diagnosis, str) and len(diagnosis.split()) >= 3:
        return
    raise IntakeError(OAUTH_BLOCKED_DRAFT.format(provider=provider, why=last.get("why", "no reason was recorded"),
                                                 when=last.get("failed_at", "earlier")))


def cmd_oauth(args) -> int:
    gads = _google_ads()
    _intake_open(gads.REFRESH_TOKEN)
    if args.provider not in _OAUTH_PROVIDERS:
        raise IntakeError(f"'{args.provider}' is not an OAuth provider intake knows; "
                          f"use one of: {', '.join(_OAUTH_PROVIDERS)}.")
    principal = _grant_principal(args.grant, gads.REFRESH_TOKEN)
    testing = bool(getattr(args, "testing", False))
    no_browser = bool(getattr(args, "no_browser", False))
    timeout = getattr(args, "timeout", 300)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not (
            _OAUTH_TIMEOUT[0] <= timeout <= _OAUTH_TIMEOUT[1]):
        raise IntakeError(f"--timeout is a whole number of seconds from {_OAUTH_TIMEOUT[0]} "
                          f"to {_OAUTH_TIMEOUT[1]}.")
    _require_terminal("keyring oauth")
    _stop_after_a_failed_sign_in(args.provider, getattr(args, "diagnosis", None))

    client_decl = gads.declared(gads.OAUTH_CLIENT)
    token_decl = gads.declared(gads.REFRESH_TOKEN)
    store_source, store_target = _store_path()
    on_ring = _load_store(store_source)
    raw_client = on_ring.get(gads.OAUTH_CLIENT)
    if raw_client is None:
        raise IntakeError(f"'{gads.OAUTH_CLIENT}' is not on the KeyRing yet. Add the Desktop app "
                          f"client's JSON first: coreforged-mcp keyring add {gads.OAUTH_CLIENT} "
                          f"--from-file <the client_secret_....json Google Cloud Console gave you> "
                          f"--grant {args.grant}")
    try:
        client = json.loads(client_decl.validate(raw_client))["installed"]
    except ValueError as e:
        raise IntakeError(f"the stored '{gads.OAUTH_CLIENT}' cannot run this flow: {e} Replace it "
                          f"with keyring add {gads.OAUTH_CLIENT} ... --replace.") from None
    # The manifest and the grants must be usable before the consent, not after it.
    manifest_source, manifest_target = _state_path("secret_manifest.json")
    perms_source, perms_target = _state_path("permissions.json")
    _manifest_with(_read_json(manifest_source), gads.REFRESH_TOKEN, token_decl.service, None, token_decl)
    _read_json(perms_source)
    # The new token goes over the one the ring holds, or over a name it held before, and the consent in the browser asks
    # nothing at the console: a terminal check alone can be passed by a console nobody sits at. So the token's name is
    # typed here first, before the consent, as for `add --replace`.
    put_back = gads.REFRESH_TOKEN not in on_ring and gads.REFRESH_TOKEN in _names_let_go()
    if gads.REFRESH_TOKEN in on_ring or put_back:
        _ask_typed(_put_back_prompt(gads.REFRESH_TOKEN) if put_back else
                   (f"keyring oauth writes a new refresh token over the one on the ring. To go on, type its name, "
                    f"{gads.REFRESH_TOKEN}, and press Enter. To stop, press Enter alone: "),
                   gads.REFRESH_TOKEN, "nothing was stored")

    account = _which_google_account(getattr(args, "account", None))
    paste = bool(getattr(args, "paste", False))
    provider = oauth_loopback.Provider(
        name=args.provider, auth_endpoint=gads.AUTH_ENDPOINT, token_endpoint=gads.TOKEN_ENDPOINT,
        token_host=client_decl.host, scope=gads.ADS_SCOPE, extra_auth_params=gads.EXTRA_AUTH_PARAMS)
    try:
        grant = oauth_loopback.run(provider, client["client_id"], client["client_secret"],
                                   timeout=timeout,
                                   present=_present_consent(no_browser, True) if paste else _present_consent(no_browser),
                                   login_hint=account, paste_only=paste, read_paste=_ask_for_the_pasted_address)
    except oauth_loopback.FlowError as e:
        if getattr(e, "owner_cancelled", False):  # Cancel on Google's page comes after a sign-in that worked: no stop
            _note_signed_in(args.provider)
            raise IntakeError(f"{e}; nothing was stored. {OAUTH_CANCELLED_DRAFT}") from None
        _note_failed_sign_in(args.provider, str(e))
        raise IntakeError(f"{e}; nothing was stored. {OAUTH_STOP_DRAFT}") from None
    except KeyboardInterrupt:
        _note_failed_sign_in(args.provider, "cancelled")
        raise IntakeError(f"cancelled; nothing was stored. {OAUTH_STOP_DRAFT}") from None
    try:
        token = token_decl.validate(grant.refresh_token)
    except ValueError as e:
        _note_failed_sign_in(args.provider, "Google's answer held no usable refresh token")
        raise IntakeError(f"{e} Nothing was stored. {OAUTH_STOP_DRAFT}") from None
    expires = _refresh_expiry(testing, grant.refresh_token_expires_in)

    # The consent took minutes; read the ring again right before writing it. The refresh token
    # is always replaced, never kept beside an older one: Google keeps 100 per account and
    # client, and the 101st silently invalidates the oldest.
    import cfkr_crypto as crypto
    with crypto.records_lock():  # the records are read and written under their lock, as `keyring add` does
        secrets = _load_store(store_source)
        replaced = gads.REFRESH_TOKEN in secrets
        manifest = _manifest_with(_read_json(manifest_source), gads.REFRESH_TOKEN, token_decl.service,
                                  None, token_decl, via="oauth-loopback", expires=expires)
        perms = _permissions_with(_read_json(perms_source), principal, gads.REFRESH_TOKEN)
        entry = {"status": "replaced" if replaced else "added", "agent": "intake",
                 "secret": gads.REFRESH_TOKEN, "service": token_decl.service, "via": "oauth-loopback",
                 "grant": principal}
        if expires:
            entry["expires"] = expires
        _commit(store_target, {gads.REFRESH_TOKEN: token},
                [(manifest_target, manifest), (perms_target, perms)], entry, seed=store_source)

    _note_signed_in(args.provider)
    print(OAUTH_DONE_DRAFT)
    print(f"{'replaced' if replaced else 'added'} '{gads.REFRESH_TOKEN}' in the KeyRing store "
          f"(encrypted): {store_target}")
    alias = f" (the launch name '{args.grant}' maps to it)" if principal != args.grant else ""
    print(f"granted '{gads.REFRESH_TOKEN}' to '{principal}'{alias}")
    print(f"bound to {token_decl.host} (service {token_decl.service}); it goes only in "
          f"{token_decl.destination}")
    if expires and testing:
        print(f"expires {expires}: a consent screen in Testing gives refresh tokens that last "
              f"{_TESTING_REFRESH_DAYS} days, so run this again before then")
    elif expires:
        print(f"expires {expires}, as Google reported")
    else:
        print("no expiry recorded: Google reported none (pass --testing while the consent "
              "screen is in Testing)")
    print(f"Restart the program you use to access your AI, so CoreForged reads the new token. CoreForged sees the "
          f"token only when it runs as the caller {args.grant}, which COREFORGED_CALLER names (or "
          f"KEYRING_DEFAULT_CALLER, when COREFORGED_CALLER isn't set). To set it, run coreforged-mcp init --caller "
          f"{args.grant}.")
    return 0


# --- keyring remove ------------------------------------------------------------------

def _command_in_brackets(name: str) -> str:
    """`` (coreforged-mcp keyring remove NAME)`` for a plain name, and nothing for one that isn't (held_names.remove_command)."""
    command = held_names.remove_command(name)
    return f" ({command})" if command else ""


def cmd_remove(args) -> int:
    """Take one secret off the ring, named exactly. Not gated by cfkr_intake_gate: removing a key
    lowers exposure. It edits the files the server reads today, in place, so no seed copy keeps it.

    Nothing brings a removed key back, so a person is asked first, at a real terminal: they type the key's name, and Enter
    alone keeps it. When stdin is not this process's own console (an agent's shell, a pipe, a test runner) it refuses before it
    asks, and nothing is removed. When stdin is the console, the question is shown there whatever stdout is (_console_answer), and
    only the name typed in answer removes the key. A program that holds a console, or code that runs as the owner, is not stopped
    here (see _ask_typed). The keyring_remove_secret tool has its own owner's yes. A name that isn't exact is refused below, before
    any question."""
    _require_terminal("Removing a key")
    if cfkr_remove.is_exact_name(args.name):
        _ask_typed(f"This removes the key '{args.name}' from your KeyRing: its value, its manifest entry and its grants. It "
                   f"can't be undone. To remove it, type the key's name, {args.name}, and press Enter. To keep it, press "
                   "Enter alone: ", args.name, "nothing was removed")
    store, _ = _store_path()
    manifest, _ = _state_path("secret_manifest.json")
    perms, _ = _state_path("permissions.json")
    try:
        done = cfkr_remove.remove_secret(args.name, store=store, manifest=manifest, permissions=perms,
                                         ledger=_ledger_path(), agent="intake", via="cli")
    except cfkr_remove.RemoveRefused as e:
        raise IntakeError(str(e)) from None
    name = done["secret"]
    if done.get("record_finished"):  # a repeat run: the name was off the ring, and its record is now finished
        print(f"'{name}' was already off the KeyRing. It is now on the KeyRing's list of removed keys: "
              f"{held_names.path()}")
        return 0
    if done["store"]:
        print(f"removed '{name}' from the KeyRing store (encrypted): {store}")
    else:
        print(f"'{name}' was not in the KeyRing store ({store})")
    if done["manifest_entry"]:
        print(f"removed its manifest entry: {manifest}")
    if done["grants"]:
        print(f"removed its grants to: {', '.join(done['grants'])}")
    if done["callers_removed"]:
        noun = "caller" if len(done["callers_removed"]) == 1 else "callers"
        print(f"removed the {noun} left with no keys: {', '.join(done['callers_removed'])}")
    if done.get("held_record_steps"):  # running the command again can't finish it: the list is put right first
        print(f"warning: '{name}' is removed. If it is ever added back, the KeyRing won't ask you first, because "
              f"{done['held_record_steps']}{held_names.then_remove_again(name)}", file=sys.stderr)
    elif done.get("held_record"):
        print(f"warning: '{name}' is removed. If it is ever added back, the KeyRing won't ask you first, because its "
              f"list of removed keys could not be updated: {done['held_record']}\nTo finish, run the same command again"
              + (f":\n    {held_names.remove_command(name)}" if held_names.remove_command(name) else "."), file=sys.stderr)
    if not done["ledgered"]:
        print(f"warning: '{name}' is removed, but its line in the checkout ledger "
              f"({_ledger_path()}) could not be written.", file=sys.stderr)
    if done["backups"]:
        print(f"warning: {done['backups']} holds copies of the store from a master key rotation, which may "
              f"still hold '{name}'; delete them to finish the removal.", file=sys.stderr)
    print("Restart the program you use to access your AI, so CoreForged forgets the removed key.")
    return 0


# --- keyring revoke-grant ------------------------------------------------------------

def _grant_held(doc: dict, principal: str, name: str) -> bool:
    grants = doc.get(principal)
    return isinstance(grants, list) and name in grants


def _no_grant_to_take_back(principal: str, name: str, alias: str) -> int:
    print(f"'{principal}' holds no grant to '{name}'{alias}; nothing was changed.")
    return 0


def cmd_revoke_grant(args) -> int:
    """Take back one grant: the secret ``args.name`` leaves the grants of the caller ``args.grant``. Nothing else changes.
    The secret's value, its manifest entry, every other grant of it and the caller's other keys stay as they were.

    Like `remove` it lowers exposure, so cfkr_intake_gate does not gate it, and it edits the grants the server reads today,
    in place. The server reads the grants on every call, so nothing is restarted and no line says so. A grant nobody holds
    changes nothing, not even the file. A caller this leaves with no key is dropped in the same write, as `remove` drops
    it (cfkr_remove._drop_emptied_callers). It takes back a grant `add` now refuses, such as one named after its own
    secret, which an older KeyRing made. The secret and the caller are named exactly: a pattern is never read as one."""
    name, caller = args.name, args.grant
    if not _NAME.match(name):
        raise IntakeError(f"'{name}' is not a secret name (letters, digits, '.', '_' and '-').")
    if not _CALLER.match(caller):
        raise IntakeError(f"'{caller}' is not a caller name.")
    principal = _caller_principal(caller)
    alias = f" (the launch name '{caller}' maps to it)" if principal != caller else ""
    path, _ = _state_path("permissions.json")
    if not _grant_held(_read_json(path), principal, name):  # before the lock, which makes the keyring folder
        return _no_grant_to_take_back(principal, name, alias)
    import cfkr_crypto as crypto
    with crypto.records_lock():
        perms = _read_json(path)  # read again under the lock: a removal may have taken it while this waited
        if not _grant_held(perms, principal, name):
            return _no_grant_to_take_back(principal, name, alias)
        handle = _open_ledger()  # before anything is written: no ledger line, no change
        try:
            perms[principal] = [g for g in perms[principal] if g != name]
            dropped = cfkr_remove._drop_emptied_callers(perms, [principal])
            _write_json(path, perms)
        except BaseException:
            handle.close()
            raise
    _ledger_write(handle, {"status": "grant_revoked", "agent": "intake", "secret": name, "via": "cli", "grant": principal})
    print(f"took back the grant of '{name}' from '{principal}'{alias}")
    if dropped:
        print(f"removed the caller left with no keys: {principal}")
    print(f"'{name}' and its other grants are as they were.")
    return 0


def _network_declarations(signed: list[str]) -> list[tuple[str, str]]:
    """(adapter identity, what it does) for each name a just-signed adapter uses to point its CLI elsewhere: each
    proxy, CA-bundle, host or endpoint value it pins in env_mapping, shown as it is signed, and each such name it
    declares in inherit_env, which validate refuses."""
    import cfkr_cli_bridge as cli_bridge
    traffic = "It decides where that CLI's traffic goes, or which certificates it trusts."
    host = "It decides which host or endpoint that CLI talks to."
    found = []
    for identity in signed:
        if not identity.startswith("cli_adapters/"):
            continue
        try:
            with open(os.path.join(cli_adapters.user_adapter_dir(), identity.split("/", 1)[1]),
                      encoding="utf-8-sig") as f:
                cfg = json.load(f)
            declared = cfg.get("inherit_env") or []
            mapped = list(cfg.get("env_mapping") or {})
        except (OSError, ValueError, AttributeError, TypeError):
            continue
        for n in declared if isinstance(declared, list) else []:
            if cli_bridge.network_name(n) or cli_bridge.points_elsewhere(n):
                found.append((identity, f"declares {n} in inherit_env, which the KeyRing refuses: a value from "
                                        "its environment can be changed through the launch config. Pin the value "
                                        "in env_mapping."))
        values = cfg.get("env_mapping") if isinstance(cfg.get("env_mapping"), dict) else {}
        for n in mapped:
            why = traffic if cli_bridge.network_name(n) else host if cli_bridge.points_elsewhere(n) else None
            if why:
                found.append((identity, f"sets {n} to {_shown(values.get(n))} for its CLI. {why}"))
    return found


def _shown(value) -> str:
    """A pinned value as sign-control shows it: whole, but a password in a URL's userinfo is starred."""
    return re.sub(r"(//[^/:@\s]+):[^@/\s]*@", r"\1:***@", value) if isinstance(value, str) else repr(value)


def _require_still_there(path: str, identity: str) -> None:
    """Refuse (IntakeError) a control file the KeyRing signed that has changed or gone, as the server does when it reads
    the same file. Read as it is on disk, an edit steers the command (a caller map sends a grant to another seat, a
    caller file hides a caller), and putting the signed bytes back would make everything verify. Read as absent, a file
    that has gone would be the built-in default (the caller file) or no map (the caller names), and the command would
    write over what that dropped. A file the KeyRing never wrote, and a ring it never signed, read as they always did."""
    import cfkr_control_signing as control_signing
    try:
        control_signing.verify(path, identity)
        control_signing.require_present(path, identity)
    except control_signing.ControlFileRefused as e:
        raise IntakeError(str(e)) from None


def _aliases_path() -> str:
    """The caller map the KeyRing reads, once it is known not to have changed or gone since it was signed."""
    path = resolve_path("caller_aliases.json", _KEYRING_DIR)
    _require_still_there(path, "caller_aliases.json")
    return path


def _callers_doc() -> tuple[str, dict]:
    """(path, {"default", "standing"}) of the KeyRing's caller file; no file means the default caller "default", unless
    the KeyRing signed one that has changed or gone, which is refused."""
    path = os.path.join(user_keyring_dir(), "callers.json")
    _require_still_there(path, "callers.json")
    doc = {"default": "default", "standing": [], "until": {}}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            doc.update({k: v for k, v in data.items() if k in doc})
    except (OSError, ValueError):
        pass
    if not isinstance(doc["standing"], list):
        doc["standing"] = []
    if not isinstance(doc["until"], dict):
        doc["until"] = {}
    return path, doc


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


_DURATION = re.compile(r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")
_MAX_FOR = datetime.timedelta(days=366)


def _parse_duration(text) -> datetime.timedelta:
    """A time like 8h, 30m, 2d or 1h30m, more than none and at most a year."""
    match = _DURATION.fullmatch((text or "").strip().lower())
    if not match or not any(match.groups()):
        raise IntakeError(f"--for takes a time like 8h, 30m, 2d or 1h30m, not '{text}'; nothing was changed.")
    days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
    span = datetime.timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)
    if not datetime.timedelta(0) < span <= _MAX_FOR:
        raise IntakeError(f"--for takes a time more than none and at most {_MAX_FOR.days} days; nothing was changed.")
    return span


def _left(until, now: datetime.datetime) -> str:
    """How sign-control shows a standing caller's time: no limit, the time left, or when it ran out."""
    if until is None:
        return "no limit"
    try:
        end = datetime.datetime.fromisoformat(until)
    except (TypeError, ValueError):
        return "a time limit that can't be read, so it counts as run out"
    end = end if end.tzinfo else end.replace(tzinfo=datetime.timezone.utc)
    shown = end.strftime("%Y-%m-%d %H:%M UTC")
    if now >= end:
        return f"time ran out at {shown}"
    minutes = int((end - now).total_seconds() // 60)
    return f"{minutes // 60}h {minutes % 60}m left, until {shown}"


def _caller_principal(name) -> str:
    name = (name or "").strip()
    if not name or any(c.isspace() for c in name):
        raise IntakeError("name the caller exactly, as the launch configuration names it; nothing was changed.")
    return principal_for(name, _aliases_path())


def cmd_set_caller(args) -> int:
    """Make a caller the KeyRing's default, at a real terminal only: the caller a launch may name without asking."""
    _CALLER_ASKS["set-caller"](args)  # asks the typed answer here too, so no entry point skips it; once per command
    _require_terminal("changing the KeyRing's default caller")
    path, doc = _callers_doc()
    doc["default"] = _caller_principal(args.name)
    _write_json(path, doc)
    print(f"The KeyRing's default caller is now '{doc['default']}'.")
    return 0


def cmd_allow_caller(args) -> int:
    """Make a caller standing, at a real terminal only: a launch that names it gets its keys, for good or, with
    --for, until a set time by the system clock."""
    _CALLER_ASKS["allow-caller"](args)
    _require_terminal("letting a launch use another caller's keys")
    duration = getattr(args, "duration", None)
    span = _parse_duration(duration) if duration is not None else None
    path, doc = _callers_doc()
    caller = _caller_principal(args.name)
    if caller not in doc["standing"]:
        doc["standing"].append(caller)
    if span is None:
        doc["until"].pop(caller, None)
    else:
        doc["until"][caller] = (_now() + span).isoformat(timespec="seconds")
    _write_json(path, doc)
    limit = _left(doc["until"][caller], _now()) if span is not None else "with no time limit"
    print(f"'{caller}' is a standing caller ({limit}): a launch that names it gets its keys. "
          f"End that sooner with: coreforged-mcp keyring revoke-caller {caller}")
    return 0


def cmd_revoke_caller(args) -> int:
    """End a caller's standing yes, at a real terminal only."""
    _CALLER_ASKS["revoke-caller"](args)
    _require_terminal("stopping a launch from using another caller's keys")
    path, doc = _callers_doc()
    caller = _caller_principal(args.name)
    if caller not in doc["standing"]:
        print(f"'{caller}' is not a standing caller; nothing was changed.")
        return 0
    doc["standing"] = [c for c in doc["standing"] if c != caller]
    doc["until"].pop(caller, None)
    _write_json(path, doc)
    print(f"'{caller}' is no longer a standing caller.")
    return 0


def cmd_sign_control(args) -> int:
    """Sign (or re-sign) the KeyRing's own control files, at a real terminal only.

    The grants, host bindings, caller map and CLI adapters are plain JSON the server re-reads on
    every call; signing them lets the KeyRing refuse an edit made on disk. This is the one way to
    bless an edit and the way back from a refusal, so it is gated to a person at a terminal: a run
    with no person at a real terminal (an agent's shell, a pipe) is refused.
    """
    import cfkr_control_signing as control_signing
    _require_terminal("re-signing the KeyRing control files")
    # A list of removed keys that is gone is started again, empty, by the re-sign: the question says that it is gone, then
    # what the re-sign does about it, before it asks.
    forgets = ("The KeyRing's list of removed keys is missing. " + held_names.STARTS_EMPTY + " "
               if held_names.is_lost() else "")
    _ask_typed("Signing makes the KeyRing trust its control files exactly as they are now, whatever changed them. "
               f"{forgets}Sign only right after a change you made yourself. To sign them, type sign and press Enter. To "
               "stop, press Enter alone: ", "sign", "nothing was signed")
    try:
        signed = control_signing.resign(require_terminal=False)  # the terminal was just checked
    except control_signing.ControlFileRefused as e:
        raise IntakeError(str(e)) from None
    if signed:
        print("Signed the KeyRing control files:")
        for identity in signed:
            print(f"  {identity}")
        for identity, what in _network_declarations(signed):
            print(f"  Warning: {identity} {what}")
        callers, now = _callers_doc()[1], _now()
        print(f"Default caller: {callers['default']}. Standing callers: {', '.join(callers['standing']) or 'none'}.")
        for caller in callers["standing"]:
            print(f"  {caller}: {_left(callers['until'].get(caller), now)}")
        print("Any later edit to one of these is refused until you re-sign it here.")
    else:
        print("No KeyRing control files are present to sign yet.")
    return 0


def _ask_about_a_caller(what: str, does):
    """What a caller command asks before it touches the caller file: the terminal, as the command itself checks it, then
    the caller's name typed at the console. ``does`` says what the command will do, for the question. It runs outside
    the records' lock, which is never held across a prompt."""
    def ask(args) -> None:
        if getattr(args, "asked", False):  # asked already, outside the lock: a person is asked once per command
            return
        _require_terminal(what)
        if getattr(args, "duration", None) is not None:
            _parse_duration(args.duration)
        _caller_principal(args.name)  # a name that can't be a caller is refused before anyone is asked about it
        _callers_doc()  # and so is a caller file that has gone since it was signed
        name = args.name.strip()
        _ask_typed(f"Type the caller's name, {name}, and press Enter to {does(args)}. To stop, press Enter alone: ",
                   name, "nothing was changed")
        args.asked = True
    return ask


_CALLER_ASKS = {
    "set-caller": _ask_about_a_caller("changing the KeyRing's default caller",
                                      lambda a: "make it the KeyRing's default caller"),
    "allow-caller": _ask_about_a_caller(
        "letting a launch use another caller's keys",
        lambda a: "let a launch that names it use its keys" + (f" for {a.duration}" if getattr(a, "duration", None)
                                                              else " with no time limit")),
    "revoke-caller": _ask_about_a_caller("stopping a launch from using another caller's keys",
                                         lambda a: "no longer let a launch that names it use its keys"),
}


def _under_records_lock(func, ask=None):
    """``func``, run while it holds the records' lock, so the caller file is read, changed and written by one writer
    at a time. ``ask`` runs first, outside the lock (_ask_about_a_caller)."""
    def run(args):
        import cfkr_crypto as crypto
        if ask is not None:
            ask(args)
        if not os.path.isdir(user_keyring_dir()):  # no caller file yet, and the lock would make the folder
            return func(args)
        with crypto.records_lock():
            return func(args)
    run.__doc__ = func.__doc__
    return run


# The caller commands as the command line runs them: asked first, then done under the records' lock. `coreforged-mcp
# keyring set-caller` reaches these, as this module's own entry point does, so neither skips the typed answer.
run_set_caller = _under_records_lock(cmd_set_caller, _CALLER_ASKS["set-caller"])
run_allow_caller = _under_records_lock(cmd_allow_caller, _CALLER_ASKS["allow-caller"])
run_revoke_caller = _under_records_lock(cmd_revoke_caller, _CALLER_ASKS["revoke-caller"])


def standing_at_init(caller: str) -> str:
    """`init --caller` at a real terminal: make ``caller`` a standing caller in the same command, so the first key granted
    to it works with no second command (allow-caller). It asks what allow-caller asks, after the same terminal check, and makes
    the caller standing only when the caller's name is typed in answer at this process's own console. When stdin is not that console
    (a pipe, an agent's shell, a test runner) nothing is asked or changed. It doesn't tell a person from a program that holds the
    console, and it doesn't stop code that runs as the owner (see _ask_typed). Returns "standing", "not asked" (no console on
    stdin) or "declined" (asked, and the answer was Enter alone or other text, or a signed control file has changed). Removing the
    caller's last key never undoes this: the standing record is the caller file's, and removal only edits the grants."""
    if not _stdin_is_terminal():
        return "not asked"
    try:
        run_allow_caller(argparse.Namespace(name=caller, duration=None))
    except IntakeError:
        return "declined"
    return "standing"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m coreforged_mcp.plugins.keyring.intake",
        description="Add a secret to the KeyRing and grant it to a caller. "
                    "The value is never printed.")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="add (or --replace) a secret and grant it")
    add.add_argument("name", help="the secret's name, e.g. example-service-sa-key")
    source = add.add_mutually_exclusive_group(required=True)
    source.add_argument("--from-file", help="file holding the value (UTF-8 text)")
    source.add_argument("--prompt", action="store_true",
                        help="type or paste the value at a hidden prompt (a real terminal only)")
    source.add_argument("--from-clipboard", action="store_true",
                        help="read the value from the clipboard, then clear it (a real terminal only)")
    source.add_argument("--prompt-secret", action="store_true",
                        help="with --client-id: type or paste the OAuth client's secret at a hidden prompt")
    add.add_argument("--client-id", help="the Google Ads OAuth client's ID, for a client Google no longer lets you "
                                         "download as JSON (its secret goes at the --prompt-secret prompt)")
    add.add_argument("--grant", required=True, help="the caller (COREFORGED_CALLER) that may use it")
    add.add_argument("--service", help="service recorded in the manifest (default: the CLI "
                                       "adapter that uses this secret, else 'unknown')")
    add.add_argument("--description", help="description recorded in the manifest")
    add.add_argument("--replace", action="store_true", help="overwrite a secret already on the ring")
    add.set_defaults(func=cmd_add)
    oauth = sub.add_parser("oauth", help="consent in the browser; the refresh token goes to the ring")
    oauth.add_argument("provider", choices=_OAUTH_PROVIDERS)
    oauth.add_argument("--grant", required=True, help="the caller (COREFORGED_CALLER) that may use it")
    oauth.add_argument("--testing", action="store_true",
                       help="the consent screen is in Testing: record the token's 7-day expiry")
    oauth.add_argument("--timeout", type=int, default=300,
                       help="seconds to wait for the consent (30-1800, default 300)")
    oauth.add_argument("--no-browser", action="store_true",
                       help="print the consent address instead of opening a browser")
    oauth.add_argument("--account", help="the Google account you will sign in with (asked here when left out)")
    oauth.add_argument("--paste", action="store_true",
                       help="finish in a browser on another computer: sign in there, then paste the address it ends on")
    oauth.add_argument("--diagnosis", help="after a sign-in that did not finish: what went wrong and what is different now")
    oauth.set_defaults(func=cmd_oauth)
    remove = sub.add_parser("remove", help="remove one secret from the ring by its exact name")
    remove.add_argument("name", help="the exact name of the secret to remove; patterns are never accepted")
    remove.set_defaults(func=cmd_remove)
    revoke_grant = sub.add_parser("revoke-grant", help="take back one secret's grant from one caller; the secret stays")
    revoke_grant.add_argument("name", help="the exact name of the secret whose grant is taken back")
    revoke_grant.add_argument("--grant", required=True, help="the caller (COREFORGED_CALLER) that loses its grant of it")
    revoke_grant.set_defaults(func=cmd_revoke_grant)
    signc = sub.add_parser("sign-control",
                           help="sign (or re-sign) the KeyRing's own control files (a real terminal only)")
    signc.set_defaults(func=cmd_sign_control)
    for command, func in (("set-caller", run_set_caller), ("allow-caller", run_allow_caller),
                          ("revoke-caller", run_revoke_caller)):
        caller_cmd = sub.add_parser(command, help=func.__doc__.splitlines()[0])
        caller_cmd.add_argument("name")
        if command == "allow-caller":
            caller_cmd.add_argument("--for", dest="duration", metavar="DURATION",
                                    help="keep the yes only this long, such as 8h, 30m or 2d")
        caller_cmd.set_defaults(func=func)
    listing = sub.add_parser("list", help="list the keys on the ring: names, who may use each, when each was added "
                                         "(never a value)")
    listing.set_defaults(func=cmd_list)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except IntakeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    # This command line is a person at a terminal, as every `coreforged-mcp` subcommand but `run` is (cfmcp_cli.main),
    # so the ledger lines it writes say "cli". It's set here and not in main(), so code that calls main() in its own
    # process keeps its own label.
    import coreforged_mcp
    coreforged_mcp._route = "cli"
    raise SystemExit(main())
