"""WP04 round C2d6, items 3, 4, 5 and 7: the owner log, from CipherWard's C2f notes.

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


def rows():
    return pathlib.Path(g.owner_log_path()).read_bytes().splitlines()


def write(lines):
    pathlib.Path(g.owner_log_path()).write_bytes(b"".join(line + b"\n" for line in lines))


def test_item3_two_processes_at_first_use_share_one_key_and_one_count(scratch, monkeypatch):
    script = ("import os, sys, time\nsys.path.insert(0, sys.argv[1])\nfrom coreforged_mcp import cfmcp_gate as g\n"
              "while not os.path.exists(sys.argv[3]):\n    time.sleep(0.01)\n"
              "for i in range(40):\n    assert g.log_owner_event('process ' + sys.argv[2] + ' event ' + str(i), 'answered')\n")
    env = child_env(scratch / "home", COREFORGED_KEYSTORE_DIR=str(scratch / "keystore"))
    go = scratch / "go"
    procs = [subprocess.Popen([sys.executable, "-c", script, SRC, name, str(go)], env=env) for name in "ab"]
    go.write_text("go", encoding="utf-8")
    assert all(p.wait(timeout=180) == 0 for p in procs)
    numbers = [json.loads(line)["n"] for line in rows()]
    assert numbers == list(range(1, 81))
    result = g.check_owner_log()  # the real keystore code, pointed at scratch
    assert result["whole"] is True and result["entries"] == 80


def test_item4_a_second_tampering_after_the_first_break_shows(scratch, monkeypatch):
    kept = Keystore()
    monkeypatch.setattr(g, "_log_store", lambda: kept)
    for n in range(5):
        assert g.log_owner_event(f"event {n}", "answered")
    lines = rows()
    write(lines[:1] + lines[2:])  # entry 2 deleted
    result = g.check_owner_log()
    assert (result["first_broken"], result["after"]) == (2, True) and g.owner_log_line(result).endswith("The entries after it check out.")
    lines = rows()
    lines[3] = lines[3].replace(b"event 4", b"event X")  # and a later entry edited
    write(lines)
    result = g.check_owner_log()
    assert (result["first_broken"], result["after"]) == (2, False)
    assert g.owner_log_line(result).endswith("Some entries after it don't check out either.")


def test_item5_a_page_that_isnt_the_owners_writes_no_page_entries(scratch, monkeypatch):
    kept = Keystore()
    monkeypatch.setattr(g, "_log_store", lambda: kept)
    g.clear_spend()
    for _ in range(3):
        wp._spend_answer("yes", False, "made-up-id")
    assert not pathlib.Path(g.owner_log_path()).exists() or rows() == []
