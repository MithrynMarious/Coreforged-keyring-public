"""S-01 round 4 (CipherWard HIGH): rotation keeps the OLD master key in the keystore, not a readable
file, and an interrupted rotation recovers in code with no lockout.

Runs on the real platform keystore (DPAPI on Windows) under a throwaway HOME and the test-only
namespace. The file-fallback case is forced with COREFORGED_MASTER_KEY_BACKEND=file.
"""
import glob
import importlib.util
import os
import shutil
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
KEYRING_DIR = SRC / "plugins" / "keyring"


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
def crypto(home, monkeypatch):
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    mod = _load("coreforged_mcp.plugins.keyring.cfkr_crypto", KEYRING_DIR / "cfkr_crypto.py")
    monkeypatch.setitem(sys.modules, "coreforged_mcp.plugins.keyring.cfkr_crypto", mod)
    monkeypatch.setattr(mod, "_restrict_file_permissions", lambda p: None)
    return mod


@pytest.fixture
def rotate(crypto):
    if str(SRC.parent) not in sys.path:
        sys.path.insert(0, str(SRC.parent))
    return _load("_r4_rotate", SRC / "cfmcp_rotate.py")


def _write_store(crypto, path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(crypto.encrypt_store(data))


def test_rotation_keeps_the_old_key_in_the_keystore_not_a_file(crypto, rotate):
    _write_store(crypto, rotate.SECRETS_PATH, {"a": "A", "b": "B"})
    k0 = crypto.get_master_key()

    res = rotate.rotate_master_key()

    assert res["status"] == "rotated" and res["secret_count"] == 2, res
    assert res["backup_in_keystore"] is True
    assert glob.glob(os.path.join(rotate.BACKUP_DIR, "master_key_*.bak")) == [], "no old-key FILE with a keystore"
    assert not os.path.exists(crypto._master_key_path())
    assert crypto.decrypt_store(open(rotate.SECRETS_PATH, encoding="utf-8").read()) == {"a": "A", "b": "B"}
    store = crypto.get_master_key_store()
    assert store.get(res["backup_key"]) == k0, "the old key is kept in the keystore backup account"
    assert crypto.get_master_key() != k0, "the live key is new"


def test_rotation_on_the_file_fallback_keeps_the_file(crypto, rotate, monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    _write_store(crypto, rotate.SECRETS_PATH, {"a": "A"})

    res = rotate.rotate_master_key()

    assert res["status"] == "rotated" and res["backup_in_keystore"] is False
    assert glob.glob(os.path.join(rotate.BACKUP_DIR, "master_key_*.bak")), "the file fallback keeps a key-file backup"
    assert crypto.decrypt_store(open(rotate.SECRETS_PATH, encoding="utf-8").read()) == {"a": "A"}


def test_an_interrupted_rotation_recovers_with_no_lockout(crypto, rotate):
    _write_store(crypto, rotate.SECRETS_PATH, {"x": "X"})
    k0 = crypto.get_master_key()
    store = crypto.get_master_key_store()

    # Simulate a crash after the new key was minted but before the store was written: the backup and
    # marker are in place, the main key is new, and the on-disk store (under the old key) no longer reads.
    ts = "sim_000000"
    os.makedirs(rotate.BACKUP_DIR, exist_ok=True)
    backup_account = f"{crypto.MASTER_KEY_ACCOUNT}.bak.{ts}"
    store.set(backup_account, k0)
    store_backup = os.path.join(rotate.BACKUP_DIR, f"secrets_{ts}.bak")
    shutil.copy2(rotate.SECRETS_PATH, store_backup)
    rotate._write_marker({"ts": ts, "store_backup": store_backup, "keystore": True, "backup_account": backup_account})
    crypto.set_master_key(crypto._new_master_key())
    with pytest.raises(crypto.StoreDecryptError):
        crypto.decrypt_store(open(rotate.SECRETS_PATH, encoding="utf-8").read())

    result = rotate.recover_interrupted_rotation()

    assert result["status"] == "recovered", result
    assert crypto.decrypt_store(open(rotate.SECRETS_PATH, encoding="utf-8").read()) == {"x": "X"}, "store readable again"
    assert crypto.get_master_key() == k0, "the old key is the live key again"
    assert not os.path.exists(rotate._MARKER), "the marker is cleared after recovery"


def test_recover_is_a_noop_when_the_store_already_reads(crypto, rotate):
    _write_store(crypto, rotate.SECRETS_PATH, {"x": "X"})
    rotate._write_marker({"ts": "x", "store_backup": "nope", "keystore": True, "backup_account": "nope"})
    result = rotate.recover_interrupted_rotation()
    assert result["status"] == "already_consistent"
    assert not os.path.exists(rotate._MARKER)


class _LockedStore:
    kind = "fake"

    def __init__(self):
        self._d = {}

    def get(self, name):
        from cfkr_keystore import KeyStoreError
        raise KeyStoreError("locked")

    def set(self, name, value):
        self._d[name] = bytes(value)

    def delete(self, name):
        self._d.pop(name, None)


def test_import_refuses_when_the_existing_key_is_present_but_unreadable(crypto, rotate, tmp_path, monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    crypto.encrypt_store({"a": "A"})
    export = str(tmp_path / "k.cfkey")
    crypto.export_master_key("pw", export)
    os.remove(crypto._master_key_path())
    monkeypatch.setattr(crypto, "get_master_key_store", lambda: _LockedStore())
    with pytest.raises(ValueError, match="locked"):
        crypto.import_master_key("pw", export)
