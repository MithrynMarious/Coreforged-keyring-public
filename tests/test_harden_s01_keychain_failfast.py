"""S-01 round 3 (Mark42's Mac run): on macOS the keystore fails fast when there is no default
keychain, so no `security` write hangs on a dialog; and a test/self-check can target an explicit
keychain via COREFORGED_KEYSTORE_KEYCHAIN. subprocess is mocked, so this runs on any platform."""
import importlib.util
import os
import subprocess
import sys
import types
from pathlib import Path

KEYRING_DIR = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
KEY = b"-Ab_cd0123456789-XYZ_abcDEF=="  # begins with '-' on purpose


def _load():
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    spec = importlib.util.spec_from_file_location("_ks_failfast", KEYRING_DIR / "cfkr_keystore.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _mock_runs(monkeypatch, default_keychain_rc=0):
    calls = []

    def fake_run(argv, *args, **kwargs):
        calls.append({"argv": list(argv), "input": kwargs.get("input")})
        rc = default_keychain_rc if "default-keychain" in argv else 0
        return types.SimpleNamespace(returncode=rc, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def test_no_default_keychain_fails_fast_to_no_keystore_without_a_write(monkeypatch):
    ks = _load()
    monkeypatch.setattr(os, "name", "posix")          # skip the Windows DPAPI branch
    monkeypatch.setattr(ks.sys, "platform", "darwin")  # take the macOS branch
    monkeypatch.delenv("COREFORGED_MASTER_KEY_BACKEND", raising=False)
    monkeypatch.delenv("COREFORGED_KEYSTORE_KEYCHAIN", raising=False)
    calls = _mock_runs(monkeypatch, default_keychain_rc=1)  # no default keychain
    assert ks.get_master_key_store() is None, "no reachable keychain -> file fallback"
    assert any("default-keychain" in c["argv"] for c in calls), "it probed the default keychain"
    assert not any("add-generic-password" in c["argv"] for c in calls), "no write was attempted (so no dialog)"


def test_override_checks_the_file_and_never_probes_the_default(monkeypatch, tmp_path):
    ks = _load()
    kc = tmp_path / "login.keychain-db"
    kc.write_bytes(b"x")
    monkeypatch.setenv("COREFORGED_KEYSTORE_KEYCHAIN", str(kc))
    calls = _mock_runs(monkeypatch)
    assert ks._keychain_available() is True
    assert not any("default-keychain" in c["argv"] for c in calls), "an explicit keychain is checked by file, not probed"


def test_override_targets_the_named_keychain_and_keeps_the_key_off_argv(monkeypatch, tmp_path):
    ks = _load()
    kc = str(tmp_path / "login.keychain-db")
    monkeypatch.setenv("COREFORGED_KEYSTORE_KEYCHAIN", kc)
    calls = _mock_runs(monkeypatch)
    store = ks._KeychainKeyStore()
    store.set("master_key", KEY)
    store.get("master_key")
    store.delete("master_key")
    set_call, get_call, del_call = calls[0], calls[1], calls[2]
    assert set_call["argv"][:2] == ["security", "-i"] and KEY.decode() not in " ".join(set_call["argv"])
    assert set_call["input"].decode("utf-8").rstrip("\n").endswith(kc), "the set command names the keychain last"
    assert KEY in set_call["input"], "the key is on stdin"
    assert get_call["argv"][-1] == kc and del_call["argv"][-1] == kc, "get and delete name the keychain last"


def test_without_override_the_commands_match_the_default_form(monkeypatch):
    ks = _load()
    monkeypatch.delenv("COREFORGED_KEYSTORE_KEYCHAIN", raising=False)
    calls = _mock_runs(monkeypatch)
    store = ks._KeychainKeyStore()
    store.set("master_key", KEY)
    store.get("master_key")
    assert calls[0]["argv"] == ["security", "-i"], "set still drives security via stdin"
    assert calls[0]["input"].decode("utf-8") == f"add-generic-password -s coreforged-keyring -a master_key -U -w {KEY.decode()}\n"
    assert calls[1]["argv"] == ["security", "find-generic-password", "-s", "coreforged-keyring", "-a", "master_key", "-w"]


def test_whitespace_keychain_path_is_refused(monkeypatch):
    ks = _load()
    monkeypatch.setenv("COREFORGED_KEYSTORE_KEYCHAIN", "/has a space/login.keychain-db")
    import pytest
    with pytest.raises(ks.KeyStoreError):
        ks._keychain_path()
