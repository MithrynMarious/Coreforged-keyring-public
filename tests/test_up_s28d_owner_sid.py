"""The activation record is made owner-only for the account this process runs as, found by its SID, whatever the
USERNAME variable names. Another account's name, a group's, or no account's never gets the record. (UPGRADEPATH-265
S-28d)
"""
from __future__ import annotations

import importlib
import os
import subprocess

import pytest

from checkout_fixtures import child_env

pytestmark = pytest.mark.skipif(os.name != "nt", reason="the access list is Windows'; POSIX records get 0o600")
NAME = "s28d-owner"


def access_list(path):
    shown = subprocess.run(["icacls", str(path)], capture_output=True, text=True, env=child_env(checkout=False)).stdout
    return [line.lower() for line in shown.splitlines() if ":(" in line]


def this_account():
    done = subprocess.run(["whoami"], capture_output=True, text=True, env=child_env(checkout=False))
    return done.stdout.strip().lower()


@pytest.mark.parametrize("named", ["Everyone", "Users", "s28d-no-such-account"])
def test_the_record_grants_only_the_current_user_whatever_username_names(monkeypatch, tmp_path, named):
    lic = importlib.import_module("coreforged_mcp.cfmcp_licensing")
    monkeypatch.setattr(lic, "_CACHE_DIR", str(tmp_path / "licenses"))
    monkeypatch.setenv("USERNAME", named)
    assert lic._write_cache(NAME, {"valid": True})
    aces = access_list(tmp_path / "licenses" / f"{NAME}.json")
    assert len(aces) == 1 and f"{this_account()}:(" in aces[0] and "(i)" not in aces[0]
