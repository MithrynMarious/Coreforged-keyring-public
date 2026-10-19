"""The email the buyer bought with, kept on this computer so the gateway asks for it once.

The download service needs the buyer's email with each shard. The buyer gives it once, the gateway keeps it for later
purchases and updates, and the buyer can replace it ("Update email on file"). It is personal data, so it has an
encrypted file of its own, ~/.coreforged/email-on-file, and is never put on the KeyRing: no KeyRing tool lists it, and
the KeyRing's master key never seals it, so rotating that key can't strand it.

The file is JSON, {"v": 1, "scheme": ..., "data": base64, "nonce": base64}, with a nonce for the AES-GCM schemes only.
It holds no plaintext email, no masked form and no key. Each computer uses one scheme, picked by its platform:

- Windows, "dpapi": DPAPI seals the email in the current user's scope, never the machine's, and never shows a prompt.
  There is no key file. Other Windows accounts can't open it, and neither can the file copied on its own.
- macOS, "keychain-aesgcm": AES-GCM under a random key kept in the login Keychain, which macOS locks with the user's
  login password, so the file alone opens for no one. The key reaches the `security` program on its stdin, never in
  its arguments, where any user's process listing would show it.
- Anything else, "keyfile-aesgcm": the same AES-GCM, with the key in ~/.coreforged/email-on-file.key, which only its
  owner can read. This only keeps the email out of plain sight: whatever can read the home folder, or a backup of it,
  has the file and its key together.

None of the three protects the email from code running as the buyer, which can read it just as it can read the shard.
Otherwise it is handled like the shard: never logged, never put in an exception's message, never returned except by
load_email, and never written anywhere but the encrypted file. The log records short reason codes only. A file that
another scheme wrote (copied from another computer) counts as no email on file. Nothing here makes a network call.
"""
import base64
import contextlib
import functools
import json
import logging
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata

DPAPI = "dpapi"
KEYCHAIN = "keychain-aesgcm"
KEYFILE = "keyfile-aesgcm"

log = logging.getLogger("coreforged.email_on_file")

_VERSION = 1
# DPAPI's entropy and AES-GCM's associated data alike: a blob sealed for anything else doesn't open as this.
_LABEL = b"coreforged email on file v1"
_LONGEST_EMAIL = 254
_NONCE_LENGTH = 12
_KEY_LENGTH = 32
_HEX_KEY = re.compile(r"[0-9a-f]{64}", re.IGNORECASE)
_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_SECURITY = "/usr/bin/security"
_KEYCHAIN_SERVICE = "coreforged-email-on-file"
_KEYCHAIN_ACCOUNT = "coreforged"
_KEYCHAIN_TIMEOUT = 15
_ITEM_NOT_FOUND = 44  # security's exit status when no Keychain item matches
_REPLACE_TRIES = 20  # of 0.05 s each, on Windows only (see _replace)

# A save or a read failed in this process for a reason other than "corrupt": can_store is False from then on.
_store_failed = False
# ((path, scheme, mtime_ns, size), present, masked) for status(): the masked form and the flags, never the email.
_status_cache = None


