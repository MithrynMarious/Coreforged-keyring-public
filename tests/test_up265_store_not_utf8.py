"""A store that isn't UTF-8 when the KeyRing's writer reads it under its lock is refused and left byte for byte
(LAUNCHTRAIN-266 S-08, bullet S08d item 6; S08b's open question 4).

The merge with released 1.3.0 made _read_current, the read update_store makes under the store's lock, turn a store that
isn't valid UTF-8 into StoreDecryptError, where it used to let UnicodeDecodeError out. No committed test covered it: with
the guard removed, nothing failed. keyring add reads the store once before it writes (_load_store), and that read refuses a
store that is already not text, so the guard is reached only when the store stops being text between that read and the
write: the window test_up265_s06b_fixes.py's newer-store test uses. Here a store saved as UTF-16 (what Notepad's "Unicode"
does) turns up in that window, and `coreforged-mcp keyring add` refuses it with its own error line and exit 1, writes
nothing and leaves the file as it found it. Without the guard the UnicodeDecodeError escapes the command.

Runs `coreforged-mcp keyring add` through main() under the test's scratch HOME; the key and its value are made up.
"""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from guide_cli_fixtures import SRC, run

PLUGIN = SRC / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_crypto  # noqa: E402  (the KeyRing's own, which keyring add writes through)
import cfkr_intake  # noqa: E402

VALUE = "UP265-S08D-MADE-UP-VALUE-0006"


def _load_as(monkeypatch, dotted_name, path):
    spec = importlib.util.spec_from_file_location(dotted_name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, dotted_name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def ring(monkeypatch):
    monkeypatch.setattr(cfkr_crypto, "_restrict_file_permissions", lambda path: None)  # icacls is a process per call
    home = Path.home()
    store = home / ".coreforged" / "keyring" / ".secrets.json"
    cfkr_crypto.update_store(str(store), {"alpha": "UP265-S08D-MADE-UP-ALPHA"})
    cli = _load_as(monkeypatch, "_up265_store_not_utf8_cli", SRC / "cfmcp_cli.py")
    return types.SimpleNamespace(cli=cli, store=store, key=Path(cfkr_crypto._master_key_path()), home=home)


def test_keyring_add_refuses_a_store_that_stopped_being_text_before_its_write_and_leaves_it_byte_for_byte(
        ring, monkeypatch, capsys, tmp_path):
    value_file = tmp_path / "value.txt"
    value_file.write_text(VALUE, encoding="utf-8")
    key_before = ring.key.read_bytes()
    as_utf16 = ring.store.read_bytes().decode("utf-8").encode("utf-16")
    real, seen = cfkr_intake.update_store, []

    def stops_being_text(path, changes=None, remove=(), **kw):
        Path(path).write_bytes(as_utf16)  # after keyring add's own read, before the writer's read under the lock
        seen.append(path)
        return real(path, changes, remove, **kw)

    monkeypatch.setattr(cfkr_intake, "update_store", stops_being_text)
    code, out, err = run(ring, monkeypatch, capsys,
                         "keyring", "add", "cli-key", "--from-file", str(value_file), "--grant", "ops")
    assert seen == [str(ring.store)], "the writer ran, on a store that was no longer text"
    assert code == 1, err
    assert err.startswith(f"error: the store at '{ring.store}' ") and "nothing was written" in err
    assert "Traceback" not in err and "UnicodeDecodeError" not in err and VALUE not in out + err
    assert ring.store.read_bytes() == as_utf16, "left byte for byte"
    assert ring.key.read_bytes() == key_before and not list(ring.store.parent.glob("*.tmp"))
    assert not (ring.store.parent / "permissions.json").exists(), "nothing past the store was written"
    assert not (ring.store.parent / "secret_manifest.json").exists()
