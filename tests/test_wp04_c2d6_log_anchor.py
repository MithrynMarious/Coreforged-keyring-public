"""WP04 round C2d6, item 1: no broken log reads "whole" or "no keystore" (CipherWard's C2f finding 1, from its probes).

On Windows the keystore keeps the log's key as a DPAPI blob in a plain file, which file tools can delete. So anchored entries with no key
or no head read as broken, a key is never minted over anchored entries, "no keystore" is said only when the computer has none, and the
head with its ever-anchored mark lives in the registry (HKCU), out of file tools' reach. Scratch only: the keystore is a dict here, the
home and COREFORGED_KEYSTORE_DIR are the test's own, and the registry is a stand-in module, never the real one.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import types

import pytest

from coreforged_mcp import cfmcp_gate as g


class Keystore:
    def __init__(self):
        self.held = {}

    def get(self, name):
        return self.held.get(name)

    def set(self, name, value):
        self.held[name] = value


@pytest.fixture
def store(monkeypatch, tmp_path):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    monkeypatch.setenv("COREFORGED_KEYSTORE_DIR", str(tmp_path / "keystore"))
    kept = Keystore()
    monkeypatch.setattr(g, "_log_store", lambda: kept)
    if hasattr(g, "_log_state"):
        monkeypatch.setitem(g._log_state, "stopped", False)
    return kept


def three():
    for n in range(3):
        assert g.log_owner_event(f"event {n + 1}", "answered")


def rows():
    return pathlib.Path(g.owner_log_path()).read_bytes().splitlines()


def write(lines):
    pathlib.Path(g.owner_log_path()).write_bytes(b"".join(line + b"\n" for line in lines))


def plain_chain(n):
    out, prev = [], "0" * 64
    for i in range(1, n + 1):
        line = json.dumps({"n": i, "at": "2026-11-19T00:00:00+00:00", "event": "nothing happened", "outcome": "answered", "detail": "",
                           "prev": prev, "anchored": False}, sort_keys=True).encode("utf-8")
        out.append(line)
        prev = hashlib.sha256(line).hexdigest()
    return out


def test_the_head_deleted_and_the_tail_cut_reads_broken(store):
    three()
    store.held.pop("owner_log_head")
    write(rows()[:2])
    result = g.check_owner_log()
    assert result["whole"] is False and result["why"] == "head_missing"


def test_the_key_deleted_and_the_log_rewritten_reads_broken_never_no_keystore(store):
    three()
    store.held.pop("owner_log_key")
    write(plain_chain(3))
    result = g.check_owner_log()
    assert result["whole"] is False and result["why"] == "key_missing"
    assert "no keystore" not in g.owner_log_line(result)


def test_a_junked_key_reads_broken(store):
    three()
    store.held["owner_log_key"] = b"\x00" * 32
    assert g.check_owner_log()["why"] == "mac"


def test_no_new_key_is_minted_over_anchored_entries(store):
    three()
    store.held.pop("owner_log_key")
    assert g.log_owner_event("spend yes", "answered") is False and "owner_log_key" not in store.held
    assert len(rows()) == 3 and g.check_owner_log()["why"] == "key_missing"


def test_no_keystore_is_said_only_when_the_computer_has_none(store, monkeypatch):
    monkeypatch.setattr(g, "_log_store", lambda: None)
    three()
    assert "no keystore to anchor it" in g.owner_log_line()
    monkeypatch.setattr(g, "_log_store", lambda: store)  # a keystore turns up: entries from before it still read whole
    assert g.log_owner_event("spend yes", "answered") and g.check_owner_log() == {"whole": True, "entries": 4, "anchored": True}


def test_on_windows_the_head_goes_in_the_registry_and_a_test_never_reaches_it(monkeypatch):
    assert g._keystore_redirected() is True  # under this harness: the head stays beside the scratch keystore
    held = {}
    fake = types.ModuleType("winreg")
    fake.HKEY_CURRENT_USER, fake.REG_SZ = "HKCU", 1

    class Key:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def open_key(root, path):
        if (root, path) not in held:
            raise OSError("absent")
        return Key((root, path))

    fake.OpenKey = open_key
    fake.CreateKey = lambda root, path: (held.setdefault((root, path), {}), Key((root, path)))[1]
    fake.QueryValueEx = lambda key, name: (held[key.path][name], 1)
    fake.SetValueEx = lambda key, name, _r, kind, value: held[key.path].__setitem__(name, value)
    monkeypatch.setitem(sys.modules, "winreg", fake)
    head = g._RegistryHead()
    assert head.get() is None
    head.set(b'{"n": 3}')
    assert head.get() == b'{"n": 3}' and ("HKCU", "Software\\CoreForged\\OwnerLog") in held
