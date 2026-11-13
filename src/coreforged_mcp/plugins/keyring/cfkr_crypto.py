"""Fernet encryption at rest for the KeyRing secret store.

Secrets are encrypted with a machine-local master key kept in the operating
system's own protected store (Windows DPAPI, macOS Keychain, Linux Secret
Service) through cfkr_keystore, not in a file a process running as the buyer
could read. The key is generated on first write and never leaves the machine.
A master key written by an older release as a plain file is migrated into the
keystore on first use -- the file is removed only after the keystore returns
the same bytes, so a buyer is never left unable to decrypt an existing store.
When no OS keystore is available the key stays in the file, with a warning.

Plaintext .secrets.json files are auto-migrated to encrypted format on
first read.

The store knows its version and shrinks only on purpose. decrypt_store reads the
envelope's "v" and refuses one it doesn't know.
Every write goes through update_store, which re-reads the store under a lock and
applies only what its caller names.
"""

import base64
import contextlib
import errno
import hashlib
import json
import os
import sys
import logging
import time

# This module's own directory, so a sibling `import cfkr_keystore` resolves
# however cfkr_crypto was loaded (the gateway's bare import, the CLI's, or a
# test that loads it by file path). The server does the same for its own siblings.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cfkr_keystore import get_master_key_store, KeyStoreError, MASTER_KEY_ACCOUNT

log = logging.getLogger("keyring.crypto")

_MASTER_KEY_FILENAME = ".master_key"

# The newest store format this KeyRing reads and writes: the envelope's "v". An envelope with no
# "v" predates the field and is v1. No other version ships until a release that reads "v" and takes
# the store's lock has circulated, because older gateways do neither; and then only with a migration
# that leaves a file the previous gateway can open at the path it reads (AGENTS.md, "KeyRing store
# format").
STORE_VERSION = 1


def _master_key_path() -> str:
    return os.path.join(
        os.path.expanduser("~"), ".coreforged", "keyring", _MASTER_KEY_FILENAME
    )


def _ensure_dir(path: str):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)


def _restrict_file_permissions(path: str):
    """Restrict file to current user only — works on both Unix and Windows."""
    try:
        if os.name == "nt":
            import subprocess
            username = os.environ.get("USERNAME", "")
            if username:
                subprocess.run(
                    ["icacls", path, "/inheritance:r",
                     "/grant:r", f"{username}:(F)",
                     "/remove", "Everyone", "/remove", "BUILTIN\\Users"],
                    capture_output=True, timeout=10
                )
        else:
            os.chmod(path, 0o600)
    except OSError:
        pass


_WINDOWS = os.name == "nt"

# Everyone and BUILTIN\Users by their well-known SIDs: Windows translates the names, never the SIDs.
_OPEN_TO_ALL = ("*S-1-1-0", "*S-1-5-32-545")


def _token_sid() -> str:
    """The process token's own user SID as text (S-1-5-21-...), or "" when Windows won't give it."""
    try:
        import ctypes
        from ctypes import wintypes
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (AttributeError, OSError, ImportError):
        return ""
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        return ""
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # 1: TokenUser, asked for its size
        buffer = ctypes.create_string_buffer(size.value or 1)
        if not advapi32.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
            return ""
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]  # TOKEN_USER's first field: the user's SID
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            return ""
        try:
            return text.value or ""
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.CloseHandle(token)


def _windows_user() -> str:
    """The current user as icacls names them: "*" and the process token's own SID, or "" when Windows won't give it.
    USERNAME is never read, so the launch environment can't choose whom the key file is granted to."""
    sid = _token_sid()
    return f"*{sid}" if sid else ""


