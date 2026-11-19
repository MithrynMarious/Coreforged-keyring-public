"""WP04 round C2d5, item 8: the owner log's lock works across processes (Weld's own C2f limit).

An owner may run the gateway in two AI apps at once. Two processes appending to the log at the same time must never give two entries one
number, or the check would call a whole log broken and alarm the owner. An OS file lock around each append keeps them in turn. Both
processes run without a keystore here (COREFORGED_MASTER_KEY_BACKEND=file), so the test checks the chain and the numbers.
"""
from __future__ import annotations

import pathlib
import subprocess
import sys

from checkout_fixtures import child_env
from coreforged_mcp import cfmcp_gate as g

SRC = str(pathlib.Path(g.__file__).resolve().parents[1])
APPENDS = 60
SCRIPT = (
    "import os, sys, time\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from coreforged_mcp import cfmcp_gate as g\n"
    "while not os.path.exists(sys.argv[3]):\n"
    "    time.sleep(0.01)\n"
    "for i in range(int(sys.argv[4])):\n"
    "    assert g.log_owner_event('process ' + sys.argv[2] + ' event ' + str(i), 'answered')\n"
)


def test_two_processes_appending_at_once_keep_the_log_whole(tmp_path, monkeypatch):
    home = tmp_path / "home"
    env = child_env(home, COREFORGED_MASTER_KEY_BACKEND="file")  # the checkout's src, the test's own home, no keystore
    go = tmp_path / "go"
    procs = [subprocess.Popen([sys.executable, "-c", SCRIPT, SRC, name, str(go), str(APPENDS)], env=env) for name in "ab"]
    go.write_text("go", encoding="utf-8")  # both start together
    assert all(p.wait(timeout=120) == 0 for p in procs)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(g, "_log_store", lambda: None)
    assert g.check_owner_log() == {"whole": True, "entries": 2 * APPENDS, "anchored": False}
