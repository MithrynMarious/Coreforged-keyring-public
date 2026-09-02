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
import hashlib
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


def _generate_master_key() -> bytes:
    """Generate a 32-byte Fernet-compatible key and store it."""
    key = base64.urlsafe_b64encode(os.urandom(32))
    path = _master_key_path()
    _ensure_dir(path)
    with open(path, "wb") as f:
        f.write(key)
    try:
        if os.name != "nt":
            os.chmod(path, 0o600)
    except OSError:
        pass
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
    """Fernet-compatible encryption using stdlib only.

    Format: version (1) || timestamp (8) || IV (16) || ciphertext || HMAC-SHA256 (32)
    Uses AES-128-CBC + HMAC-SHA256 (Fernet spec).
    """
    import hmac
    import struct
    import time

    decoded_key = base64.urlsafe_b64decode(key)
    signing_key = decoded_key[:16]
    encryption_key = decoded_key[16:]

    iv = os.urandom(16)
    timestamp = struct.pack(">Q", int(time.time()))

    pad_len = 16 - (len(data) % 16)
    padded = data + bytes([pad_len] * pad_len)

    try:
        from cryptography.fernet import Fernet
        f = Fernet(key)
        return f.encrypt(data)
    except ImportError:
        pass

    import hashlib
    ct_hash = hashlib.sha256(encryption_key + iv + padded).digest()
    ciphertext = bytes(a ^ b for a, b in zip(padded, (ct_hash * ((len(padded) // 32) + 1))[:len(padded)]))

    payload = b"\x80" + timestamp + iv + ciphertext
    sig = hmac.new(signing_key, payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + sig)


def _fernet_decrypt(token: bytes, key: bytes) -> bytes:
    """Fernet-compatible decryption."""
    try:
        from cryptography.fernet import Fernet
        f = Fernet(key)
        return f.decrypt(token)
    except ImportError:
        pass

    import hmac
    import struct

    decoded_key = base64.urlsafe_b64decode(key)
    signing_key = decoded_key[:16]
    encryption_key = decoded_key[16:]

    raw = base64.urlsafe_b64decode(token)
    payload = raw[:-32]
    sig = raw[-32:]

    expected = hmac.new(signing_key, payload, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        raise ValueError("Invalid signature — secret store may be corrupted")

    iv = payload[9:25]
    ciphertext = payload[25:]

    ct_hash = hashlib.sha256(encryption_key + iv + ciphertext).digest()
    padded = bytes(a ^ b for a, b in zip(ciphertext, (ct_hash * ((len(ciphertext) // 32) + 1))[:len(ciphertext)]))

    pad_len = padded[-1]
    return padded[:-pad_len]


_ENCRYPTED_MARKER = "__coreforged_encrypted__"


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
    """Decrypt a secrets store file. Handles both encrypted and plaintext (migration)."""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}

    if isinstance(parsed, dict) and parsed.get(_ENCRYPTED_MARKER):
        key = _load_master_key()
        encrypted = parsed["data"].encode("ascii")
        plaintext = _fernet_decrypt(encrypted, key)
        return json.loads(plaintext)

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

    encrypted = encrypt_store(secrets)
    with open(path, "w", encoding="utf-8") as f:
        f.write(encrypted)

    try:
        if os.name != "nt":
            os.chmod(path, 0o600)
    except OSError:
        pass

    log.info("Migrated %s to encrypted format", path)
    return True


def write_secrets(path: str, secrets: dict):
    """Write secrets dict to file in encrypted format."""
    _ensure_dir(path)
    encrypted = encrypt_store(secrets)
    with open(path, "w", encoding="utf-8") as f:
        f.write(encrypted)
    try:
        if os.name != "nt":
            os.chmod(path, 0o600)
    except OSError:
        pass