def _restrict_or_raise(path: str) -> None:
    """Make ``path`` the current user's alone, or raise OSError. On Windows icacls removes the inherited access and must
    exit 0; elsewhere the file was created 0o600 and nothing more is needed."""
    if not _WINDOWS:
        return
    import subprocess
    username = _windows_user()
    if not username:
        raise OSError("the current user's name isn't known, so the file can't be made private")
    try:
        done = subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", f"{username}:(F)", "/remove",
                               *_OPEN_TO_ALL], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        raise OSError(f"icacls couldn't run ({type(e).__name__})") from None
    if done.returncode != 0:
        raise OSError(f"icacls exited {done.returncode}, so the file isn't private")


def _new_master_key() -> bytes:
    """A fresh 32-byte Fernet-compatible key. Minting only; persisting it is the caller's."""
    return base64.urlsafe_b64encode(os.urandom(32))


def _write_key_file(key: bytes) -> None:
    """Persist the key in the legacy file, the fallback used only when no OS keystore is available.

    The key goes into a new file that is private before its first byte: created with O_EXCL at 0o600 and, on
    Windows, stripped of its inherited access by icacls, which must succeed. It is flushed to disk with fsync and then
    moved over the key file. Any failure raises, with the new file removed, so a key that isn't kept safely is never
    used."""
    path = _master_key_path()
    _ensure_dir(path)
    tmp = f"{path}.{os.urandom(4).hex()}.new"
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            _restrict_or_raise(tmp)
            f.write(key)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def _read_key_file() -> bytes | None:
    """The key in the legacy file, or None when there is none."""
    path = _master_key_path()
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return f.read().strip()


def _neutralise_key_file() -> None:
    """Remove the legacy key file once the key is safely in the keystore. If it cannot be removed,
    overwrite it so the raw key is not left readable; if even that fails, warn and leave it -- the
    key is in the keystore, so the next run removes it, and the buyer is never locked out either way."""
    path = _master_key_path()
    if not os.path.exists(path):
        return
    with contextlib.suppress(OSError):
        os.remove(path)
        return
    try:
        with open(path, "wb") as f:
            f.write(b"")
        os.remove(path)
    except OSError:
        log.warning("the old master key file could not be removed; the key is safe in the OS keystore "
                    "and the file will be removed on the next run")


def _migrate_file_to_keystore(store, key: bytes) -> None:
    """Move a legacy file key into the keystore: write it, read it back, and remove the file only
    when the keystore returns the same bytes. On any failure keep the file and warn -- never leave a
    buyer unable to decrypt an existing store, which is worse than the hole this closes."""
    try:
        store.set(MASTER_KEY_ACCOUNT, key)
        if store.get(MASTER_KEY_ACCOUNT) == key:
            _neutralise_key_file()
            log.info("migrated the master key from its file into the OS keystore (%s)", store.kind)
        else:
            log.warning("the OS keystore did not return the migrated master key; keeping the key file")
    except KeyStoreError as e:
        log.warning("the master key could not be moved into the OS keystore (%s); keeping the key file",
                    type(e).__name__)


_swept_legacy_backups = False  # the 1.5.1 key-backup sweep runs once per process


def _legacy_backup_dir() -> str:
    return os.path.join(os.path.dirname(_master_key_path()), "backups")


def _sweep_legacy_key_backups(store) -> None:
    """Move plain ``master_key_<ts>.bak`` files -- left by 1.5.1 rotations beside ``secrets_<ts>.bak`` --
    into ``store`` under ``<MASTER_KEY_ACCOUNT>.bak.<ts>`` (the same account form rotation uses), so no
    readable old-key file is left under ~/.coreforged. Each file is read back from the keystore before
    it is deleted; a file whose bytes the keystore did not return is kept. Only called with a keystore
    present (on the file fallback the key is a file anyway, so the backups are left). Never raises."""
    import glob as _glob
    try:
        files = _glob.glob(os.path.join(_legacy_backup_dir(), "master_key_*.bak"))
    except OSError:
        return
    for path in files:
        try:
            base = os.path.basename(path)
            ts = base[len("master_key_"):-len(".bak")]
            with open(path, "rb") as f:
                key = f.read().strip()
            if not key:
                continue
            account = f"{MASTER_KEY_ACCOUNT}.bak.{ts}"
            store.set(account, key)
            if store.get(account) == key:
                os.remove(path)  # only after a confirmed read-back; never delete bytes the keystore didn't return
                log.info("moved a legacy rotation key backup into the OS keystore")
        except Exception:
            continue  # leave this file in place; a sweep problem must never lose a key or raise