class EmailStoreUnavailable(Exception):
    """The email on file can't be kept or read on this computer just now; the caller asks the buyer for it instead.

    ``reason`` is a short code, never a secret. "corrupt" means the file is there but doesn't open on this computer
    (damaged, or sealed for another account or under a key that is gone), which the next save mends. Every other code
    means the store itself failed: "dpapi_failed", "keychain_failed", "keychain_timeout", "keyfile_unsafe",
    "write_failed" or "read_back_failed".
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def normalise_email(raw: str) -> str:
    """``raw`` trimmed and lower-cased, the form the download service matches.

    Raises ValueError("bad_email"), which never holds the email, unless the result is at most 254 characters with
    exactly one "@", something before it, and a domain after it that holds a "." and no empty label, with no
    whitespace or control character anywhere.
    """
    email = raw.strip().lower() if isinstance(raw, str) else ""
    local, _, domain = email.partition("@")
    labels = domain.split(".")
    if (not local or len(email) > _LONGEST_EMAIL or email.count("@") != 1 or len(labels) < 2 or not all(labels)
            or any(ch.isspace() or unicodedata.category(ch) == "Cc" for ch in email)):
        raise ValueError("bad_email")
    return email


def mask_email(email: str) -> str:
    """The download service's own masking of ``email``, step for step. The licence comes back masked this way, so the
    typo check compares the two forms.

    The part before the "@" and the domain's first label each become their first character and "***" ("*" for a
    part of one character or none), and the domain's other labels stay as they are: "jane@mail.example.com" masks to
    "j***@m***.example.com". Text with nothing after its first "@" masks to "***". Case is kept.
    """
    # The service counts UTF-16 units, so its form differs for a first character outside the BMP (an emoji, say);
    # looks_like then answers False, never a false match.
    parts = email.split("@")
    domain = parts[1] if len(parts) > 1 else ""
    if not domain:
        return "***"
    labels = domain.split(".")
    return f"{_mask_part(parts[0])}@{_mask_part(labels[0])}." + ".".join(labels[1:])


def _mask_part(part: str) -> str:
    return "*" if len(part) <= 1 else part[0] + "***"


def looks_like(email: str, licence_masked: str) -> bool:
    """True when ``email``, normalised and masked, is the licence's masked form ``licence_masked``, compared without
    regard to case (the licence's stored email may carry capitals). False for an email that isn't one; never raises."""
    try:
        return mask_email(normalise_email(email)).casefold() == licence_masked.casefold()
    except Exception:
        return False


def status() -> dict:
    """{"present", "masked", "can_store", "scheme"} for the page. Cheap enough to ask once a second; never raises.

    "present" is True only when the file is there and opens now. The answer holds while the file's modification time
    and size stay the same, and what is held is the masked form and the flags, never the email. "can_store" turns
    False once a save or a read has failed in this process, and the page then says it will ask each time.
    """
    global _status_cache
    scheme = _scheme()
    present, masked = False, None
    try:
        path = _email_path()
        try:
            st = os.stat(path)
        except OSError:
            st = None
        if st is not None:
            key = (path, scheme, st.st_mtime_ns, st.st_size)
            cached = _status_cache
            if cached is None or cached[0] != key:
                try:
                    email = load_email()
                except EmailStoreUnavailable:
                    email = None
                cached = (key, email is not None, None if email is None else mask_email(email))
                _status_cache = cached
            present, masked = cached[1], cached[2]
    except Exception:
        present, masked = False, None
    return {"present": present, "masked": masked, "can_store": not _store_failed, "scheme": scheme}


def load_email() -> str | None:
    """The email on file, decrypted; None when there is none, or the file was written by another computer's scheme.

    Raises EmailStoreUnavailable when the file is there but can't be read; the caller then asks the buyer.
    """
    try:
        return _read_email(_scheme())
    except EmailStoreUnavailable as error:
        _note_failure(error)
        raise


def save_email(email: str) -> str:
    """Keep ``email``, normalised, as the email on file in place of any there, and return its masked form.

    It is sealed by this computer's scheme and written in one swap (a temporary file in the same folder, then
    os.replace; on POSIX the file is created 0o600), then read back with the key fetched again and compared. A
    read-back that fails or differs removes what this call wrote, the file and any key it made, and raises
    EmailStoreUnavailable("read_back_failed"), so a store that can write but not read is caught at once. Raises
    ValueError("bad_email") for an email that isn't one, and EmailStoreUnavailable when the email can't be kept.
    """
    global _status_cache
    email = normalise_email(email)
    scheme = _scheme()
    try:
        _save(scheme, email)
    except EmailStoreUnavailable as error:
        _note_failure(error)
        raise
    finally:
        _status_cache = None
    return mask_email(email)


def forget_email() -> bool:
    """Remove the email on file and the scheme's key (the Keychain item or the key file). True when anything was
    removed. Raises EmailStoreUnavailable("write_failed"), with nothing changed, when the file is there and won't go."""
    global _status_cache
    _status_cache = None
    try:
        os.remove(_email_path())
        removed = True
    except FileNotFoundError:
        removed = False
    except OSError:
        raise _unavailable("write_failed") from None
    return _remove_key(_scheme()) or removed


