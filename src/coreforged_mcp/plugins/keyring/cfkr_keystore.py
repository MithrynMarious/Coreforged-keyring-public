"""The OS keystore that holds the KeyRing's master key.

The master key that encrypts the secret store used to sit in a plain file beside
the store (``~/.coreforged/keyring/.master_key``), so any process running as the
buyer -- a prompt-injected agent's own shell included -- could read the key and
decrypt every secret with a three-line script. This module moves the key into
the operating system's own protected store:

- Windows: DPAPI (``CryptProtectData``/``CryptUnprotectData``, user scope) via
  ``ctypes``. No new dependency. The protected blob is kept under LocalAppData,
  not under ``~/.coreforged``, and reading it yields ciphertext only -- the key
  cannot be recovered without a call to the OS crypto API as the same user.
- macOS: the login Keychain through the ``security`` tool. No new dependency.
- Linux: the Secret Service via libsecret's ``secret-tool`` (a subprocess, no
  Python dependency). When no Service answers the caller falls back to the key
  file, with a warning (see cfkr_crypto).

Every backend exposes the same three operations for one named secret -- get,
set, delete -- and raises :class:`KeyStoreError` on failure, never silently.
``get`` returns ``None`` only when the item is genuinely absent, so a caller can
tell "no key yet" from "the keystore is broken" and never deletes the one copy
of a key it could not read back. ``get_master_key_store`` returns ``None`` when
no OS keystore is usable, and the caller keeps the key in a file instead -- the
master key is never lost to a keystore that is not there.

The OS store keeps the key out of a file anyone can read. It still serves any
process running as the same user, so it doesn't stop code that already runs as
the buyer (guides/keyring/RUN_CLI.md, "Process-level trust").
"""
from __future__ import annotations

import os
import sys
import logging

log = logging.getLogger("keyring.keystore")

# The account and service the master key is stored under in every backend (the Keychain/Secret-Service
# account and service, and the DPAPI blob's file name). Overridable by env so a self-check or test can
# use a throwaway namespace and never read, overwrite, or delete the real KeyRing's key: the Keychain
# and Secret Service are system-wide, not isolated by HOME, so a check that used the real names would
# clobber a buyer's key on the machine it runs on. Production leaves both unset and gets the defaults.
MASTER_KEY_ACCOUNT = os.environ.get("COREFORGED_KEYSTORE_ACCOUNT") or "master_key"
_SERVICE = os.environ.get("COREFORGED_KEYSTORE_SERVICE") or "coreforged-keyring"

_warned_no_backend = set()  # backend kinds already warned about this process, so the fallback line logs once each


def _warn_no_backend_once(kind: str) -> None:
    """One WARNING per backend-kind per process when no OS keystore answers and the key stays in a file.
    Names no key and no path, so a sandboxed box isn't flooded on every KeyRing call."""
    if kind in _warned_no_backend:
        return
    reason = {"keychain": "no default keychain is reachable",
              "secretservice": "no Secret Service is reachable"}.get(kind, "no OS keystore is reachable")
    log.warning("%s; keeping the KeyRing master key in a file", reason)
    _warned_no_backend.add(kind)


class KeyStoreError(Exception):
    """A keystore is present but the operation on it failed (write refused,
    protected blob unreadable, backend error). Never raised for a genuinely
    absent item: that is ``get`` returning ``None``."""


# --- helpers -----------------------------------------------------------------

def _within(path: str, parent: str) -> bool:
    try:
        p = os.path.normcase(os.path.abspath(path))
        base = os.path.normcase(os.path.abspath(parent))
    except (OSError, ValueError):
        return False
    return p == base or p.startswith(base + os.sep)


def _safe_name(name: str) -> str:
    """A file-name-safe form of ``name`` for the DPAPI blob. The only name used
    is a constant, but keep it defensive."""
    return "".join(c if (c.isalnum() or c in "-_.") else "_" for c in name) or "secret"


# --- Windows: DPAPI ----------------------------------------------------------

def _windows_blob_dir() -> str:
    """Where the DPAPI-protected blob is kept. An explicit override wins (tests,
    power users); otherwise LocalAppData, derived from HOME when the real
    LocalAppData is not under this (possibly redirected) home so a test's
    scratch home keeps the blob inside its own tree. Never ``~/.coreforged``:
    a script that only reads there must not find the key material at all."""
    override = os.environ.get("COREFORGED_KEYSTORE_DIR")
    if override:
        return os.path.join(override, "CoreForged", "Keyring")
    home = os.path.expanduser("~")
    local = os.environ.get("LOCALAPPDATA")
    if local and _within(local, home):
        base = local
    else:
        base = os.path.join(home, "AppData", "Local")
    return os.path.join(base, "CoreForged", "Keyring")