def _sweep_legacy_key_backups_once(store) -> None:
    global _swept_legacy_backups
    if _swept_legacy_backups:
        return
    _swept_legacy_backups = True
    try:
        _sweep_legacy_key_backups(store)
    except Exception:
        pass


def _resolve_master_key(*, for_decrypt: bool, store=None) -> bytes:
    """The master key, taken from the OS keystore and migrated out of a legacy file on first use.

    ``for_decrypt`` is the safety switch. A read of an EXISTING encrypted store never mints a
    replacement: a store on disk means the key once existed, and minting would let a later write
    re-encrypt under a new key and discard whatever the lost key protected. A write may mint on a
    fresh install.

    No path can leave an existing store unreadable: the legacy file is removed only after the
    keystore returns the same bytes; a keystore that refuses a write keeps the file; and a minted
    key the keystore will not hold is written to the file, so it always persists somewhere.
    """
    store = store if store is not None else get_master_key_store()

    if store is None:
        # No OS keystore on this platform: the old file behaviour. get_master_key_store() already warned
        # once that no keystore is available (except on an explicit COREFORGED_MASTER_KEY_BACKEND=file
        # opt-out); the mint path adds that the key was written to a file.
        existing = _read_key_file()
        if existing is not None:
            return existing
        if for_decrypt:
            raise StoreDecryptError(
                "master key not found, but an encrypted store exists -- it cannot be "
                "decrypted without it"
            )
        key = _new_master_key()
        _write_key_file(key)
        log.warning("no OS keystore is available, so the master key was written to a file; a process "
                    "running as you could read it")
        return key

    # An OS keystore is present: move any 1.5.1 plaintext key backups into it (once per process).
    _sweep_legacy_key_backups_once(store)

    try:
        ks_key = store.get(MASTER_KEY_ACCOUNT)
    except KeyStoreError:
        ks_key = None  # present but unreadable: fall through to the file, never destroy anything
    if ks_key is not None:
        # Defence in depth: a file left by a half-finished migration goes now that the key is confirmed held.
        if _read_key_file() is not None:
            _neutralise_key_file()
        return ks_key

    legacy = _read_key_file()
    if legacy is not None:
        _migrate_file_to_keystore(store, legacy)
        return legacy

    if for_decrypt:
        raise StoreDecryptError(
            "the master key could not be loaded, but an encrypted store exists -- it cannot be "
            "decrypted without it"
        )

    key = _new_master_key()
    try:
        store.set(MASTER_KEY_ACCOUNT, key)
        if store.get(MASTER_KEY_ACCOUNT) == key:
            return key
        log.warning("the OS keystore did not return the new master key; keeping it in a file instead")
    except KeyStoreError as e:
        log.warning("the new master key could not be written to the OS keystore (%s); keeping it in a file",
                    type(e).__name__)
    _write_key_file(key)
    return key


def _load_master_key() -> bytes:
    """Load the master key, minting one on a fresh install (the write path)."""
    return _resolve_master_key(for_decrypt=False)


def _store_master_key(key: bytes) -> None:
    """Write ``key`` as the master key through the active backend: the OS keystore, or the legacy
    file when no keystore is available. Raises KeyStoreError if a keystore takes the write but will
    not return the same bytes, so a caller (rotation) never proceeds on a key the keystore did not keep."""
    store = get_master_key_store()
    if store is None:
        _write_key_file(key)
        return
    store.set(MASTER_KEY_ACCOUNT, key)
    if store.get(MASTER_KEY_ACCOUNT) != key:
        raise KeyStoreError("the OS keystore did not return the master key just written")


