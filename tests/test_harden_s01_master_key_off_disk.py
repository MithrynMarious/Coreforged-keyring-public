"""EPIC-PRODUCTHARDEN-285 S-01 -- the master key lives in the OS keystore, not a file.

The 1.5.2 adversarial review (finding 1) showed the master key sat in a plain file beside the
store, so any process running as the buyer could read it and decrypt every secret with a
three-line script. These tests prove:

- a fresh install keeps the key in the keystore, with no key file under ~/.coreforged;
- an old file-based key is migrated into the keystore, and the file is removed ONLY after the
  keystore returns the same bytes (the read-back-before-delete);
- no failure path can leave a buyer unable to decrypt an existing store (the hard KILL): a
  keystore that refuses the write, or returns the wrong bytes, keeps the file;
- a read of an existing encrypted store never mints a replacement key;
- the error shown when the key is missing names no location for it.

The fallback cases use an injected fake keystore so they run on every platform; one end-to-end
case exercises the real Windows DPAPI backend and is skipped elsewhere.
"""
import base64
import importlib.util
import os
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
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setenv("COREFORGED_KEYSTORE_DIR", str(tmp_path / "ks"))
    return h


@pytest.fixture
def crypto(home):
    """The REAL cfkr_crypto, loaded after HOME points at the scratch dir (its key paths read it)."""
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    return _load("coreforged_mcp.plugins.keyring.cfkr_crypto", KEYRING_DIR / "cfkr_crypto.py")


class _FakeStore:
    """A keystore stand-in whose behaviour the test dictates -- for the platform-independent
    fallback cases, which need no DPAPI/Keychain."""

    kind = "fake"

    def __init__(self, *, fail_set=False, corrupt_readback=False):
        self._d = {}
        self.fail_set = fail_set
        self.corrupt_readback = corrupt_readback

    def get(self, name):
        v = self._d.get(name)
        if v is not None and self.corrupt_readback:
            return b"not-the-key-that-was-set"
        return v

    def set(self, name, value):
        if self.fail_set:
            from cfkr_keystore import KeyStoreError
            raise KeyStoreError("test: the keystore refused the write")
        self._d[name] = bytes(value)

    def delete(self, name):
        self._d.pop(name, None)


def test_fresh_mint_goes_to_the_keystore_not_a_file(crypto):
    store = _FakeStore()
    key = crypto._resolve_master_key(for_decrypt=False, store=store)
    assert store.get(crypto.MASTER_KEY_ACCOUNT) == key
    assert not os.path.exists(crypto._master_key_path()), "a keystore-backed fresh install writes no key file"


def test_round_trip_through_an_injected_keystore(crypto, monkeypatch):
    store = _FakeStore()
    monkeypatch.setattr(crypto, "get_master_key_store", lambda: store)
    blob = crypto.encrypt_store({"a": "b"})
    assert crypto.decrypt_store(blob) == {"a": "b"}
    assert not os.path.exists(crypto._master_key_path())


def test_migration_reads_back_then_removes_the_file(crypto):
    old = base64.urlsafe_b64encode(os.urandom(32))
    crypto._write_key_file(old)
    assert os.path.exists(crypto._master_key_path())
    store = _FakeStore()

    returned = crypto._resolve_master_key(for_decrypt=True, store=store)

    assert returned == old, "migration returns the original key, so an existing store still decrypts"
    assert store.get(crypto.MASTER_KEY_ACCOUNT) == old, "the key is now in the keystore"
    assert not os.path.exists(crypto._master_key_path()), "the file is removed only AFTER a good read-back"


def test_keystore_write_fails_keeps_the_file_no_lockout(crypto):
    old = base64.urlsafe_b64encode(os.urandom(32))
    crypto._write_key_file(old)
    store = _FakeStore(fail_set=True)

    returned = crypto._resolve_master_key(for_decrypt=True, store=store)

    assert returned == old
    assert os.path.exists(crypto._master_key_path()), "a keystore that refuses the write must keep the file"
    assert crypto._read_key_file() == old, "the file still holds the usable key -- never a lockout"


def test_keystore_readback_mismatch_keeps_the_file(crypto):
    old = base64.urlsafe_b64encode(os.urandom(32))
    crypto._write_key_file(old)
    store = _FakeStore(corrupt_readback=True)

    returned = crypto._resolve_master_key(for_decrypt=True, store=store)

    assert returned == old
    assert os.path.exists(crypto._master_key_path()), "a read-back that does not match must NOT remove the file"


def test_fresh_mint_when_keystore_write_fails_persists_to_the_file(crypto):
    store = _FakeStore(fail_set=True)
    key = crypto._resolve_master_key(for_decrypt=False, store=store)
    assert crypto._read_key_file() == key, "a minted key the keystore will not hold is written to a file so it persists"


def test_decrypt_never_mints_when_the_key_is_truly_absent(crypto):
    store = _FakeStore()  # empty keystore, no legacy file
    with pytest.raises(crypto.StoreDecryptError):
        crypto._resolve_master_key(for_decrypt=True, store=store)
    assert store._d == {}, "a failed read mints nothing into the keystore"
    assert not os.path.exists(crypto._master_key_path()), "and nothing into a file"


def test_missing_key_error_names_no_location(crypto):
    store = _FakeStore()
    with pytest.raises(crypto.StoreDecryptError) as excinfo:
        crypto._resolve_master_key(for_decrypt=True, store=store)
    message = str(excinfo.value)
    assert ".master_key" not in message and ".coreforged" not in message, "the error must not say where the key lives"


def test_file_backend_fallback_when_no_os_keystore(crypto, monkeypatch):
    monkeypatch.setattr(crypto, "get_master_key_store", lambda: None)
    key = crypto._resolve_master_key(for_decrypt=False)
    assert crypto._read_key_file() == key, "with no OS keystore the key is kept in the file, as before"


def test_keystore_holding_the_key_removes_a_leftover_file(crypto):
    """Defence in depth: a file left by a half-finished migration is removed once the key is
    confirmed in the keystore, so the vulnerable copy does not linger."""
    key = base64.urlsafe_b64encode(os.urandom(32))
    store = _FakeStore()
    store.set(crypto.MASTER_KEY_ACCOUNT, key)
    crypto._write_key_file(key)  # a stale leftover with the same key

    returned = crypto._resolve_master_key(for_decrypt=True, store=store)

    assert returned == key
    assert not os.path.exists(crypto._master_key_path()), "the leftover file is cleaned up"


@pytest.mark.skipif(os.name != "nt", reason="DPAPI is Windows-only; mac/Linux keystores are not tested here")
def test_windows_dpapi_end_to_end(crypto):
    import cfkr_keystore as ks
    blob = crypto.encrypt_store({"api": "VALUE"})
    assert crypto.decrypt_store(blob) == {"api": "VALUE"}
    blob_path = os.path.join(ks._windows_blob_dir(), ks.MASTER_KEY_ACCOUNT + ".bin")
    assert os.path.exists(blob_path), "the DPAPI blob is written to the keystore dir"
    assert not os.path.exists(crypto._master_key_path()), "and no key file under ~/.coreforged"
    assert ".coreforged" not in ks._windows_blob_dir(), "the blob is kept outside ~/.coreforged"
