"""WP04 round C2d6, item 7: the owner log, from CipherWard's C2f notes.

Item 3: one OS lock covers minting the key, the append and setting the head, so two processes at first use share one key and one count.
Item 4: past the first break, the check says whether the entries after it still verify, so a second tampering further on shows too.
Item 5: only the owner's own page writes page entries. Item 7: the check runs again only when the log, its head or its key has changed.
Scratch only: HOME, USERPROFILE and COREFORGED_KEYSTORE_DIR point at the test's own folder.
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

from checkout_fixtures import child_env
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as wp

SRC = str(pathlib.Path(g.__file__).resolve().parents[1])


class Keystore:
    def __init__(self):
        self.held = {}

    def get(self, name):
        return self.held.get(name)

    def set(self, name, value):
        self.held[name] = value


@pytest.fixture
def scratch(monkeypatch, tmp_path):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    monkeypatch.setenv("COREFORGED_KEYSTORE_DIR", str(tmp_path / "keystore"))
    if hasattr(g, "_log_state"):
        monkeypatch.setitem(g._log_state, "stopped", False)
    return tmp_path


def test_item7_the_check_runs_again_only_when_something_changed(scratch, monkeypatch):
    kept = Keystore()
    monkeypatch.setattr(g, "_log_store", lambda: kept)
    assert g.log_owner_event("spend yes", "answered")
    calls = {"n": 0}
    real = g._entry_fault

    def counting(*a, **kw):
        calls["n"] += 1
        return real(*a, **kw)

    monkeypatch.setattr(g, "_entry_fault", counting)
    g.check_owner_log()
    first = calls["n"]
    for _ in range(5):
        g.check_owner_log()
    assert calls["n"] == first  # nothing changed: no entry walked again
    assert g.log_owner_event("spend skip", "answered")
    g.check_owner_log()
    assert calls["n"] > first