def _generate_master_key() -> bytes:
    """Mint a fresh master key, store it through the active backend, and return it. Used by key
    rotation (cfmcp_rotate), which installs a new key and then re-encrypts the store under it."""
    key = _new_master_key()
    _store_master_key(key)
    return key


def get_master_key() -> bytes:
    """The current master key, from the active backend. Raises StoreDecryptError when there is none.
    cfmcp_rotate reads the key through here, so it need not know where the key lives."""
    return _resolve_master_key(for_decrypt=True)


def set_master_key(key: bytes) -> None:
    """Replace the master key in the active backend. Rotation installs the new key through here and,
    on any failure, puts the old one back -- so a rollback restores the key, never just the store."""
    _store_master_key(key)


def master_key_exists() -> bool:
    """Whether a master key is present, in the OS keystore or (older installs) the legacy file.
    cfmcp_rotate and cfmcp_health ask here instead of looking for the file."""
    store = get_master_key_store()
    if store is not None:
        try:
            if store.get(MASTER_KEY_ACCOUNT) is not None:
                return True
        except KeyStoreError:
            pass
    return _read_key_file() is not None


# --- portable export/import: move the key to another machine --------------------------------------
#
# The OS keystore is machine-bound (a DPAPI blob or a Keychain item does not travel), so moving to a
# new machine needs a portable copy of the key. export writes the key encrypted under a passphrase
# the buyer chooses; import reads it back and installs it into the new machine's keystore. The
# passphrase is never stored, and the export file holds only ciphertext.

_KEY_EXPORT_MARKER = "__coreforged_key_export__"
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 1 << 14, 8, 1  # ~16 MB: strong for a passphrase, within scrypt's default maxmem


