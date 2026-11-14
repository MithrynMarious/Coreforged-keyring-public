"""`keyring revoke-grant` is the command's name, and `ungrant` is gone (1.5.4, UNBOXING-228 S-41, run 2).

The Magistrate named the command that takes back one grant: `keyring revoke-grant NAME --grant CALLER`. `ungrant` was its
draft name and never shipped, so it has no alias. What the command does is tests/test_unboxing_s41_keyring_own_name.py's,
which as committed still calls `ungrant`; its staged copy with the rename only is
tests/proposed_154_s41b/test_unboxing_s41_keyring_own_name.py.proposed, and it runs in place of the committed file until
he sits it. These tests hold what the rename adds: the new name works through both parsers, the old one is refused by
both, the gateway's help lists the new one only, and no shipped file names the old one.

Every test runs under a scratch HOME with fabricated values.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

# The KeyRing and a tool call need these loaded at collection (test_f129_remove_drops_empty_caller.py does the same).
import cryptography.fernet  # noqa: F401
import mcp.server.fastmcp  # noqa: F401

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
PLUGIN = SRC / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_crypto as crypto  # noqa: E402
import cfkr_intake as intake  # noqa: E402

STORE = {"alpha": "s41b-fake-alpha-0001", "beta": "s41b-fake-beta-0002"}
MANIFEST = {"secrets": {"alpha": {"service": "svc-a", "description": "the first"},
                        "beta": {"service": "svc-b", "description": "the second"}}}
GRANTS = {"demiourgia": ["alpha", "beta"], "pmm": ["alpha"], "_default": []}
OLD_NAME = re.compile(r"(?<![A-Za-z])ungrant(?![A-Za-z])")  # the command, not the English word "ungranted"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("KEYRING_SECRET_STORE", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(crypto, "_restrict_file_permissions", lambda path: None)
    monkeypatch.setattr(crypto, "_LOCK_POLL", 0.01)
    return h


def _build(home, permissions: dict) -> Path:
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True, exist_ok=True)
    crypto.update_store(str(ring / ".secrets.json"), STORE)
    (ring / "secret_manifest.json").write_text(json.dumps(MANIFEST, indent=2), encoding="utf-8")
    (ring / "permissions.json").write_text(json.dumps(permissions, indent=2), encoding="utf-8")
    return ring


def _grants(ring: Path) -> dict:
    return json.loads((ring / "permissions.json").read_text(encoding="utf-8"))


def _snapshot(ring: Path) -> dict:
    return {str(p.relative_to(ring)): p.read_bytes() for p in sorted(ring.rglob("*")) if p.is_file()}


def test_the_intake_takes_revoke_grant(home, capsys):
    ring = _build(home, GRANTS)
    assert intake.main(["revoke-grant", "alpha", "--grant", "demiourgia"]) == 0
    assert _grants(ring) == {"demiourgia": ["beta"], "pmm": ["alpha"], "_default": []}
    assert crypto.decrypt_store((ring / ".secrets.json").read_text(encoding="utf-8")) == STORE


def test_the_gateway_takes_revoke_grant(home, monkeypatch, capsys):
    ring = _build(home, GRANTS)
    cli = _load(SRC / "cfmcp_cli.py", "_s41b_revoke_cli")
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "keyring", "revoke-grant", "alpha", "--grant", "demiourgia"])
    cli.main()
    assert _grants(ring) == {"demiourgia": ["beta"], "pmm": ["alpha"], "_default": []}
    assert "Restart" not in capsys.readouterr().out, "the server reads the grants on every call"


def test_ungrant_is_no_command_in_the_intake_or_the_gateway_so_it_has_no_alias(home, monkeypatch, capsys):
    ring = _build(home, GRANTS)
    before = _snapshot(ring)
    with pytest.raises(SystemExit) as stop:
        intake.main(["ungrant", "alpha", "--grant", "demiourgia"])
    assert stop.value.code == 2 and "invalid choice" in capsys.readouterr().err
    cli = _load(SRC / "cfmcp_cli.py", "_s41b_old_name_cli")
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "keyring", "ungrant", "alpha", "--grant", "demiourgia"])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    assert stop.value.code == 2 and "invalid choice" in capsys.readouterr().err
    assert _snapshot(ring) == before, "the old name took nothing back"


def test_the_gateways_help_lists_revoke_grant_and_never_ungrant(home, monkeypatch, capsys):
    cli = _load(SRC / "cfmcp_cli.py", "_s41b_help_cli")
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "keyring", "--help"])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    out = capsys.readouterr().out
    assert stop.value.code == 0
    assert "revoke-grant" in out and not OLD_NAME.search(out)


def test_no_shipped_file_names_the_old_command():
    hits = [f"{path.relative_to(SRC)}:{number}"
            for path in sorted(SRC.rglob("*.py"))
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
            if OLD_NAME.search(line)]
    assert hits == [], "the draft name is still in: " + ", ".join(hits)
