"""The KeyRing's records, its manifest, grants and callers, are read and written under one lock, records.lock in the
user's keyring folder in every layout. `keyring add` reads them again after its prompt, a removal racing add's
write-back waits for that lock, and no writer makes a file in a package or plugin folder.

Safety: HOME, USERPROFILE, APPDATA, LOCALAPPDATA and the keystore folder point at tmp_path, asserted before the
calls, and every value is a fake marked for the key scanner. The prompt is a stand-in; nothing reads a terminal.
The race is ordered by events, never by timing.
"""
import contextlib
import json
import os
import sys
import threading
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_crypto as crypto  # noqa: E402
import cfkr_intake as intake  # noqa: E402
import cfkr_hostbind_cli as hostbind  # noqa: E402

ALPHA = "S14-FAKE-VALUE-ALPHA-0001"  # pragma: allowlist secret
GAMMA = "S14-FAKE-VALUE-GAMMA-0003"  # pragma: allowlist secret


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setenv("COREFORGED_KEYSTORE_DIR", str(tmp_path / "ks"))
    for var in ("KEYRING_SECRET_STORE", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(crypto, "_restrict_file_permissions", lambda path: None)
    monkeypatch.setattr(crypto, "_restrict_or_raise", lambda path: None, raising=False)
    monkeypatch.setattr(crypto, "_LOCK_POLL", 0.01)
    assert Path(os.path.expanduser("~")).resolve().is_relative_to(tmp_path.resolve())
    assert Path(crypto._master_key_path()).resolve().is_relative_to(tmp_path.resolve())
    return h


def _ring(home) -> Path:
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True, exist_ok=True)
    crypto.update_store(str(ring / ".secrets.json"), {"alpha": ALPHA})
    (ring / "secret_manifest.json").write_text(json.dumps(
        {"secrets": {"alpha": {"service": "svc-a", "description": "the first"}}}, indent=2), encoding="utf-8")
    (ring / "permissions.json").write_text(json.dumps({"solo": ["alpha"], "_default": []}, indent=2),
                                           encoding="utf-8")
    return ring


def _records(ring):
    return (json.loads((ring / "permissions.json").read_text(encoding="utf-8")),
            json.loads((ring / "secret_manifest.json").read_text(encoding="utf-8")))


def _typed(monkeypatch, typed):
    monkeypatch.setattr(intake, "_require_terminal", lambda flag: None)
    monkeypatch.setattr(intake, "_prompt_hidden", typed)


def test_a_removal_made_during_the_prompt_stays_removed(home, monkeypatch, capsys):
    ring = _ring(home)

    def typed(name, declared):
        assert intake.main(["remove", "alpha"]) == 0  # another process takes alpha off while the person types
        return GAMMA

    _typed(monkeypatch, typed)
    assert intake.main(["add", "gamma", "--grant", "solo", "--prompt"]) == 0

    grants, manifest = _records(ring)
    assert not any("alpha" in names for names in grants.values()), "the removed grant was written back"
    assert "alpha" not in manifest.get("secrets", {}), "the removed entry was written back"
    assert grants.get("solo") == ["gamma"] and "gamma" in manifest["secrets"]
    out = capsys.readouterr()
    assert ALPHA not in out.out + out.err and GAMMA not in out.out + out.err


def test_a_removal_racing_adds_write_back_waits_for_the_records_lock(home, monkeypatch):
    """add holds the lock and has read the records again; at that moment a removal starts in another thread. The
    removal must stop at the lock until add has written, then take alpha off. Events order it, never timing."""
    ring = _ring(home)
    at_lock, done, removal = threading.Event(), threading.Event(), {}
    real_lock, real_commit = getattr(crypto, "records_lock", None), intake._commit

    @contextlib.contextmanager
    def watched(*args, **kwargs):
        if threading.current_thread() is removal.get("thread"):
            at_lock.set()  # the removal has reached the records' lock
        with real_lock(*args, **kwargs):
            yield

    def remove():
        try:
            removal["code"] = intake.main(["remove", "alpha"])
        finally:
            done.set()

    def commit(*args, **kwargs):  # add's write-back: the removal runs now, and either waits at the lock or finishes
        removal["thread"] = threading.Thread(target=remove)
        removal["thread"].start()
        while not (at_lock.is_set() or done.is_set()):
            at_lock.wait(0.01)
        return real_commit(*args, **kwargs)

    monkeypatch.setattr(crypto, "records_lock", watched, raising=False)
    monkeypatch.setattr(intake, "_commit", commit)
    _typed(monkeypatch, lambda name, declared: GAMMA)

    assert intake.main(["add", "gamma", "--grant", "solo", "--prompt"]) == 0
    removal["thread"].join(timeout=60)

    assert removal.get("code") == 0 and at_lock.is_set(), "the removal took the records' lock"
    grants, manifest = _records(ring)
    assert not any("alpha" in names for names in grants.values()), "add's write-back restored the removed grant"
    assert "alpha" not in manifest.get("secrets", {})
    assert grants.get("solo") == ["gamma"]


def test_the_records_lock_is_one_lock_in_the_users_keyring_folder(home):
    assert Path(crypto.records_lock_path()).parent == home / ".coreforged" / "keyring"
    with crypto.records_lock():
        with pytest.raises(crypto.StoreWriteRefused):
            with crypto.records_lock(wait=0.05):
                pass


def _names(folder: Path) -> set:
    """Every file and folder under ``folder`` but Python's own bytecode caches, which an import may write."""
    return {str(p.relative_to(folder)) for p in folder.rglob("*") if "__pycache__" not in p.parts}


def test_no_writer_makes_a_file_in_the_package_or_a_plugin_folder(home, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    package = PLUGIN.parents[1]  # src/coreforged_mcp
    before = _names(package)
    bare = tmp_path / "bare-plugin"  # a bare install keeps its manifest beside the code
    bare.mkdir()
    manifest = bare / "secret_manifest.json"
    manifest.write_text(json.dumps({"secrets": {}}, indent=2), encoding="utf-8")
    ring = _ring(home)

    assert hostbind.main(["--manifest", str(manifest), "list"]) == 0
    _typed(monkeypatch, lambda name, declared: GAMMA)
    assert intake.main(["add", "gamma", "--grant", "solo", "--prompt"]) == 0
    assert intake.main(["remove", "gamma"]) == 0
    assert intake.main(["set-caller", "solo"]) == 0

    assert _names(bare) == {"secret_manifest.json"}, "a file was made beside a bare install's manifest"
    assert _names(package) == before, "a file was made in the package"
    assert (ring / "records.lock").exists(), "the lock is the user's keyring folder's"

from remove_console import a_person_at_the_terminal_for_remove  # noqa: E402,F401  (autouse: stands in for the person `keyring remove` asks)