# --- where it lives, and what a failure means ---------------------------------------------------------------------

def _scheme() -> str:
    """This computer's scheme, by platform. Tests replace it to run another platform's scheme here."""
    if sys.platform == "win32":
        return DPAPI
    if sys.platform == "darwin":
        return KEYCHAIN
    return KEYFILE


def _email_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".coreforged", "email-on-file")


def _key_path() -> str:
    return _email_path() + ".key"


def _log_reason(reason: str) -> None:
    log.warning("email on file: %s", reason)


def _unavailable(reason: str) -> EmailStoreUnavailable:
    """The exception for ``reason``, logged by its code alone."""
    _log_reason(reason)
    return EmailStoreUnavailable(reason)


def _note_failure(error: EmailStoreUnavailable) -> None:
    """Every failure but "corrupt" is this computer's store failing, and from then on the page says it will ask each
    time. A file that doesn't open is not: the next save replaces it."""
    global _store_failed
    if error.reason != "corrupt":
        _store_failed = True


# --- the file ------------------------------------------------------------------------------------------------------

def _save(scheme: str, email: str) -> None:
    """Seal ``email`` by ``scheme``, write it in one swap, and read it back. A failure removes any key this call made,
    and a read-back that fails or differs removes the file too."""
    path = _email_path()
    plaintext = email.encode("utf-8")
    made_key = False
    record = {"v": _VERSION, "scheme": scheme}
    if scheme == DPAPI:
        record["data"] = _b64(_dpapi(plaintext, protect=True))
    else:
        key, made_key = _key_to_seal(scheme)
        nonce, sealed = _aesgcm_seal(key, plaintext)
        record.update(data=_b64(sealed), nonce=_b64(nonce))
    try:
        _write_atomically(path, json.dumps(record).encode("utf-8"))
    except OSError:
        if made_key:
            _remove_key(scheme)
        raise _unavailable("write_failed") from None
    try:
        back = _read_email(scheme)
    except EmailStoreUnavailable:
        back = None
    if back != email:
        with contextlib.suppress(OSError):
            os.remove(path)
        if made_key:
            _remove_key(scheme)
        raise _unavailable("read_back_failed")


def _read_email(scheme: str) -> str | None:
    """The email in the file, opened by ``scheme``; None when there is no file or another scheme wrote it."""
    record = _read_record(_email_path())
    if record is None or record["scheme"] != scheme:
        return None
    try:
        data = base64.b64decode(record["data"], validate=True)
        nonce = b"" if scheme == DPAPI else base64.b64decode(record["nonce"], validate=True)
    except (KeyError, TypeError, ValueError):
        raise _unavailable("corrupt") from None
    if scheme == DPAPI:
        plaintext = _dpapi(data, protect=False)
    elif len(nonce) != _NONCE_LENGTH:
        raise _unavailable("corrupt")
    else:
        plaintext = _aesgcm_open(_key_to_read(scheme), nonce, data)
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError:
        pass
    raise _unavailable("corrupt")  # outside the handler, so the exception holds nothing that was decrypted


def _read_record(path: str) -> dict | None:
    """The file's JSON object, or None when there is no file. Raises "corrupt" for a file that can't be read, or isn't
    version 1 with a scheme."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return None
    except OSError:
        raise _unavailable("corrupt") from None
    try:
        record = json.loads(raw)
    except ValueError:
        record = None
    if not isinstance(record, dict) or record.get("v") != _VERSION or not isinstance(record.get("scheme"), str):
        raise _unavailable("corrupt")
    return record


def _write_atomically(path: str, content: bytes) -> None:
    """``content`` into ``path`` through a temporary file in the same folder and one replace, so a failure leaves the
    earlier file as it was and no temporary file behind. mkstemp creates the file 0o600 on POSIX."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".email-on-file.", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        _replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporary)
        raise