class _DpapiKeyStore:
    """Windows DPAPI. The named secret is DPAPI-protected (user scope) and the
    resulting blob written to a file under LocalAppData. Only the same user on
    the same machine can unprotect it, so reading the file gives ciphertext."""

    kind = "dpapi"

    def __init__(self):
        self._protect, self._unprotect = _load_dpapi()  # raises if unavailable

    def _path(self, name: str) -> str:
        return os.path.join(_windows_blob_dir(), _safe_name(name) + ".bin")

    def get(self, name: str) -> bytes | None:
        path = self._path(name)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "rb") as f:
                blob = f.read()
            return self._unprotect(blob)
        except KeyStoreError:
            raise
        except Exception as e:  # a present-but-unreadable blob is an error, not "absent"
            raise KeyStoreError(f"the protected master key could not be read ({type(e).__name__})") from e

    def set(self, name: str, value: bytes) -> None:
        path = self._path(name)
        try:
            blob = self._protect(bytes(value))
            d = os.path.dirname(path)
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "wb", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except KeyStoreError:
            raise
        except Exception as e:
            raise KeyStoreError(f"the master key could not be protected ({type(e).__name__})") from e

    def delete(self, name: str) -> None:
        path = self._path(name)
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception as e:
            raise KeyStoreError(f"the protected master key could not be removed ({type(e).__name__})") from e


_dpapi_cache = None


