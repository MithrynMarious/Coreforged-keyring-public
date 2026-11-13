"""S-01 round 4b: on first use with a keystore present, plain master_key_<ts>.bak files left by 1.5.1
rotations are moved into the keystore (account <MASTER_KEY_ACCOUNT>.bak.<ts>), read back before the
file is deleted, so no readable old-key file is left. On the file fallback they are left in place.

Runs on the real platform keystore (DPAPI on Windows) under a throwaway HOME and the test namespace.
"""
import glob
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

KEYRING_DIR = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    for v in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(v, str(h))
    monkeypatch.setenv("COREFORGED_KEYSTORE_DIR", str(tmp_path / "ks"))
    monkeypatch.setenv("COREFORGED_KEYSTORE_SERVICE", "coreforged-keyring-selftest")
    monkeypatch.setenv("COREFORGED_KEYSTORE_ACCOUNT", "selftest_master_key")
    return h


@pytest.fixture
def crypto(home):
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    return _load("coreforged_mcp.plugins.keyring.cfkr_crypto", KEYRING_DIR / "cfkr_crypto.py")


def _plant_legacy_backup(crypto, ts, secrets):
    """Write master_key_<ts>.bak (a plain key) and secrets_<ts>.bak (a store encrypted under it)."""
    backups = crypto._legacy_backup_dir()
    os.makedirs(backups, exist_ok=True)
    old_key = crypto._new_master_key()
    key_file = os.path.join(backups, f"master_key_{ts}.bak")
    with open(key_file, "wb") as f:
        f.write(old_key)
    store_copy = os.path.join(backups, f"secrets_{ts}.bak")
    envelope = {"__coreforged_encrypted__": True, "v": 1,
                "data": crypto._fernet_encrypt(json.dumps(secrets).encode(), old_key).decode()}
    with open(store_copy, "w", encoding="utf-8") as f:
        f.write(json.dumps(envelope))
    return old_key, key_file, store_copy


def test_sweep_moves_a_legacy_backup_into_the_keystore(crypto):
    store = crypto.get_master_key_store()
    assert store is not None, "this test needs a real keystore (DPAPI on Windows)"
    ts = "20250101_120000"
    old_key, key_file, store_copy = _plant_legacy_backup(crypto, ts, {"old": "SECRET"})

    crypto._sweep_legacy_key_backups(store)

    account = f"{crypto.MASTER_KEY_ACCOUNT}.bak.{ts}"
    assert not os.path.exists(key_file), "the plaintext key file is gone after the sweep"
    assert store.get(account) == old_key, "the keystore holds the old key under <account>.bak.<ts>"
    # the store copy still decrypts with the swept key
    data = json.loads(open(store_copy, encoding="utf-8").read())["data"].encode("ascii")
    assert json.loads(crypto._fernet_decrypt(data, store.get(account))) == {"old": "SECRET"}
    store.delete(account)


def test_sweep_keeps_the_file_when_the_keystore_does_not_return_the_bytes(crypto):
    class _MismatchStore:
        kind = "fake"

        def __init__(self):
            self._d = {}

        def get(self, name):
            return b"not-the-bytes-we-set" if name in self._d else None

        def set(self, name, value):
            self._d[name] = bytes(value)

        def delete(self, name):
            self._d.pop(name, None)

    ts = "20250202_010101"
    _old, key_file, _copy = _plant_legacy_backup(crypto, ts, {"x": "Y"})
    crypto._sweep_legacy_key_backups(_MismatchStore())
    assert os.path.exists(key_file), "a file whose bytes the keystore didn't return must be kept"


def test_first_use_sweeps_via_resolve(crypto):
    store = crypto.get_master_key_store()
    assert store is not None
    ts = "20250303_020202"
    old_key, key_file, _copy = _plant_legacy_backup(crypto, ts, {"a": "A"})
    # first key resolution of the process triggers the once-per-process sweep
    crypto.encrypt_store({"live": "KEY"})
    account = f"{crypto.MASTER_KEY_ACCOUNT}.bak.{ts}"
    assert not os.path.exists(key_file), "first use swept the legacy key file into the keystore"
    assert store.get(account) == old_key
    store.delete(account)


def test_file_fallback_leaves_legacy_backups(crypto, monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    ts = "20250404_030303"
    _old, key_file, _copy = _plant_legacy_backup(crypto, ts, {"a": "A"})
    crypto.encrypt_store({"live": "KEY"})  # no keystore -> no sweep
    assert os.path.exists(key_file), "on the file fallback the legacy backups are left in place"