def _replace(source: str, target: str) -> None:
    """os.replace. On Windows a reader that has the file open (another process asking for the status, a virus scanner)
    makes the replace fail until it lets go, so a refusal there is retried briefly."""
    for attempt in range(_REPLACE_TRIES):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if os.name != "nt" or attempt == _REPLACE_TRIES - 1:
                raise
            time.sleep(0.05)


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


# --- Windows: DPAPI ------------------------------------------------------------------------------------------------

@functools.lru_cache(maxsize=1)
def _win32():
    """ctypes, DATA_BLOB, crypt32 and kernel32, with the three calls typed so 64-bit pointers survive the trip."""
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    blob = ctypes.POINTER(DataBlob)
    for call in (crypt32.CryptProtectData, crypt32.CryptUnprotectData):
        call.argtypes = [blob, ctypes.c_void_p, blob, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, blob]
        call.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return ctypes, DataBlob, crypt32, kernel32


def _dpapi(data: bytes, protect: bool, entropy: bytes = _LABEL) -> bytes:
    """``data`` sealed by CryptProtectData (``protect``) or opened by CryptUnprotectData, in the current user's scope
    and with no prompt; Windows' copy of the output is freed with LocalFree. Raises "dpapi_failed" when DPAPI can't be
    reached or won't seal, and "corrupt" when it won't open ``data`` (another account's, or another entropy's)."""
    try:
        ctypes, data_blob, crypt32, kernel32 = _win32()
    except (ImportError, OSError, AttributeError, ValueError):
        raise _unavailable("dpapi_failed") from None
    data_buffer = ctypes.create_string_buffer(data, len(data))
    entropy_buffer = ctypes.create_string_buffer(entropy, len(entropy))
    data_in = data_blob(len(data), ctypes.cast(data_buffer, ctypes.POINTER(ctypes.c_char)))
    entropy_in = data_blob(len(entropy), ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_char)))
    out = data_blob()
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not call(ctypes.byref(data_in), None, ctypes.byref(entropy_in), None, None, _CRYPTPROTECT_UI_FORBIDDEN,
                ctypes.byref(out)):
        raise _unavailable("dpapi_failed" if protect else "corrupt")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


# --- macOS and the rest: AES-GCM, and where its key lives ----------------------------------------------------------

def _aesgcm_seal(key: bytes, plaintext: bytes) -> tuple[bytes, bytes]:
    """A fresh random nonce, and ``plaintext`` sealed with it under ``key``."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(_NONCE_LENGTH)
    return nonce, AESGCM(key).encrypt(nonce, plaintext, _LABEL)


def _aesgcm_open(key: bytes, nonce: bytes, sealed: bytes) -> bytes:
    """``sealed`` opened under ``key``. Raises "corrupt" when it doesn't verify (damaged, or another key's)."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        return AESGCM(key).decrypt(nonce, sealed, _LABEL)
    except InvalidTag:
        raise _unavailable("corrupt") from None


def _key_to_seal(scheme: str) -> tuple[bytes, bool]:
    """The AES-GCM key to seal with, and whether this call made it: the scheme's own when it is there and reads back,
    otherwise a new one put in its place."""
    if scheme == KEYCHAIN:
        key = _keychain_find()[1]
        if key is not None:
            return key, False
        key = os.urandom(_KEY_LENGTH)
        line = f"add-generic-password -U -s {_KEYCHAIN_SERVICE} -a {_KEYCHAIN_ACCOUNT} -w {key.hex()}\n"
        if _security(["-i"], stdin_text=line).returncode != 0:
            raise _unavailable("keychain_failed")
        return key, True
    path = _key_path()
    key = _keyfile_read(path)
    if key is not None:
        return key, False
    try:
        if os.path.lexists(path):
            os.remove(path)  # it holds no key, so nothing it sealed can open
        key = os.urandom(_KEY_LENGTH)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key.hex().encode("ascii"))
    except OSError:
        raise _unavailable("write_failed") from None
    return key, True


