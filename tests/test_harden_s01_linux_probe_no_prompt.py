"""S-01 (the WSL dialog incident): the Linux availability probe must never raise a keyring dialog.
It checks the default collection's existence and lock state over D-Bus (gdbus) -- never with
`secret-tool store`, which would ask GNOME to create a keyring when none exists, or unlock a locked
one. subprocess/gdbus are mocked, so this runs on any platform."""
import importlib.util
import shutil
import subprocess
import sys
import types
from pathlib import Path

KEYRING_DIR = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"


def _load():
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    spec = importlib.util.spec_from_file_location("_ks_noprompt", KEYRING_DIR / "cfkr_keystore.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tools_present(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/" + name)


def test_no_default_collection_is_not_usable(monkeypatch):
    ks = _load()
    _tools_present(monkeypatch)
    monkeypatch.setattr(ks, "_gdbus_call", lambda path, method, *a: "(objectpath '/',)")
    ks._secret_service_usable = None
    assert ks._secret_service_available() is False, "no default collection -> file, without a create prompt"


def test_locked_collection_is_not_usable(monkeypatch):
    ks = _load()
    _tools_present(monkeypatch)

    def fake(path, method, *a):
        if "ReadAlias" in method:
            return "(objectpath '/org/freedesktop/secrets/collection/login',)"
        return "(<true>,)"  # Locked = true

    monkeypatch.setattr(ks, "_gdbus_call", fake)
    ks._secret_service_usable = None
    assert ks._secret_service_available() is False, "a locked collection -> file, without an unlock prompt"


def test_unlocked_default_collection_is_usable(monkeypatch):
    ks = _load()
    _tools_present(monkeypatch)

    def fake(path, method, *a):
        if "ReadAlias" in method:
            return "(objectpath '/org/freedesktop/secrets/collection/login',)"
        return "(<false>,)"  # Locked = false

    monkeypatch.setattr(ks, "_gdbus_call", fake)
    ks._secret_service_usable = None
    assert ks._secret_service_available() is True, "an unlocked default collection -> use the Service"


def test_probe_never_invokes_secret_tool_or_a_store(monkeypatch):
    ks = _load()
    _tools_present(monkeypatch)
    seen = []

    def fake_run(argv, *a, **k):
        seen.append(list(argv))
        return types.SimpleNamespace(returncode=0, stdout="(objectpath '/',)", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    ks._secret_service_usable = None
    ks._secret_service_available()
    flat = [tok for call in seen for tok in call]
    assert "secret-tool" not in flat, "the probe must not run secret-tool"
    assert "store" not in flat, "the probe must never store (no create/unlock dialog)"
    assert any("gdbus" in call[0] for call in seen if call), "the probe reads collection state over gdbus"
