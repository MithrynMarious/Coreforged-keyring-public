"""Master key rotation for the KeyRing encrypted store.

Rotates the Fernet master key:
1. Decrypt the store with the current key
2. Keep the old key as a backup -- in the OS keystore when one is present (never a readable file),
   or in a file only on the file fallback, where the key is a file anyway
3. Generate a new master key and re-encrypt the store with it
4. On any failure, roll the key and the store back together

The read, the rewrite and the rollback run while this process holds the store's lock, the one every
other KeyRing write takes (crypto.update_store), so a key another process stores meanwhile waits for
the rotation and then lands on the rotated store. It is never lost.

A rotation interrupted by a crash is recovered in code, not by a manual file copy: a small marker
names the backup (an account in the keystore, or a file on the fallback) and the store copy, holding
no key material. recover_interrupted_rotation() reads it and brings the key and the store back into
agreement -- so there is no lockout at any interruption point.

Secret values are held in memory only during rotation. They never appear in output, logs, or context.
"""

import json
import os
import shutil
from datetime import datetime, timezone


COREFORGED_DIR = os.path.join(os.path.expanduser("~"), ".coreforged")
KEYRING_DIR = os.path.join(COREFORGED_DIR, "keyring")
SECRETS_PATH = os.path.join(KEYRING_DIR, ".secrets.json")
MASTER_KEY_PATH = os.path.join(KEYRING_DIR, ".master_key")  # the legacy key file (file fallback); kept for callers that name it
BACKUP_DIR = os.path.join(KEYRING_DIR, "backups")
# Names the backup account (or fallback file) and the store copy for crash recovery. Holds no key.
_MARKER = os.path.join(BACKUP_DIR, ".rotation_in_progress.json")


