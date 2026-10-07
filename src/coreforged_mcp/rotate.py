"""Master key rotation for the KeyRing encrypted store.

Rotates the Fernet master key:
1. Decrypt the store with the current key
2. Generate a new master key
3. Re-encrypt the store with the new key
4. Back up the old key

DC-1: Secret values are held in memory only during rotation. They never
appear in output, logs, or conversation context.
"""

import json
import os
import shutil
from datetime import datetime, timezone


COREFORGED_DIR = os.path.join(os.path.expanduser("~"), ".coreforged")
KEYRING_DIR = os.path.join(COREFORGED_DIR, "keyring")
SECRETS_PATH = os.path.join(KEYRING_DIR, ".secrets.json")
MASTER_KEY_PATH = os.path.join(KEYRING_DIR, ".master_key")
BACKUP_DIR = os.path.join(KEYRING_DIR, "backups")


def rotate_master_key(dry_run: bool = False) -> dict:
    """Rotate the master encryption key.

    Returns a status dict with what happened. No secret values in the output.
    """
    if not os.path.isfile(MASTER_KEY_PATH):
        return {"status": "error", "message": "No master key found. Run 'coreforged-mcp setup --auto' first."}

    if not os.path.isfile(SECRETS_PATH):
        return {"status": "error", "message": "No secret store found. Nothing to rotate."}

    from coreforged_mcp.plugins.keyring.crypto import (
        decrypt_store, encrypt_store, _load_master_key, _generate_master_key, is_encrypted,
    )

    try:
        with open(SECRETS_PATH, encoding="utf-8") as f:
            json.loads(f.read())
    except (OSError, ValueError) as e:
        return {
            "status": "error",
            "message": f"The secret store could not be read ({type(e).__name__}); nothing was changed. "
                       f"Run 'coreforged-mcp health' to check it.",
        }

    if not is_encrypted(SECRETS_PATH):
        return {"status": "error", "message": "Store is plaintext. Encrypt first with 'coreforged-mcp setup --auto'."}

    with open(SECRETS_PATH, encoding="utf-8") as f:
        raw = f.read()

    try:
        secrets = decrypt_store(raw)
    except Exception as e:
        return {"status": "error", "message": f"Cannot decrypt current store: {e}"}

    secret_count = len(secrets) if isinstance(secrets, dict) else 0

    if dry_run:
        return {
            "status": "dry_run",
            "message": f"Would rotate key and re-encrypt {secret_count} secret(s).",
            "secret_count": secret_count,
        }

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    os.makedirs(BACKUP_DIR, exist_ok=True)

    backup_key = os.path.join(BACKUP_DIR, f"master_key_{timestamp}.bak")
    shutil.copy2(MASTER_KEY_PATH, backup_key)

    backup_store = os.path.join(BACKUP_DIR, f"secrets_{timestamp}.bak")
    shutil.copy2(SECRETS_PATH, backup_store)

    _generate_master_key()

    encrypted = encrypt_store(secrets)
    with open(SECRETS_PATH, "w", encoding="utf-8") as f:
        f.write(encrypted)

    try:
        if os.name != "nt":
            os.chmod(SECRETS_PATH, 0o600)
    except OSError:
        pass

    try:
        verify = decrypt_store(encrypted)
        if not isinstance(verify, dict) or len(verify) != secret_count:
            shutil.copy2(backup_key, MASTER_KEY_PATH)
            shutil.copy2(backup_store, SECRETS_PATH)
            return {"status": "error", "message": "Verification failed after rotation — rolled back to previous key."}
    except Exception:
        shutil.copy2(backup_key, MASTER_KEY_PATH)
        shutil.copy2(backup_store, SECRETS_PATH)
        return {"status": "error", "message": "Cannot decrypt with new key — rolled back to previous key."}

    return {
        "status": "rotated",
        "message": f"Master key rotated. {secret_count} secret(s) re-encrypted.",
        "secret_count": secret_count,
        "backup_key": backup_key,
        "backup_store": backup_store,
    }


def format_rotation_report(result: dict) -> str:
    """Format rotation result for CLI output."""
    lines = []
    status = result["status"]

    if status == "rotated":
        lines.append("Key rotation complete.")
        lines.append(f"  {result['secret_count']} secret(s) re-encrypted with new key.")
        lines.append(f"  Old key backed up: {result['backup_key']}")
        lines.append(f"  Old store backed up: {result['backup_store']}")
    elif status == "dry_run":
        lines.append(f"Dry run: {result['message']}")
    else:
        lines.append(f"Rotation failed: {result['message']}")

    return "\n".join(lines)
