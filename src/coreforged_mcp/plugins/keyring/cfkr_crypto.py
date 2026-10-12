"""Fernet encryption at rest for the KeyRing secret store.

Secrets are encrypted with a machine-local master key stored at
~/.coreforged/keyring/.master_key. The key is generated on first write
and never leaves the machine.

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
import json
import os
import logging
import time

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


def _generate_master_key() -> bytes:
    """Generate a 32-byte Fernet-compatible key and store it."""
    key = base64.urlsafe_b64encode(os.urandom(32))
    path = _master_key_path()
    _ensure_dir(path)
    with open(path, "wb") as f:
        f.write(key)
    _restrict_file_permissions(path)
    log.info("Master key generated at %s", path)
    return key


def _load_master_key() -> bytes:
    """Load or generate the master key."""
    path = _master_key_path()
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read().strip()
    return _generate_master_key()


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
    already encrypted on disk means the key once existed. A missing key file
    here means the key is lost, not that this is a fresh install -- minting a
    new one would let a subsequent write silently re-encrypt under it,
    discarding the only copy of whatever was encrypted under the lost key.
    """
    path = _master_key_path()
    if not os.path.exists(path):
        raise StoreDecryptError(
            f"master key not found at {path}, but an encrypted store exists -- "
            f"it cannot be decrypted without it"
        )
    with open(path, "rb") as f:
        return f.read().strip()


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
