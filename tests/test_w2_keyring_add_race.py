"""keyring add under the records lock: a writer that lands while it waits is neither written over nor orphaned.

A second writer (the menu's key form, or another terminal) can get in between the point where add has read its records and
the point where it holds the lock. These tests put one there, with the lock itself as the place it lands, on a ring with no
store yet and on one that has a store. Every value is an invented one; nothing here reaches a keychain or the network.
"""
import contextlib
import json
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_crypto as crypto  # noqa: E402
import cfkr_intake as intake  # noqa: E402
from test_keyring_gates_harden import _file, at_a_console, file_backend, home  # noqa: E402,F401

OTHER = "fake-other-value-0001"  # pragma: allowlist secret
FIRST = "fake-first-value-0002"  # pragma: allowlist secret
SEED = "fake-seed-value-0003"  # pragma: allowlist secret


def _another_writer_first(monkeypatch, during):
    """The first time the add under test takes the records lock, another writer gets in ahead of it and does ``during``
    (a callable returning what to remember). The guard is set before that writer runs, or its own lock would recurse."""
    real, seen = crypto.records_lock, []

    @contextlib.contextmanager
    def lock(*args, **kwargs):
        if not seen:
            seen.append("entered")
            seen.append(during())
        with real(*args, **kwargs):
            yield
    monkeypatch.setattr(crypto, "records_lock", lock)
    return seen


def _add(tmp_path, name, value, *extra):
    path = _file(tmp_path, f"{name}-{value[-4:]}.txt", value)
    return intake.main(["add", name, "--from-file", str(path), "--grant", "my-agent", *extra])


def _ring():
    """What the ring holds as the server reads it: the store, the names the manifest lists, the names granted."""
    store = intake._load_store(intake._store_path()[1])
    manifest = intake._manifest_names(intake._read_json(intake._state_path("secret_manifest.json")[1]))
    perms = intake._read_json(intake._state_path("permissions.json")[1])
    return store, manifest, {n for v in perms.values() if isinstance(v, list) for n in v}


def _ledger(home_dir, name):
    path = home_dir / ".coreforged" / "keyring" / "checkout_ledger.jsonl"
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [line["status"] for line in lines if line.get("secret") == name]


def _fresh():
    source, target = intake._store_path()
    assert source != target and not Path(target).exists()  # no store yet: the store path still points at the plugin folder


def test_two_adds_of_one_name_on_a_fresh_ring_keep_the_first(home, file_backend, tmp_path, monkeypatch, capsys):
    _fresh()
    seen = _another_writer_first(monkeypatch, lambda: _add(tmp_path, "first", OTHER))
    rc = _add(tmp_path, "first", FIRST)
    assert seen[1] == 0 and rc == 1  # the other writer got in first, so this add is refused
    assert "already on the ring" in capsys.readouterr().err
    store, manifest, granted = _ring()
    assert store["first"] == OTHER and manifest == {"first"} and granted == {"first"}
    assert _ledger(home, "first") == ["added"]  # one line: the refused add wrote none


def test_two_adds_of_one_name_on_a_ring_with_a_store_keep_the_first(home, file_backend, tmp_path, monkeypatch, capsys):
    assert _add(tmp_path, "seed", SEED) == 0
    seen = _another_writer_first(monkeypatch, lambda: _add(tmp_path, "first", OTHER))
    rc = _add(tmp_path, "first", FIRST)
    assert seen[1] == 0 and rc == 1
    assert "already on the ring" in capsys.readouterr().err
    store, manifest, granted = _ring()
    assert store["first"] == OTHER and store["seed"] == SEED and manifest == granted == {"first", "seed"}
    assert _ledger(home, "first") == ["added"]


def test_an_add_of_another_name_on_a_fresh_ring_leaves_the_other_key_listed_and_granted(home, file_backend, tmp_path,
                                                                                        monkeypatch):
    _fresh()
    seen = _another_writer_first(monkeypatch, lambda: _add(tmp_path, "other", OTHER))
    assert _add(tmp_path, "first", FIRST) == 0 and seen[1] == 0
    store, manifest, granted = _ring()
    assert store == {"first": FIRST, "other": OTHER}  # both reached the store
    assert manifest == {"first", "other"} and granted == {"first", "other"}  # and both are listed and served


def test_an_add_of_another_name_on_a_ring_with_a_store_keeps_all_three(home, file_backend, tmp_path, monkeypatch):
    assert _add(tmp_path, "seed", SEED) == 0
    seen = _another_writer_first(monkeypatch, lambda: _add(tmp_path, "other", OTHER))
    assert _add(tmp_path, "first", FIRST) == 0 and seen[1] == 0
    store, manifest, granted = _ring()
    assert set(store) == manifest == granted == {"seed", "first", "other"}


def test_replace_still_replaces_and_the_ledger_says_so(home, file_backend, tmp_path, at_a_console):
    assert _add(tmp_path, "first", OTHER) == 0
    at_a_console(["first"])  # --replace asks the key's name at the terminal
    assert _add(tmp_path, "first", FIRST, "--replace") == 0
    assert _ring()[0]["first"] == FIRST
    assert _ledger(home, "first") == ["added", "replaced"]


def test_replace_given_overwrites_a_key_that_landed_while_waiting_and_says_so(home, file_backend, tmp_path, monkeypatch,
                                                                              at_a_console):
    at_a_console(["first"])
    seen = _another_writer_first(monkeypatch, lambda: _add(tmp_path, "first", OTHER))
    assert _add(tmp_path, "first", FIRST, "--replace") == 0 and seen[1] == 0  # the person asked for the overwrite
    assert _ring()[0]["first"] == FIRST
    assert _ledger(home, "first") == ["added", "replaced"]  # and the ledger knows the name was there under the lock