def _derive_from_passphrase(passphrase: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    """A Fernet key from a passphrase and salt (scrypt). stdlib only; no new dependency."""
    raw = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return base64.urlsafe_b64encode(raw)


def export_master_key(passphrase: str, out_path: str) -> str:
    """Write the master key to ``out_path``, encrypted under ``passphrase``, so a buyer can move
    machines. The file holds only ciphertext; the passphrase is never stored. Raises ValueError on an
    empty passphrase, and StoreDecryptError (via get_master_key) when there is no key to export."""
    if not passphrase:
        raise ValueError("a passphrase is required to export the master key")
    key = get_master_key()
    salt = os.urandom(16)
    derived = _derive_from_passphrase(passphrase, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
    envelope = {
        _KEY_EXPORT_MARKER: True, "v": 1, "kdf": "scrypt",
        "n": _SCRYPT_N, "r": _SCRYPT_R, "p": _SCRYPT_P,
        "salt": base64.b64encode(salt).decode("ascii"),
        "data": _fernet_encrypt(key, derived).decode("ascii"),
    }
    _ensure_dir(out_path)
    with open(out_path, "w", encoding="utf-8", opener=_owner_only) as f:
        f.write(json.dumps(envelope, indent=2))
    _restrict_file_permissions(out_path)
    log.info("master key exported (passphrase-protected) to %s", out_path)
    return out_path


def import_master_key(passphrase: str, in_path: str) -> bool:
    """Read a key-export file, decrypt it with ``passphrase``, and install the key into this
    machine's keystore, so a store encrypted under it decrypts here. Raises ValueError on a file that
    is not an export, or a wrong passphrase. Refuses when this machine already holds a DIFFERENT key:
    overwriting it would strand the store that key encrypts, so a mistaken import can never lock a
    buyer out of a store this machine already has."""
    with open(in_path, encoding="utf-8") as f:
        envelope = json.load(f)
    if not isinstance(envelope, dict) or not envelope.get(_KEY_EXPORT_MARKER):
        raise ValueError("this file is not a KeyRing key export")
    try:
        salt = base64.b64decode(envelope["salt"])
        derived = _derive_from_passphrase(passphrase or "", salt, int(envelope["n"]), int(envelope["r"]),
                                          int(envelope["p"]))
        key = _fernet_decrypt(envelope["data"].encode("ascii"), derived)
    except Exception:
        raise ValueError("the key export could not be read; the passphrase may be wrong") from None
    store = get_master_key_store()
    if store is not None:
        try:
            current = store.get(MASTER_KEY_ACCOUNT)
        except KeyStoreError:
            # Present but unreadable (a locked keychain, say): refuse rather than overwrite it.
            raise ValueError("this machine's keystore holds a master key that could not be read -- it may "
                             "be locked. Unlock the keystore and run the import again.") from None
    else:
        current = _read_key_file()
    if current is not None and current != key:
        raise ValueError("this machine already holds a different master key; importing would strand the "
                         "store encrypted under the current one. Move that store's export here first.")
    set_master_key(key)
    log.info("master key imported from %s into the OS keystore", in_path)
    return True


def _fernet_encrypt(data: bytes, key: bytes) -> bytes:
    """Encrypt data using Fernet (AES-128-CBC + HMAC-SHA256)."""
    from cryptography.fernet import Fernet
    f = Fernet(key)
    return f.encrypt(data)


def _fernet_decrypt(token: bytes, key: bytes) -> bytes:
    """Fernet-compatible decryption."""
    from cryptography.fernet import Fernet
    f = Fernet(key)
    return f.decrypt(token)


# Never changes: the version check reads only an envelope that carries it (AGENTS.md, "KeyRing store format").
_ENCRYPTED_MARKER = "__coreforged_encrypted__"


class StoreDecryptError(Exception):
    """A secrets store exists but could not be read.

    Raised instead of ever returning {} for bad input: a caller that treats an
    unreadable store as "empty" will happily merge new data into it and write
    that back, silently discarding whatever the store actually held. Every
    caller must refuse on this, not fall through to a write.
    """


class StoreVersionError(StoreDecryptError):
    """The store's "v" is one this KeyRing doesn't know: a newer KeyRing wrote it.

    A StoreDecryptError, so every caller that refuses on one refuses on this and never writes. It
    is not a lost key: nothing was decrypted, and the remedy is to update the gateway. A caller
    that re-words store errors tests ``needs_gateway_update``, never the message.
    """

    needs_gateway_update = True


class StoreWriteRefused(ValueError):
    """A write was refused and nothing was written: it would drop keys nobody named, or the
    store's lock stayed held by another KeyRing process."""


def _load_master_key_for_decrypt() -> bytes:
    """Load the master key to decrypt an EXISTING encrypted store.

    Unlike _load_master_key(), this never mints a replacement: a store that is
    already encrypted on disk means the key once existed. A key that is absent
    from the keystore and the legacy file here means the key is lost, not that
    this is a fresh install -- minting a new one would let a subsequent write
    silently re-encrypt under it, discarding the only copy of whatever was
    encrypted under the lost key. The error names no location for the key.
    """
    return _resolve_master_key(for_decrypt=True)


def encrypt_store(secrets: dict) -> str:
    """Encrypt a secrets dict, return string for file storage."""
    key = _load_master_key()
    plaintext = json.dumps(secrets).encode("utf-8")
    encrypted = _fernet_encrypt(plaintext, key)
    envelope = {
        _ENCRYPTED_MARKER: True,
        "v": STORE_VERSION,
        "data": encrypted.decode("ascii"),
    }
    return json.dumps(envelope, indent=2)


def _check_version(envelope: dict) -> None:
    """Refuse an envelope whose "v" this KeyRing doesn't know. A missing "v" is v1: an older
    KeyRing may have written it, and treating it as unknown would lock its owner out. Anything
    present that isn't a whole number from 1 to STORE_VERSION (2, 0, "2", 1.5, null, true) is a
    format this KeyRing can't read, and a newer KeyRing is the likely author."""
    if "v" not in envelope:
        return
    version = envelope["v"]
    whole = isinstance(version, int) and not isinstance(version, bool)
    if whole and 1 <= version <= STORE_VERSION:
        return
    shown = f"store format {version}" if whole and abs(version) < 1_000_000 else "an unrecognised store format"
    raise StoreVersionError(
        f"a newer KeyRing wrote this store ({shown}; this one reads up to store format "
        f"{STORE_VERSION}), so it was left as it is. Update the gateway (pipx upgrade "
        "coreforged-mcp), then try again"
    )


def decrypt_store(raw: str) -> dict:
    """Decrypt a secrets store file. Handles both encrypted and plaintext (migration).

    Raises StoreDecryptError on anything that isn't cleanly parseable and (for
    an encrypted envelope) decryptable. Never returns {} for bad input -- see
    StoreDecryptError's docstring for why that matters. An envelope whose "v"
    this KeyRing doesn't know raises StoreVersionError before the master key is
    touched, so it is never reported as a lost key.
    """
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        raise StoreDecryptError(f"store is not valid JSON: {e}") from e

    if isinstance(parsed, dict) and parsed.get(_ENCRYPTED_MARKER):
        _check_version(parsed)
        key = _load_master_key_for_decrypt()
        try:
            encrypted = parsed["data"].encode("ascii")
            plaintext = _fernet_decrypt(encrypted, key)
            secrets = json.loads(plaintext)
        except Exception as e:
            raise StoreDecryptError(
                f"store could not be decrypted with the current master key: {e}"
            ) from e
        if not isinstance(secrets, dict):
            raise StoreDecryptError("store does not hold a JSON object")
        return secrets

    if not isinstance(parsed, dict):
        raise StoreDecryptError("store does not hold a JSON object")

    return parsed


def is_encrypted(path: str) -> bool:
    """Check if a secrets file is already encrypted."""
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as f:
        try:
            data = json.load(f)
            return isinstance(data, dict) and data.get(_ENCRYPTED_MARKER, False)
        except json.JSONDecodeError:
            return False


# --- Writing: one guarded writer --------------------------------------------------------------
#
# Every write to the store goes through update_store. It takes the store's lock, re-reads the
# store, applies only the change its caller names and replaces the file whole. The gateway and
# `coreforged-mcp keyring ...` can run at once, and a writer that worked from a copy it read
# earlier would otherwise save over the other's keys. A store shrinks only by names a caller
# gives it: there is no way to ask for a shrink in general, only to remove named keys.

_LOCK_WAIT = 10.0  # seconds one writer waits for another; each holds the lock for a read and a replace
_LOCK_POLL = 0.05
_REPLACE_TRIES = 40  # of 0.05s each, on Windows only (see _replace)


def _try_lock(fd: int) -> bool:
    """Take the lock on ``fd`` without waiting. True if this handle now holds it."""
    if os.name == "nt":
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass  # closing the handle releases it anyway


@contextlib.contextmanager
def store_lock(path: str, wait: float | None = None):
    """Hold the write lock of the store at ``path``: one KeyRing process at a time reads, changes
    and replaces it.

    The lock is the OS's, on an empty file beside the store (``<store>.lock``), so it holds across
    processes and across this module's two import paths (the gateway's and the CLI's), and it
    lets go if its holder dies. Raises StoreWriteRefused if it stays held for ``wait`` seconds
    (default _LOCK_WAIT). Don't nest it: a second hold in the same process waits for the first.
    """
    lock_path = path + ".lock"
    try:
        _ensure_dir(lock_path)
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as e:
        raise StoreWriteRefused(
            f"the store's lock file could not be opened ({type(e).__name__}); nothing was written"
        ) from None
    try:
        deadline = time.monotonic() + (_LOCK_WAIT if wait is None else wait)
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                raise StoreWriteRefused(
                    "another KeyRing process is writing the store, so nothing was written; "
                    "run this again in a moment"
                )
            time.sleep(_LOCK_POLL)
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


def records_lock_path() -> str:
    """The records' lock file: ``records.lock`` in the user's keyring folder, in every layout. A bare install keeps its
    manifest beside the code, but the lock never goes there, so nothing is made in a package or plugin folder."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", "keyring", "records") + ".lock"


@contextlib.contextmanager
def records_lock(wait: float | None = None):
    """Hold the lock on the KeyRing's records (its manifest, its grants and its callers): one process at a time reads,
    changes and writes them, so a write can't restore what another took away. Every writer takes this one lock, a
    store_lock on records_lock_path(). Take it before the store's own lock, never inside it, and never across a
    prompt."""
    with store_lock(records_lock_path()[:-len(".lock")], wait):
        yield


def _names(remove) -> set:
    """The names in ``remove``: an iterable of strings, or one string."""
    names = {remove} if isinstance(remove, str) else set(remove or ())
    if not all(isinstance(n, str) and n for n in names):
        raise StoreWriteRefused("a name to remove must be a non-empty string; nothing was written")
    return names


def _read_current(path: str, seed: str | None) -> dict:
    """The secrets in the store at ``path``, or in ``seed`` when ``path`` doesn't exist yet, or {}
    when neither does. A store that exists but can't be read raises (StoreDecryptError, and
    StoreVersionError for one a newer KeyRing wrote): it is never treated as empty, so it is never
    replaced, and the master key is never minted over it."""
    for source in (path, seed):
        if source and os.path.exists(source):
            try:
                with open(source, encoding="utf-8") as f:
                    raw = f.read()
            except UnicodeDecodeError as e:
                raise StoreDecryptError(f"store is not valid text: {e}") from e
            data = decrypt_store(raw)
            if not isinstance(data, dict):
                raise StoreDecryptError("store does not hold a JSON object")
            return data
    return {}


def _replace(src: str, dst: str) -> None:
    """os.replace. On Windows a reader that has the store open (the gateway reads it on each call)
    makes the replace fail until that reader closes it, so a refusal there is retried briefly."""
    for attempt in range(_REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt == _REPLACE_TRIES - 1:
                raise
            time.sleep(0.05)


# What fsync says when the file or its filesystem has no fsync to give, as opposed to the bytes not
# reaching the disk (EIO, ENOSPC).
_FSYNC_UNSUPPORTED = {getattr(errno, name) for name in ("EINVAL", "ENOTSUP", "EOPNOTSUPP", "ENOSYS")
                      if hasattr(errno, name)}


def _flush_to_disk(f) -> None:
    """Put ``f``'s bytes on disk before the store is replaced by them, so a power loss shortly after a
    write can't leave an empty store. A filesystem with no fsync to give is no reason to refuse a write
    that worked before this call existed. A real I/O error is, and it stops the write while the old
    store is still in place."""
    f.flush()
    try:
        os.fsync(f.fileno())
    except OSError as e:
        if e.errno not in _FSYNC_UNSUPPORTED:
            raise


def _owner_only(path: str, flags: int) -> int:
    """open()'s opener for the temp file: it is created readable and writable by its owner alone (0o600)."""
    return os.open(path, flags, 0o600)


def _write_blob(path: str, blob: str) -> None:
    """Write ``blob`` as the whole store in one replace, so a failed write leaves the old store. The temp file is
    opened with open(), as every other file here is, and created for its owner alone."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", opener=_owner_only) as f:
            f.write(blob)
            _flush_to_disk(f)
        _restrict_file_permissions(tmp)
        _replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    _restrict_file_permissions(path)


def update_store(path: str, changes: dict | None = None, remove=(), *, seed: str | None = None,
                 whole: bool = False) -> dict:
    """Change the store at ``path``. Every KeyRing write goes through here.

    ``changes`` are names to set (added or replaced) and ``remove`` names to delete. Nothing else
    changes: the store is re-read under its lock, so a key another writer added since the caller
    last looked is kept, and the change lands on what is there now. Names match exactly, never as
    a pattern.

    With ``whole`` the caller is handing over the whole store: ``changes`` must then hold every key
    the store holds except those in ``remove``, or the write is refused. A write never drops a key
    nobody named. A store that can't be read, or that a newer KeyRing wrote, is refused too
    (StoreDecryptError, StoreVersionError), and a missing master key is never replaced over an
    existing store. ``seed`` is a store to start from when ``path`` doesn't exist yet.

    Returns the names {"added", "replaced", "removed"}, never a value. When it raises, nothing was
    written (StoreWriteRefused for a refused change or a lock that stayed held).
    """
    changes = dict(changes or {})
    removing = _names(remove)
    both = sorted(removing & changes.keys())
    if both:
        raise StoreWriteRefused(
            f"{', '.join(both)} named to be set and removed in one write; nothing was written"
        )
    with store_lock(path):
        current = _read_current(path, seed)
        if whole:
            unnamed = sorted(k for k in current if k not in changes and k not in removing)
            if unnamed:
                shown = ", ".join(unnamed[:10]) + (", ..." if len(unnamed) > 10 else "")
                raise StoreWriteRefused(
                    f"this write would drop {len(unnamed)} key(s) nobody named ({shown}). A key "
                    "leaves the store only when its caller names it; nothing was written"
                )
        merged = {k: v for k, v in current.items() if k not in removing}
        merged.update(changes)
        _write_blob(path, encrypt_store(merged))
    return {
        "added": sorted(k for k in changes if k not in current),
        "replaced": sorted(k for k in changes if k in current),
        "removed": sorted(k for k in removing if k in current),
    }


def write_secrets(path: str, secrets: dict, remove=()):
    """Write the whole store: ``secrets`` is every key it is to hold.

    The form older callers use (DAM 0.1.x calls it), so it keeps its name and arguments, and it is
    guarded like every write: a key the store holds that ``secrets`` leaves out is dropped only if
    ``remove`` names it, and otherwise the write is refused (StoreWriteRefused) and the file is
    left as it is. A caller that means to change a few keys passes just those to update_store.
    """
    update_store(path, secrets, remove, whole=True)


def not_written_message(path: str, error: OSError) -> str:
    """The words for an OSError that update_store raised: a replace still refused after its retries (on Windows a
    program that has the store open holds it), or a folder that can't be written. The old store is as it was.
    Names only the error's type, never its text. `keyring add`, `claim` and `consolidate` all say this, in these
    words, so an owner is told the same thing wherever the store refuses a write. update_store itself still raises
    the error as it is: a caller that wants the error gets it, and the words are the caller's to add."""
    return (f"the store at '{path}' could not be written ({type(error).__name__}): another program may have it open, "
            "or its folder may not be writable. Nothing was changed; the store is as it was.")


def migrate_to_encrypted(path: str) -> bool:
    """Auto-migrate a plaintext .secrets.json to encrypted format. Returns True if migrated.

    A write like any other: under the store's lock, and checked again once held, because the
    gateway runs this on its first read while `coreforged-mcp keyring add` may be writing the same
    file.
    """
    if not os.path.exists(path):
        return False
    if is_encrypted(path):
        return False

    with store_lock(path):
        if not os.path.exists(path) or is_encrypted(path):
            return False
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        secrets = json.loads(raw)
        if not isinstance(secrets, dict):
            raise StoreDecryptError("store does not hold a JSON object")
        _write_blob(path, encrypt_store(secrets))
    log.info("Migrated %s to encrypted format", path)
    return True
