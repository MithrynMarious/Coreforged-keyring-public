"""EPIC-PRODUCTHARDEN-285 S-01 round 2 (DEC-003): portable key export/import, and the backends.

The OS keystore is machine-bound, so a buyer who moves machines needs a portable copy of the key.
These tests cover the passphrase-protected export/import and the file fallback (the path headless
Linux and this WSL run on). The real Secret Service round-trip runs only where a Service answers;
elsewhere it self-skips. macOS Keychain is covered by the self-contained script in
.claude/scratch/harden-285/, run on a Mac.
"""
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
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    return _load("coreforged_mcp.plugins.keyring.cfkr_crypto", KEYRING_DIR / "cfkr_crypto.py")


def test_file_fallback_end_to_end(crypto, monkeypatch):
    """No OS keystore (forced here; the reality on headless Linux): the key stays in the file and the
    store round-trips. This is the no-lockout path and what the suite exercises under WSL."""
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    blob = crypto.encrypt_store({"k": "v"})
    assert crypto.decrypt_store(blob) == {"k": "v"}
    assert os.path.exists(crypto._master_key_path())


def test_export_then_import_round_trips_the_key(crypto, tmp_path, monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    crypto.encrypt_store({"api": "V"})  # mint a key on "machine A"
    key_a = crypto.get_master_key()
    export = str(tmp_path / "key.cfkey")
    crypto.export_master_key("correct horse", export)
    os.remove(crypto._master_key_path())  # "machine B": no key yet
    assert not crypto.master_key_exists()
    crypto.import_master_key("correct horse", export)
    assert crypto.get_master_key() == key_a


def test_a_moved_store_decrypts_after_export_import(crypto, tmp_path, monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    blob = crypto.encrypt_store({"secret": "MOVE-ME"})
    export = str(tmp_path / "key.cfkey")
    crypto.export_master_key("pw", export)
    os.remove(crypto._master_key_path())
    crypto.import_master_key("pw", export)
    assert crypto.decrypt_store(blob) == {"secret": "MOVE-ME"}


def test_export_file_holds_no_plaintext_key(crypto, tmp_path, monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    crypto.encrypt_store({"api": "V"})
    key_a = crypto.get_master_key()
    export = str(tmp_path / "key.cfkey")
    crypto.export_master_key("pw", export)
    blob = open(export, "rb").read()
    assert key_a not in blob and b"__coreforged_key_export__" in blob


def test_import_with_wrong_passphrase_is_refused(crypto, tmp_path, monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    crypto.encrypt_store({"api": "V"})
    export = str(tmp_path / "key.cfkey")
    crypto.export_master_key("right", export)
    os.remove(crypto._master_key_path())
    with pytest.raises(ValueError):
        crypto.import_master_key("wrong", export)
    assert not crypto.master_key_exists()


def test_import_refuses_to_overwrite_a_different_key(crypto, tmp_path, monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    crypto.encrypt_store({"api": "V"})
    export = str(tmp_path / "key.cfkey")
    crypto.export_master_key("pw", export)
    os.remove(crypto._master_key_path())
    crypto._write_key_file(crypto._new_master_key())  # a DIFFERENT key already on this machine
    with pytest.raises(ValueError):
        crypto.import_master_key("pw", export)


def _secret_service_here():
    # Opt-in only (his word, 2026-11-01): a normal test run never touches a real keyring, which could raise
    # an unlock or create dialog. Set COREFORGED_LIVE_SECRET_SERVICE=1 only inside an isolated D-Bus session
    # with a throwaway keyring (dbus-run-session, throwaway XDG folders, no DISPLAY).
    if os.environ.get("COREFORGED_LIVE_SECRET_SERVICE") != "1":
        return False
    if not sys.platform.startswith("linux"):
        return False
    try:
        import shutil
        import subprocess
        from checkout_fixtures import child_env
        if not shutil.which("secret-tool"):
            return False
        p = subprocess.run(["secret-tool", "lookup", "service", "x", "account", "y"], capture_output=True,
                           timeout=10, env=child_env(checkout=False))
        return p.returncode in (0, 1) and b"dbus" not in (p.stderr or b"").lower()
    except Exception:
        return False


@pytest.mark.skipif(not _secret_service_here(),
                    reason="live Secret Service tests are opt-in: set COREFORGED_LIVE_SECRET_SERVICE=1 inside an isolated D-Bus session")
def test_linux_secret_service_end_to_end(crypto):
    import cfkr_keystore as ks
    store = ks.get_master_key_store()
    assert store is not None and store.kind == "secretservice"
    blob = crypto.encrypt_store({"api": "V"})
    assert crypto.decrypt_store(blob) == {"api": "V"}
    assert not os.path.exists(crypto._master_key_path())
    store.delete(ks.MASTER_KEY_ACCOUNT)  # don't leave it in the developer's keyring
