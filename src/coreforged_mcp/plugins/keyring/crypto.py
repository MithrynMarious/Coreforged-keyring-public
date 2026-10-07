"""Fernet encryption at rest for the KeyRing secret store.

Secrets are encrypted with a machine-local master key stored at
~/.coreforged/keyring/.master_key. The key is generated on first write
and never leaves the machine.

Plaintext .secrets.json files are auto-migrated to encrypted format on
first read.
"""

import base64
import json
import os
import logging

log = logging.getLogger("keyring.crypto")

_MASTER_KEY_FILENAME = ".master_key"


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


_ENCRYPTED_MARKER = "__coreforged_encrypted__"


class StoreDecryptError(Exception):
    """A secrets store exists but could not be read.

    Raised instead of ever returning {} for bad input: a caller that treats an
    unreadable store as "empty" will happily merge new data into it and write
    that back, silently discarding whatever the store actually held (EPIC-BIAB-261
    S-31 H2). Every caller must refuse on this, not fall through to a write.
    """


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
        "v": 1,
        "data": encrypted.decode("ascii"),
    }
    return json.dumps(envelope, indent=2)


def decrypt_store(raw: str) -> dict:
    """Decrypt a secrets store file. Handles both encrypted and plaintext (migration).

    Raises StoreDecryptError on anything that isn't cleanly parseable and (for
    an encrypted envelope) decryptable. Never returns {} for bad input -- see
    StoreDecryptError's docstring for why that matters.
    """
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        raise StoreDecryptError(f"store is not valid JSON: {e}") from e

    if isinstance(parsed, dict) and parsed.get(_ENCRYPTED_MARKER):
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


def migrate_to_encrypted(path: str) -> bool:
    """Auto-migrate a plaintext .secrets.json to encrypted format. Returns True if migrated."""
    if not os.path.exists(path):
        return False
    if is_encrypted(path):
        return False

    with open(path, encoding="utf-8") as f:
        raw = f.read()
    secrets = json.loads(raw)
    if not isinstance(secrets, dict):
        raise StoreDecryptError("store does not hold a JSON object")

    _atomic_write(path, encrypt_store(secrets))
    log.info("Migrated %s to encrypted format", path)
    return True


def _atomic_write(path: str, text: str):
    """Write `text` to `path` in one swap, so a write that fails leaves the old file whole.

    A direct open(path, "w") truncates the store before the first byte of its
    replacement is down: a full disk or a killed process then leaves a store with
    nothing readable in it.
    """
    _ensure_dir(path)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        _restrict_file_permissions(tmp)  # the swap carries these onto `path`
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def write_secrets(path: str, secrets: dict):
    """Write secrets dict to file in encrypted format.

    A store already at `path` must be readable first. One that is not valid JSON, or
    is encrypted and whose master key is gone, raises StoreDecryptError and is left
    exactly as it is, and no master key is minted over it: writing here would
    replace the only copy of whatever it held. The write is a single swap.
    """
    if os.path.exists(path):
        with open(path, "rb") as f:
            existing = f.read()
        try:
            decrypt_store(existing.decode("utf-8"))
        except UnicodeDecodeError as e:
            raise StoreDecryptError(f"store is not valid text: {e}") from e
    _atomic_write(path, encrypt_store(secrets))