def _read_marker():
    try:
        with open(_MARKER, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_marker(data: dict) -> None:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    with open(_MARKER, "w", encoding="utf-8") as f:
        json.dump(data, f)


def _remove_marker() -> None:
    try:
        os.remove(_MARKER)
    except OSError:
        pass


def recover_interrupted_rotation() -> dict:
    """Bring the store and the master key back into agreement after an interrupted rotation, with no
    lockout. Call it while holding the store's lock, or single-threaded (the check and rotate do).

    If a marker is present and the store already decrypts with the current key, the rotation had
    completed: clear the marker. Otherwise restore the pre-rotation key -- from the keystore backup
    account, or the fallback file -- and the pre-rotation store from its copy. The old key is read from
    a readable file only on the file fallback, never when a keystore is present."""
    from coreforged_mcp.plugins.keyring.cfkr_crypto import decrypt_store, set_master_key, get_master_key_store

    marker = _read_marker()
    if not marker:
        return {"status": "nothing_to_recover"}

    if os.path.isfile(SECRETS_PATH):
        try:
            with open(SECRETS_PATH, encoding="utf-8") as f:
                decrypt_store(f.read())
            _remove_marker()  # the store reads with the current key: the rotation had completed
            return {"status": "already_consistent"}
        except Exception:
            pass  # the key and the store disagree -> restore below

    old_key = None
    if marker.get("keystore") and marker.get("backup_account"):
        store = get_master_key_store()
        if store is not None:
            try:
                old_key = store.get(marker["backup_account"])
            except Exception:
                old_key = None
    elif marker.get("backup_key_file"):
        try:
            with open(marker["backup_key_file"], "rb") as f:
                old_key = f.read().strip()
        except OSError:
            old_key = None

    store_backup = marker.get("store_backup")
    if old_key is None or not (store_backup and os.path.isfile(store_backup)):
        return {"status": "error",
                "message": "a rotation was interrupted and its backup could not be found; recover the "
                           "store from your own backups."}
    set_master_key(old_key)
    shutil.copy2(store_backup, SECRETS_PATH)
    _remove_marker()
    return {"status": "recovered", "message": "an interrupted rotation was rolled back; the store is readable again."}


def rotate_master_key(dry_run: bool = False) -> dict:
    """Rotate the master encryption key.

    Returns a status dict with what happened. No secret values in the output.
    """
    from coreforged_mcp.plugins.keyring.cfkr_crypto import StoreWriteRefused, store_lock, master_key_exists

    if not master_key_exists():
        return {"status": "error", "message": "No master key found. Run 'coreforged-mcp setup --auto' first."}

    if not os.path.isfile(SECRETS_PATH):
        return {"status": "error", "message": "No secret store found. Nothing to rotate."}

    try:
        with store_lock(SECRETS_PATH):
            recovered = recover_interrupted_rotation()  # resume any interrupted rotation first (we hold the lock)
            if recovered["status"] == "error":
                return recovered
            return _rotate(dry_run)
    except StoreWriteRefused as e:
        return {"status": "error", "message": f"Cannot rotate: {e}"}


def _rotate(dry_run: bool) -> dict:
    """The rotation itself, under the store's lock. Nothing in here may take that lock again
    (update_store, write_secrets and migrate_to_encrypted do), so the store is written through
    _write_blob. With a keystore present the old key is kept in the keystore (account
    ``<MASTER_KEY_ACCOUNT>.bak.<timestamp>``), never a readable file; on the file fallback it is kept in
    a file, since the key is a file there anyway. A marker records the backup for crash recovery."""
    from coreforged_mcp.plugins.keyring.cfkr_crypto import (
        decrypt_store, encrypt_store, _generate_master_key, get_master_key, set_master_key,
        _write_blob, is_encrypted, get_master_key_store, MASTER_KEY_ACCOUNT,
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

    try:
        old_key = get_master_key()
    except Exception as e:
        return {"status": "error",
                "message": f"The current master key could not be read ({type(e).__name__}); nothing was changed."}

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    os.makedirs(BACKUP_DIR, exist_ok=True)

    # The store copy is ciphertext -- safe as a file; only the KEY must stay off disk when a keystore exists.
    backup_store = os.path.join(BACKUP_DIR, f"secrets_{timestamp}.bak")
    shutil.copy2(SECRETS_PATH, backup_store)

    store = get_master_key_store()
    marker = {"ts": timestamp, "store_backup": backup_store}
    backup_ref = None
    if store is not None:
        backup_account = f"{MASTER_KEY_ACCOUNT}.bak.{timestamp}"
        try:
            store.set(backup_account, old_key)
            if store.get(backup_account) != old_key:
                raise RuntimeError("read-back mismatch")
        except Exception as e:
            return {"status": "error",
                    "message": f"the old key could not be backed up to the keystore ({type(e).__name__}); "
                               "nothing was changed."}
        marker.update({"keystore": True, "backup_account": backup_account})
        backup_ref = backup_account
    else:
        # File fallback: the key is a file anyway; keep today's behaviour.
        backup_key_file = os.path.join(BACKUP_DIR, f"master_key_{timestamp}.bak")
        with open(backup_key_file, "wb", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            f.write(old_key)
        marker.update({"keystore": False, "backup_key_file": backup_key_file})
        backup_ref = backup_key_file
    _write_marker(marker)

    def roll_back(message: str) -> dict:
        set_master_key(old_key)  # the key goes back into the backend, not just the store -- the two must match
        shutil.copy2(backup_store, SECRETS_PATH)
        _remove_marker()
        return {"status": "error", "message": message}

    try:
        _generate_master_key()  # new key -> the main account/file
        encrypted = encrypt_store(secrets)
        _write_blob(SECRETS_PATH, encrypted)
    except Exception as e:
        return roll_back(f"Cannot write the re-encrypted store ({type(e).__name__}); rolled back to previous key.")

    try:
        verify = decrypt_store(encrypted)
        if not isinstance(verify, dict) or len(verify) != secret_count:
            return roll_back("Verification failed after rotation — rolled back to previous key.")
    except Exception:
        return roll_back("Cannot decrypt with new key — rolled back to previous key.")

    _remove_marker()  # the rotation completed
    return {
        "status": "rotated",
        "message": f"Master key rotated. {secret_count} secret(s) re-encrypted.",
        "secret_count": secret_count,
        "backup_in_keystore": store is not None,
        "backup_key": backup_ref,
        "backup_store": backup_store,
    }


def format_rotation_report(result: dict) -> str:
    """Format rotation result for CLI output."""
    lines = []
    status = result["status"]

    if status == "rotated":
        lines.append("Key rotation complete.")
        lines.append(f"  {result['secret_count']} secret(s) re-encrypted with new key.")
        where = "the OS keystore" if result.get("backup_in_keystore") else result.get("backup_key")
        lines.append(f"  Old key kept in: {where}")
        lines.append(f"  Old store backed up: {result['backup_store']}")
    elif status == "dry_run":
        lines.append(f"Dry run: {result['message']}")
    elif status == "recovered":
        lines.append(result["message"])
    else:
        lines.append(f"Rotation failed: {result['message']}")

    return "\n".join(lines)