def _key_to_read(scheme: str) -> bytes:
    """The AES-GCM key the scheme keeps. Raises "corrupt" when there is none or it doesn't read as one: nothing then
    opens the file, and the next save makes a new key."""
    if scheme == KEYCHAIN:
        exit_status, key = _keychain_find()
        if key is None and exit_status not in (0, _ITEM_NOT_FOUND):
            raise _unavailable("keychain_failed")
    else:
        key = _keyfile_read(_key_path())
    if key is None:
        raise _unavailable("corrupt")
    return key


def _key_from_text(text: str) -> bytes | None:
    text = text.strip()
    return bytes.fromhex(text) if _HEX_KEY.fullmatch(text) else None


def _remove_key(scheme: str) -> bool:
    """Remove the scheme's key, the Keychain item or the key file. True when one was there. A key that won't go is
    logged and left: without the file it opens nothing."""
    try:
        if scheme == KEYCHAIN:
            deleted = _security(["delete-generic-password", "-s", _KEYCHAIN_SERVICE, "-a", _KEYCHAIN_ACCOUNT])
            return deleted.returncode == 0
        if scheme == KEYFILE:
            os.remove(_key_path())
            return True
    except FileNotFoundError:
        pass
    except EmailStoreUnavailable:
        pass  # _security logged its reason
    except OSError:
        _log_reason("write_failed")
    return False


def _security(args: list[str], stdin_text: str | None = None) -> subprocess.CompletedProcess:
    """Run macOS's security program with ``args``, and ``stdin_text`` on its stdin when given. Every Keychain call goes
    through here, and its output goes back to the caller alone, never to the log.

    It runs in a session of its own with no terminal, as under Claude Desktop, for 15 seconds at most, so a Keychain
    dialog or a hang ends in "keychain_timeout" and the gateway asks for the email instead. A program that can't be
    started is "keychain_failed".
    """
    stdin = {"input": stdin_text} if stdin_text is not None else {"stdin": subprocess.DEVNULL}
    try:
        return subprocess.run([_SECURITY, *args], capture_output=True, text=True, start_new_session=True,
                              timeout=_KEYCHAIN_TIMEOUT, **stdin)
    except subprocess.TimeoutExpired:
        reason = "keychain_timeout"
    except OSError:
        reason = "keychain_failed"
    raise _unavailable(reason)  # outside the handler, so the exception holds no output that may carry the key


def _keychain_find() -> tuple[int, bytes | None]:
    """security's exit status for the key's lookup, and the key when the item is there and holds one."""
    found = _security(["find-generic-password", "-s", _KEYCHAIN_SERVICE, "-a", _KEYCHAIN_ACCOUNT, "-w"])
    key = _key_from_text(found.stdout or "") if found.returncode == 0 else None
    return found.returncode, key


def _keyfile_read(path: str) -> bytes | None:
    """The key in the key file; None when there is no key file or it holds no key. Raises "keyfile_unsafe" for a key
    file that is a symlink or not a plain file, that group or others can read, or that can't be read."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        raise _unavailable("keyfile_unsafe") from None
    # Windows' mode bits don't say who can read a file (its ACL does), so only a POSIX mode is checked.
    readable_by_others = os.name != "nt" and st.st_mode & (stat.S_IRGRP | stat.S_IROTH)
    if not stat.S_ISREG(st.st_mode) or readable_by_others:
        raise _unavailable("keyfile_unsafe")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            text = f.read().decode("ascii", "replace")
    except OSError:
        raise _unavailable("keyfile_unsafe") from None
    return _key_from_text(text)
