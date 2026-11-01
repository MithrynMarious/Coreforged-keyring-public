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
- Linux: the Secret Service, if the optional ``keyring`` package is installed.
  It is NOT a hard dependency; when it is absent the caller falls back to the
  key file with a loud warning (see cfkr_crypto).

Every backend exposes the same three operations for one named secret -- get,
set, delete -- and raises :class:`KeyStoreError` on failure, never silently.
``get`` returns ``None`` only when the item is genuinely absent, so a caller can
tell "no key yet" from "the keystore is broken" and never deletes the one copy
of a key it could not read back. ``get_master_key_store`` returns ``None`` when
no OS keystore is usable, and the caller keeps the key in a file instead -- the
master key is never lost to a keystore that is not there.
"""
from __future__ import annotations

import os
import sys
import logging

log = logging.getLogger("keyring.keystore")

# The account/label the master key is stored under in every backend. Used as the
# Keychain/Secret-Service account name and the DPAPI blob's file name.
MASTER_KEY_ACCOUNT = "master_key"
_SERVICE = "coreforged-keyring"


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

class _KeychainKeyStore:
    """macOS login Keychain through the ``security`` tool. Best-effort: not
    tested on this (Windows) machine."""

    kind = "keychain"

    def get(self, name: str) -> bytes | None:
        import subprocess
        try:
            p = subprocess.run(["security", "find-generic-password", "-s", _SERVICE, "-a", name, "-w"],
                               capture_output=True, timeout=15)
        except Exception as e:
            raise KeyStoreError(f"the Keychain could not be queried ({type(e).__name__})") from e
        if p.returncode != 0:
            return None  # errSecItemNotFound (44) and anything else -> treat as absent; caller keeps the file
        out = p.stdout.decode("utf-8", "replace").strip()
        return out.encode("ascii") if out else None

    def set(self, name: str, value: bytes) -> None:
        import subprocess
        try:
            p = subprocess.run(["security", "add-generic-password", "-s", _SERVICE, "-a", name,
                                "-w", value.decode("ascii"), "-U"], capture_output=True, timeout=15)
        except Exception as e:
            raise KeyStoreError(f"the Keychain could not be written ({type(e).__name__})") from e
        if p.returncode != 0:
            raise KeyStoreError("the Keychain refused the master key (security add-generic-password)")

    def delete(self, name: str) -> None:
        import subprocess
        try:
            subprocess.run(["security", "delete-generic-password", "-s", _SERVICE, "-a", name],
                           capture_output=True, timeout=15)
        except Exception as e:
            raise KeyStoreError(f"the Keychain item could not be removed ({type(e).__name__})") from e


# --- Linux: the Secret Service via the optional `keyring` package ------------

class _SecretServiceKeyStore:
    """Linux Secret Service through the optional ``keyring`` package. Best-effort
    and only used when ``keyring`` imports; otherwise the caller keeps the file."""

    kind = "secretservice"

    def __init__(self):
        import keyring  # noqa: F401  (raises ImportError if the optional package is absent)
        self._keyring = keyring

    def get(self, name: str) -> bytes | None:
        try:
            v = self._keyring.get_password(_SERVICE, name)
        except Exception as e:
            raise KeyStoreError(f"the Secret Service could not be queried ({type(e).__name__})") from e
        return v.encode("ascii") if v else None

    def set(self, name: str, value: bytes) -> None:
        try:
            self._keyring.set_password(_SERVICE, name, value.decode("ascii"))
        except Exception as e:
            raise KeyStoreError(f"the Secret Service could not be written ({type(e).__name__})") from e

    def delete(self, name: str) -> None:
        try:
            self._keyring.delete_password(_SERVICE, name)
        except Exception as e:
            raise KeyStoreError(f"the Secret Service item could not be removed ({type(e).__name__})") from e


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
            return _KeychainKeyStore()
        if forced == "secretservice" or (not forced and sys.platform.startswith("linux")):
            return _SecretServiceKeyStore()
    except (KeyStoreError, ImportError, OSError) as e:
        log.warning("no OS keystore available (%s); the master key will be kept in a file", type(e).__name__)
        return None
    return None