def _load_dpapi():
    """Return ``(protect, unprotect)`` bound to crypt32, or raise KeyStoreError.
    Imported lazily and only on Windows so this module loads everywhere."""
    global _dpapi_cache
    if _dpapi_cache is not None:
        return _dpapi_cache
    if os.name != "nt":
        raise KeyStoreError("DPAPI is Windows-only")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    protect_fn = crypt32.CryptProtectData
    protect_fn.argtypes = [ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(DATA_BLOB),
                           ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    protect_fn.restype = wintypes.BOOL
    unprotect_fn = crypt32.CryptUnprotectData
    unprotect_fn.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(DATA_BLOB),
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
    unprotect_fn.restype = wintypes.BOOL
    local_free = kernel32.LocalFree
    local_free.argtypes = [wintypes.HLOCAL]
    local_free.restype = wintypes.HLOCAL

    ui_forbidden = 0x01
    descr = "coreforged-keyring-master-key"

    def _in_blob(data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _out_bytes(blob) -> bytes:
        return ctypes.string_at(blob.pbData, int(blob.cbData))

    def protect(data: bytes) -> bytes:
        blob_in, _buf = _in_blob(data)
        blob_out = DATA_BLOB()
        ok = protect_fn(ctypes.byref(blob_in), descr, None, None, None, ui_forbidden, ctypes.byref(blob_out))
        if not ok:
            raise KeyStoreError(f"CryptProtectData failed: {ctypes.WinError(ctypes.get_last_error())}")
        try:
            return _out_bytes(blob_out)
        finally:
            local_free(blob_out.pbData)

    def unprotect(blob: bytes) -> bytes:
        blob_in, _buf = _in_blob(blob)
        blob_out = DATA_BLOB()
        ok = unprotect_fn(ctypes.byref(blob_in), None, None, None, None, ui_forbidden, ctypes.byref(blob_out))
        if not ok:
            raise KeyStoreError(f"CryptUnprotectData failed: {ctypes.WinError(ctypes.get_last_error())}")
        try:
            return _out_bytes(blob_out)
        finally:
            local_free(blob_out.pbData)

    _dpapi_cache = (protect, unprotect)
    return _dpapi_cache


# --- macOS: the login Keychain via `security` --------------------------------

def _keychain_path() -> str | None:
    """An explicit login keychain to target, or None to use the default. A self-check sets
    COREFORGED_KEYSTORE_KEYCHAIN so `security` works under a throwaway HOME (which has no default
    keychain); production leaves it unset. Read at call time. A path with whitespace is refused, so the
    value never needs quoting inside `security -i` and the key still never appears in argv."""
    path = os.environ.get("COREFORGED_KEYSTORE_KEYCHAIN")
    if path and any(c.isspace() for c in path):
        raise KeyStoreError("COREFORGED_KEYSTORE_KEYCHAIN must not contain whitespace")
    return path or None


class _KeychainKeyStore:
    """macOS login Keychain through the ``security`` tool. Selected only when a keychain is reachable
    (see _keychain_available), so no write hangs on a Keychain dialog. Not tested on this machine."""

    kind = "keychain"

    def get(self, name: str) -> bytes | None:
        import subprocess
        argv = ["security", "find-generic-password", "-s", _SERVICE, "-a", name, "-w"]
        keychain = _keychain_path()
        if keychain:
            argv.append(keychain)
        try:
            p = subprocess.run(argv, capture_output=True, timeout=15)
        except Exception as e:
            raise KeyStoreError(f"the Keychain could not be queried ({type(e).__name__})") from e
        if p.returncode != 0:
            return None  # errSecItemNotFound (44) and anything else -> treat as absent; caller keeps the file
        out = p.stdout.decode("utf-8", "replace").strip()
        return out.encode("ascii") if out else None

    def set(self, name: str, value: bytes) -> None:
        import subprocess
        # The key goes in on stdin, to `security -i` (interactive mode reads commands from stdin), so it
        # is never in this process's argv and can't be read from the process list while the call runs.
        # The service, account and (optional) keychain are not secret. `-w <value>` takes a required
        # argument, so a value that begins with '-' is taken as the password, not parsed as a flag.
        keychain = _keychain_path()
        suffix = f" {keychain}" if keychain else ""
        command = f"add-generic-password -s {_SERVICE} -a {name} -U -w {value.decode('ascii')}{suffix}\n"
        try:
            p = subprocess.run(["security", "-i"], input=command.encode("utf-8"),
                               capture_output=True, timeout=15)
        except Exception as e:
            raise KeyStoreError(f"the Keychain could not be written ({type(e).__name__})") from e
        if p.returncode != 0:
            raise KeyStoreError("the Keychain refused the master key (security add-generic-password)")

    def delete(self, name: str) -> None:
        import subprocess
        argv = ["security", "delete-generic-password", "-s", _SERVICE, "-a", name]
        keychain = _keychain_path()
        if keychain:
            argv.append(keychain)
        try:
            subprocess.run(argv, capture_output=True, timeout=15)
        except Exception as e:
            raise KeyStoreError(f"the Keychain item could not be removed ({type(e).__name__})") from e


def _keychain_available() -> bool:
    """True when a keychain is reachable without raising a dialog, so a write won't hang. With an
    explicit keychain (COREFORGED_KEYSTORE_KEYCHAIN) just check the file exists; otherwise ask
    `security default-keychain`, which answers rc 0 when there is a default and rc 1 at once when there
    is none (a redirected or throwaway HOME, a sandboxed agent, a service account). No write is
    attempted either way, so no Keychain dialog appears."""
    import subprocess
    keychain = _keychain_path()
    if keychain:
        return os.path.exists(keychain)
    try:
        p = subprocess.run(["security", "default-keychain"], capture_output=True, timeout=10)
    except Exception:
        return False
    return p.returncode == 0


# --- Linux: the Secret Service via libsecret's `secret-tool` -----------------

class _SecretToolKeyStore:
    """Linux Secret Service through libsecret's ``secret-tool`` -- a subprocess, no Python dependency,
    the same shape as the macOS ``security`` backend. The Service encrypts the key under the login
    keyring; reading ~/.coreforged no longer yields it. Used only when ``secret-tool`` is installed
    and a Service answers; a headless box with no Service keeps the key in a file (see the selector)."""

    kind = "secretservice"

    def get(self, name: str) -> bytes | None:
        import subprocess
        try:
            p = subprocess.run(["secret-tool", "lookup", "service", _SERVICE, "account", name],
                               capture_output=True, timeout=15)
        except Exception as e:
            raise KeyStoreError(f"the Secret Service could not be queried ({type(e).__name__})") from e
        if p.returncode != 0:
            return None  # not found, or no Service -> caller keeps the file; never a destructive assumption
        return p.stdout or None

    def set(self, name: str, value: bytes) -> None:
        import subprocess
        # secret-tool reads the secret from stdin (input=), never argv; only the non-secret attributes
        # (service, account) are on the command line, so the key is not visible in the process list.
        try:
            p = subprocess.run(["secret-tool", "store", "--label=CoreForged KeyRing",
                                "service", _SERVICE, "account", name],
                               input=bytes(value), capture_output=True, timeout=15)
        except Exception as e:
            raise KeyStoreError(f"the Secret Service could not be written ({type(e).__name__})") from e
        if p.returncode != 0:
            raise KeyStoreError("the Secret Service refused the master key (secret-tool store)")

    def delete(self, name: str) -> None:
        import subprocess
        try:
            subprocess.run(["secret-tool", "clear", "service", _SERVICE, "account", name],
                           capture_output=True, timeout=15)
        except Exception as e:
            raise KeyStoreError(f"the Secret Service item could not be removed ({type(e).__name__})") from e


_secret_service_usable = None  # cached per process: None = not yet checked, else the result


def _gdbus_call(object_path: str, method: str, *args: str) -> str | None:
    """One non-prompting D-Bus call to the Secret Service via ``gdbus``; stdout, or None on any error.
    ReadAlias and a property read never create or unlock a collection, so they raise no dialog."""
    import subprocess
    try:
        p = subprocess.run(
            ["gdbus", "call", "--session", "--timeout", "5", "--dest", "org.freedesktop.secrets",
             "--object-path", object_path, "--method", method, *args],
            capture_output=True, timeout=10, text=True)
    except Exception:
        return None
    return p.stdout if p.returncode == 0 else None


def _secret_service_available() -> bool:
    """True only when ``secret-tool`` is installed AND there is an UNLOCKED default collection, checked
    once per process over D-Bus with ``gdbus`` -- never with ``secret-tool store``. Storing to probe
    would ask GNOME to create a keyring when none exists, or to unlock a locked one: a dialog an
    unattended agent can't answer and a buyer didn't expect. Instead we read the default collection and
    its Locked state, which never prompt. No default collection (a redirected/absent HOME, a sandbox or
    service account) or a locked one means the key stays in a file, at once, with no prompt. Needs
    ``gdbus`` (stock glib); without it we keep the key in a file rather than risk a dialog."""
    global _secret_service_usable
    if _secret_service_usable is not None:
        return _secret_service_usable
    import re
    import shutil
    _secret_service_usable = False
    if not (shutil.which("secret-tool") and shutil.which("gdbus")):
        return False
    alias = _gdbus_call("/org/freedesktop/secrets", "org.freedesktop.Secret.Service.ReadAlias", "default")
    if alias is None:
        return False
    match = re.search(r"objectpath '([^']*)'", alias)
    if not match or match.group(1) in ("", "/"):
        return False  # no default collection -> file, without a "create keyring" prompt
    locked = _gdbus_call(match.group(1), "org.freedesktop.DBus.Properties.Get",
                         "org.freedesktop.Secret.Collection", "Locked")
    if locked is None:
        return False
    _secret_service_usable = "true" not in locked.lower()  # locked -> file, without an unlock prompt
    return _secret_service_usable


# --- selection ---------------------------------------------------------------

def get_master_key_store():
    """The OS keystore for this platform, or ``None`` when none is usable (the
    caller then keeps the key in a file, with a warning). ``COREFORGED_MASTER_KEY_BACKEND``
    forces a choice: ``dpapi``, ``keychain``, ``secretservice`` or ``file`` (the
    last returns ``None``), for tests and for a buyer who needs to opt out."""
    forced = os.environ.get("COREFORGED_MASTER_KEY_BACKEND", "").strip().lower()
    if forced == "file":
        return None
    try:
        if forced == "dpapi" or (not forced and os.name == "nt"):
            return _DpapiKeyStore()
        if forced == "keychain" or (not forced and sys.platform == "darwin"):
            # Even when forced: probe first, so a redirected HOME with no default keychain falls back to
            # the file at once instead of a write that hangs on a dialog no agent can answer.
            if _keychain_available():
                return _KeychainKeyStore()
            _warn_no_backend_once("keychain")
            return None
        if forced == "secretservice" or (not forced and sys.platform.startswith("linux")):
            # Even when forced: only when a Service actually answers; otherwise the file (no lockout).
            if _secret_service_available():
                return _SecretToolKeyStore()
            _warn_no_backend_once("secretservice")
            return None
    except (KeyStoreError, ImportError, OSError) as e:
        log.warning("no OS keystore available (%s); the master key will be kept in a file", type(e).__name__)
        return None
    return None
