"""The store knows its version and shrinks only on purpose (EPIC-UPGRADEPATH-265 S-06).

crypto.decrypt_store reads the envelope's "v". A v1 store opens, an envelope without "v" opens as v1
(an older KeyRing may have written it), and any other "v" is a store a newer KeyRing wrote: every
reader and writer refuses it with a message of its own that says to update the gateway, never as a
lost key, and no writer replaces it. Every write goes through crypto.update_store, which re-reads the
store under a lock and applies only the keys its caller names, so a write that would drop a key
nobody named is refused, and the gateway and `coreforged-mcp keyring ...` keep each other's keys.

Every test runs under a scratch HOME with a master key of its own and fabricated values.
"""
import argparse
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

# ImportSnapshot (pmm_fixtures.py) drops every module first loaded inside it, and a later dock that
# loads one again breaks, so what the KeyRing and a tool call need is loaded here, at collection.
import cryptography.fernet  # noqa: F401
import mcp.server.fastmcp  # noqa: F401

from checkout_fixtures import child_env

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
PLUGIN = SRC / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_crypto as crypto  # noqa: E402  (the KeyRing's own, which the CLI and the server import by this name)
import cfkr_intake as intake  # noqa: E402

A, B, C, G = "UP265-S06-VALUE-A-0001", "UP265-S06-VALUE-B-0002", "UP265-S06-VALUE-C-0003", "UP265-S06-VALUE-G-0004"
_GONE = object()


def _load(path, name):
    """A module loaded fresh from ``path`` and registered nowhere."""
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
    # File permissions aren't under test here and icacls is a process per call on Windows; one test
    # below checks the writer still restricts both files it touches.
    monkeypatch.setattr(crypto, "_restrict_file_permissions", lambda path: None)
    monkeypatch.setattr(crypto, "_LOCK_POLL", 0.01)
    return h


def _ring(home) -> Path:
    return home / ".coreforged" / "keyring"


@pytest.fixture
def store(home) -> Path:
    """An encrypted store holding two keys."""
    path = _ring(home) / ".secrets.json"
    crypto.update_store(str(path), {"alpha": A, "beta": B})
    return path


def _held(path: Path) -> dict:
    return crypto.decrypt_store(path.read_text(encoding="utf-8"))


def _set_v(path: Path, version) -> None:
    """Rewrite the envelope's "v", as a KeyRing of another version would have left it."""
    envelope = json.loads(path.read_text(encoding="utf-8"))
    if version is _GONE:
        envelope.pop("v")
    else:
        envelope["v"] = version
    path.write_text(json.dumps(envelope), encoding="utf-8")


def _key_file() -> Path:
    return Path(crypto._master_key_path())


def _value_file(tmp_path, value=C) -> Path:
    path = tmp_path / "incoming" / "value.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return path


# --- the version is read --------------------------------------------------------------------

def test_a_v1_store_opens(store):
    envelope = json.loads(store.read_text(encoding="utf-8"))
    assert envelope["v"] == 1 == crypto.STORE_VERSION
    assert set(envelope) == {"__coreforged_encrypted__", "v", "data"}
    assert _held(store) == {"alpha": A, "beta": B}


def test_an_envelope_without_v_opens_as_v1(store):
    """An older KeyRing may have written it. Treating it as unknown would lock its owner out."""
    _set_v(store, _GONE)
    assert "v" not in json.loads(store.read_text(encoding="utf-8"))
    assert _held(store) == {"alpha": A, "beta": B}


UNKNOWN = [2, 3, 99, 0, -1, 10 ** 30, "1", "2", "v2", 1.0, 1.5, None, True, False, [1], {"v": 1}]


@pytest.mark.parametrize("version", UNKNOWN, ids=repr)
def test_a_v_this_keyring_does_not_know_is_a_newer_keyring_never_a_lost_key(store, version):
    _set_v(store, version)
    with pytest.raises(crypto.StoreVersionError) as raised:
        crypto.decrypt_store(store.read_text(encoding="utf-8"))
    message = str(raised.value)
    assert isinstance(raised.value, crypto.StoreDecryptError), "every caller that refuses on one refuses on this"
    assert "newer KeyRing" in message and "pipx upgrade coreforged-mcp" in message
    assert not any(word in message.lower() for word in ("master", "decrypt", "lost"))
    assert A not in message and B not in message


def test_a_v_that_is_not_a_small_whole_number_is_never_echoed(store):
    for version in ("X" * 5000, ["Y" * 5000], 10 ** 40):
        _set_v(store, version)
        with pytest.raises(crypto.StoreVersionError) as raised:
            crypto.decrypt_store(store.read_text(encoding="utf-8"))
        assert len(str(raised.value)) < 300 and "XXXX" not in str(raised.value) and "YYYY" not in str(raised.value)


def test_the_message_names_the_format_when_it_is_a_whole_number(store):
    _set_v(store, 2)
    with pytest.raises(crypto.StoreVersionError, match="store format 2"):
        crypto.decrypt_store(store.read_text(encoding="utf-8"))


def test_the_version_is_read_before_the_key_so_a_newer_store_is_never_a_lost_key(store):
    _set_v(store, 2)
    _key_file().unlink()
    with pytest.raises(crypto.StoreDecryptError) as raised:
        crypto.decrypt_store(store.read_text(encoding="utf-8"))
    assert type(raised.value) is crypto.StoreVersionError
    assert not _key_file().exists(), "a read never mints a key"


@pytest.mark.parametrize("version", [1, _GONE], ids=["v1", "no v"])
def test_a_missing_key_file_with_an_encrypted_store_still_gives_the_lost_key_message(store, version):
    _set_v(store, version)
    _key_file().unlink()
    before = store.read_bytes()
    with pytest.raises(crypto.StoreDecryptError) as raised:
        crypto.decrypt_store(store.read_text(encoding="utf-8"))
    assert type(raised.value) is crypto.StoreDecryptError, "not the newer-KeyRing error"
    assert "master key not found" in str(raised.value) and "encrypted store exists" in str(raised.value)
    assert not _key_file().exists() and store.read_bytes() == before


def test_only_an_envelope_is_versioned_a_plaintext_key_named_v_is_just_a_key():
    assert crypto.decrypt_store('{"v": 2, "k": "x"}') == {"v": 2, "k": "x"}


# --- a write never replaces a store this KeyRing doesn't know -----------------------------------

WRITES = {
    "write_secrets": lambda path: crypto.write_secrets(path, {"alpha": A, "beta": B, "gamma": C}),
    "update_store": lambda path: crypto.update_store(path, {"gamma": C}),
    "update_store, a remove": lambda path: crypto.update_store(path, remove=["alpha"]),
    "write_secrets, a remove": lambda path: crypto.write_secrets(path, {"alpha": A}, remove=["beta"]),
}


@pytest.mark.parametrize("write", list(WRITES))
def test_a_write_over_an_unknown_version_store_is_refused_and_the_file_is_untouched(store, write):
    _set_v(store, 2)
    before, key_before = store.read_bytes(), _key_file().read_bytes()
    with pytest.raises(crypto.StoreVersionError):
        WRITES[write](str(store))
    assert store.read_bytes() == before
    assert _key_file().read_bytes() == key_before
    assert not list(store.parent.glob("*.tmp"))


def test_migration_never_touches_a_store_a_newer_keyring_wrote(store):
    _set_v(store, 2)
    before = store.read_bytes()
    assert crypto.migrate_to_encrypted(str(store)) is False
    assert store.read_bytes() == before


def test_a_seed_a_newer_keyring_wrote_is_refused_and_no_store_is_created(home, tmp_path):
    seed = tmp_path / "plugin" / ".secrets.json"
    crypto.update_store(str(seed), {"alpha": A})
    _set_v(seed, 2)
    target = tmp_path / "user" / ".secrets.json"
    with pytest.raises(crypto.StoreVersionError):
        crypto.update_store(str(target), {"beta": B}, seed=str(seed))
    assert not target.exists()


def test_the_cli_refuses_a_newer_keyrings_store_and_says_to_update(home, store, tmp_path, capsys):
    _set_v(store, 2)
    before = store.read_bytes()
    assert intake.main(["add", "cli-key", "--from-file", str(_value_file(tmp_path)), "--grant", "ops"]) == 1
    err = capsys.readouterr().err
    assert "newer KeyRing" in err and "pipx upgrade coreforged-mcp" in err
    assert "master_key" not in err and "master key" not in err and C not in err
    assert store.read_bytes() == before
    assert not (_ring(home) / "permissions.json").exists(), "nothing past the store was written either"


def test_the_master_key_is_never_created_over_an_existing_store_by_a_write(store):
    """A write reads first, so a lost key is refused, never replaced by a new one (crypto.py:100-108)."""
    _key_file().unlink()
    before = store.read_bytes()
    for write in (lambda: crypto.update_store(str(store), {"gamma": C}),
                  lambda: crypto.write_secrets(str(store), {"alpha": A, "beta": B, "gamma": C})):
        with pytest.raises(crypto.StoreDecryptError) as raised:
            write()
        assert "master key not found" in str(raised.value)
    assert not _key_file().exists() and store.read_bytes() == before


def test_a_write_leaves_the_master_key_as_it_was(store):
    key_before = _key_file().read_bytes()
    crypto.update_store(str(store), {"gamma": C})
    crypto.write_secrets(str(store), {"alpha": A, "beta": B, "gamma": C, "delta": G})
    assert _key_file().read_bytes() == key_before


# --- a store shrinks only by the names its writer gives ------------------------------------------

def test_a_write_that_would_drop_an_unnamed_key_is_refused_and_the_file_is_untouched(store):
    before = store.read_bytes()
    with pytest.raises(crypto.StoreWriteRefused) as raised:
        crypto.write_secrets(str(store), {"alpha": A})
    message = str(raised.value)
    assert "beta" in message and "nobody named" in message and "nothing was written" in message
    assert A not in message and B not in message, "names, never values"
    assert store.read_bytes() == before
    assert _held(store) == {"alpha": A, "beta": B}


def test_a_refusal_lists_ten_names_and_counts_the_rest(home):
    path = _ring(home) / ".secrets.json"
    crypto.update_store(str(path), {f"key-{i:02d}": str(i) for i in range(12)})
    before = path.read_bytes()
    with pytest.raises(crypto.StoreWriteRefused, match=r"drop 12 key\(s\) nobody named \(key-00.*key-09, \.\.\.\)"):
        crypto.write_secrets(str(path), {})
    assert path.read_bytes() == before


def test_a_named_remove_deletes_exactly_that_key_and_reports_it(store):
    report = crypto.update_store(str(store), remove=["beta"])
    assert report == {"added": [], "replaced": [], "removed": ["beta"]}
    assert _held(store) == {"alpha": A}


def test_a_whole_write_that_names_its_removals_goes_through(store):
    crypto.write_secrets(str(store), {"alpha": A}, remove=["beta"])
    assert _held(store) == {"alpha": A}


def test_a_remove_names_a_key_exactly_never_a_pattern(store):
    for pattern in ("*", "al*", "alph?", "[a-z]*", "alpha ", "ALPHA", ".*", "alpha|beta"):
        assert crypto.update_store(str(store), remove=[pattern])["removed"] == []
    assert _held(store) == {"alpha": A, "beta": B}


def test_a_bare_string_is_one_name_not_its_letters(store):
    assert crypto.update_store(str(store), remove="beta")["removed"] == ["beta"]
    assert _held(store) == {"alpha": A}


@pytest.mark.parametrize("remove", ["", [""], [1], [None], [("a",)]], ids=repr)
def test_a_name_to_remove_must_be_a_non_empty_string(store, remove):
    before = store.read_bytes()
    with pytest.raises(crypto.StoreWriteRefused, match="non-empty string"):
        crypto.update_store(str(store), remove=remove)
    assert store.read_bytes() == before


def test_a_key_named_to_be_set_and_removed_in_one_write_is_refused(store):
    before = store.read_bytes()
    with pytest.raises(crypto.StoreWriteRefused, match="alpha"):
        crypto.update_store(str(store), {"alpha": C}, remove=["alpha"])
    assert store.read_bytes() == before


def test_a_remove_that_matches_nothing_changes_no_key(store):
    assert crypto.update_store(str(store), remove=["nope"])["removed"] == []
    assert _held(store) == {"alpha": A, "beta": B}


def test_an_update_lands_on_what_the_store_holds_and_reports_the_names(store):
    report = crypto.update_store(str(store), {"alpha": C, "gamma": G})
    assert report == {"added": ["gamma"], "replaced": ["alpha"], "removed": []}
    assert _held(store) == {"alpha": C, "beta": B, "gamma": G}


def test_a_write_from_nothing_makes_a_v1_store_and_its_key(home):
    path = _ring(home) / "nested" / ".secrets.json"
    assert not _key_file().exists()
    crypto.write_secrets(str(path), {"alpha": A})
    assert json.loads(path.read_text(encoding="utf-8"))["v"] == 1
    assert _key_file().exists() and crypto.decrypt_store(path.read_text(encoding="utf-8")) == {"alpha": A}


def test_a_write_encrypts_a_plaintext_store_and_keeps_every_key(home):
    path = _ring(home) / ".secrets.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"alpha": A, "beta": B}), encoding="utf-8")
    crypto.update_store(str(path), {"gamma": C})
    assert crypto.is_encrypted(str(path)) and A not in path.read_text(encoding="utf-8")
    assert _held(path) == {"alpha": A, "beta": B, "gamma": C}


def test_a_whole_write_over_a_plaintext_store_is_guarded_too(home):
    path = _ring(home) / ".secrets.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"alpha": A, "beta": B}), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(crypto.StoreWriteRefused, match="beta"):
        crypto.write_secrets(str(path), {"alpha": A})
    assert path.read_bytes() == before


def test_a_new_store_starts_from_its_seed_and_leaves_it_alone(home, tmp_path):
    seed = tmp_path / "plugin" / ".secrets.json"
    crypto.update_store(str(seed), {"alpha": A})
    seed_before = seed.read_bytes()
    target = tmp_path / "user" / ".secrets.json"
    report = crypto.update_store(str(target), {"beta": B}, seed=str(seed))
    assert report["added"] == ["beta"]
    assert _held(target) == {"alpha": A, "beta": B}
    assert seed.read_bytes() == seed_before


def test_an_existing_store_wins_over_its_seed(home, tmp_path):
    seed = tmp_path / "plugin" / ".secrets.json"
    crypto.update_store(str(seed), {"alpha": A})
    target = tmp_path / "user" / ".secrets.json"
    crypto.update_store(str(target), {"beta": B})
    crypto.update_store(str(target), {"gamma": C}, seed=str(seed))
    assert _held(target) == {"beta": B, "gamma": C}


@pytest.mark.parametrize("content", ["", "{", "[]", '"text"', "null"], ids=repr)
def test_a_store_that_cannot_be_read_is_refused_never_treated_as_empty(home, content):
    path = _ring(home) / ".secrets.json"
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    with pytest.raises(crypto.StoreDecryptError):
        crypto.update_store(str(path), {"alpha": A})
    assert path.read_text(encoding="utf-8") == content


def test_a_failed_replace_leaves_the_old_store_and_no_temp_file(store, monkeypatch):
    before = store.read_bytes()

    def broken(src, dst):
        raise OSError("the disk said no")

    monkeypatch.setattr(crypto, "_replace", broken)
    with pytest.raises(OSError, match="disk said no"):
        crypto.update_store(str(store), {"gamma": C})
    assert store.read_bytes() == before
    assert not list(store.parent.glob("*.tmp"))


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to replace a file a reader has open")
def test_a_reader_that_has_the_store_open_only_delays_the_replace(store):
    """The gateway opens the store on every tool call. On Windows that makes os.replace fail until it
    closes it, so a `keyring add` that lands mid-read must wait, not fail."""
    done = []
    reader = open(store, encoding="utf-8")
    try:
        writer = threading.Thread(target=lambda: done.append(crypto.update_store(str(store), {"gamma": C})))
        writer.start()
        time.sleep(0.3)
        assert writer.is_alive() and not done, "the replace is waiting on the reader"
    finally:
        reader.close()
    writer.join(15)
    assert done and _held(store) == {"alpha": A, "beta": B, "gamma": C}


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to replace a file a reader has open")
def test_a_reader_that_never_lets_go_fails_the_write_cleanly(store, monkeypatch):
    monkeypatch.setattr(crypto, "_REPLACE_TRIES", 3)
    before = store.read_bytes()
    with open(store, encoding="utf-8"):
        with pytest.raises(PermissionError):
            crypto.update_store(str(store), {"gamma": C})
    assert store.read_bytes() == before
    assert not list(store.parent.glob("*.tmp"))
    crypto.update_store(str(store), {"gamma": C})  # and the next write goes through


def test_the_writer_still_restricts_the_temp_file_and_the_store(store, monkeypatch):
    seen = []
    monkeypatch.setattr(crypto, "_restrict_file_permissions", lambda path: seen.append(os.path.basename(path)))
    crypto.update_store(str(store), {"gamma": C})
    assert seen == [".secrets.json.tmp", ".secrets.json"]


def test_migration_encrypts_a_plaintext_store_once_and_keeps_every_key(home):
    path = _ring(home) / ".secrets.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"alpha": A, "beta": B}), encoding="utf-8")
    assert crypto.migrate_to_encrypted(str(path)) is True
    assert json.loads(path.read_text(encoding="utf-8"))["v"] == 1
    assert _held(path) == {"alpha": A, "beta": B}
    assert crypto.migrate_to_encrypted(str(path)) is False


def test_migration_looks_again_once_it_holds_the_lock(home, monkeypatch):
    """Another process can finish migrating, and add a key, between migration's first look and its
    lock. It must not read the encrypted file as plaintext and encrypt that."""
    path = _ring(home) / ".secrets.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"alpha": A}), encoding="utf-8")
    real, looks = crypto.is_encrypted, []

    def stale_first_look(target):
        looks.append(target)
        if len(looks) == 1:
            path.write_text(crypto.encrypt_store({"alpha": A, "meanwhile": G}), encoding="utf-8")
            return False  # what migration saw before the other process finished
        return real(target)

    monkeypatch.setattr(crypto, "is_encrypted", stale_first_look)
    assert crypto.migrate_to_encrypted(str(path)) is False
    assert len(looks) == 2
    assert _held(path) == {"alpha": A, "meanwhile": G}


# --- two writers keep each other's keys ----------------------------------------------------------

def test_two_interleaved_writers_both_keep_their_keys(home, store, tmp_path, monkeypatch):
    """The CLI starts adding a key and has read the store. While it prepares the manifest and the
    grant, the gateway (its own import of crypto, as in a docked process) stores a key. Before S-06
    the CLI then saved its copy of the store over it, and the gateway's key was gone."""
    gateway = _load(PLUGIN / "cfkr_crypto.py", "coreforged_mcp.plugins.keyring.cfkr_crypto")
    monkeypatch.setattr(gateway, "_restrict_file_permissions", lambda path: None)
    prepare = intake._permissions_with

    def while_the_cli_prepares(perms, principal, name):
        gateway.update_store(str(store), {"gateway-key": G})
        return prepare(perms, principal, name)

    monkeypatch.setattr(intake, "_permissions_with", while_the_cli_prepares)
    assert intake.main(["add", "cli-key", "--from-file", str(_value_file(tmp_path)), "--grant", "ops"]) == 0
    assert _held(store) == {"alpha": A, "beta": B, "gateway-key": G, "cli-key": C}


def test_a_stale_whole_write_is_refused_rather_than_dropping_the_other_writers_key(home, store, tmp_path):
    gateway = _load(PLUGIN / "cfkr_crypto.py", "coreforged_mcp.plugins.keyring.cfkr_crypto")
    stale = _held(store)  # the gateway's writer reads the store
    assert intake.main(["add", "cli-key", "--from-file", str(_value_file(tmp_path)), "--grant", "ops"]) == 0
    stale["gateway-key"] = G  # then saves its copy, which has no cli-key
    with pytest.raises(gateway.StoreWriteRefused, match="cli-key"):
        gateway.write_secrets(str(store), stale)
    assert _held(store) == {"alpha": A, "beta": B, "cli-key": C}


def test_a_second_writer_waits_for_the_first_and_both_keys_land(store):
    done = []
    with crypto.store_lock(str(store)):
        second = threading.Thread(target=lambda: done.append(crypto.update_store(str(store), {"gamma": C})))
        second.start()
        second.join(0.4)
        assert second.is_alive() and not done, "the second writer waits behind the lock"
        assert _held(store) == {"alpha": A, "beta": B}
    second.join(15)
    assert not second.is_alive() and done[0]["added"] == ["gamma"]
    assert _held(store) == {"alpha": A, "beta": B, "gamma": C}


def test_a_writer_that_cannot_get_the_lock_refuses_and_writes_nothing(store, monkeypatch):
    monkeypatch.setattr(crypto, "_LOCK_WAIT", 0.3)
    before = store.read_bytes()
    started = time.monotonic()
    with crypto.store_lock(str(store)):
        with pytest.raises(crypto.StoreWriteRefused, match="another KeyRing process is writing the store"):
            crypto.update_store(str(store), {"gamma": C})
    assert time.monotonic() - started >= 0.25
    assert store.read_bytes() == before
    crypto.update_store(str(store), {"gamma": C})  # and it is free again


def test_the_lock_is_released_when_its_holder_fails(store):
    with pytest.raises(RuntimeError, match="boom"):
        with crypto.store_lock(str(store)):
            raise RuntimeError("boom")
    crypto.update_store(str(store), {"gamma": C})


def test_the_lock_is_an_empty_file_beside_the_store(store):
    lock = store.parent / ".secrets.json.lock"
    assert lock.exists() and lock.stat().st_size == 0


_WRITER = r'''
import sys
sys.path.insert(0, sys.argv[1])
import cfkr_crypto as crypto
store, who, count = sys.argv[2], sys.argv[3], int(sys.argv[4])
for i in range(count):
    crypto.update_store(store, {f"{who}-{i}": f"value-{who}-{i}"})
'''


def test_two_processes_writing_at_once_lose_no_key(home, store):
    """The gateway and the keyring CLI are separate processes. Each writes eight keys of its own, as
    fast as it can, into the one store."""
    env = child_env(home, drop=("KEYRING_SECRET_STORE",), USERNAME="")  # no icacls: fast
    procs = [subprocess.Popen([sys.executable, "-c", _WRITER, str(PLUGIN), str(store), who, "8"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for who in ("gateway", "cli")]
    for proc in procs:
        out, err = proc.communicate(timeout=180)
        assert proc.returncode == 0, err
    expected = {"alpha", "beta"} | {f"{who}-{i}" for who in ("gateway", "cli") for i in range(8)}
    held = _held(store)
    assert set(held) == expected
    assert all(held[f"{who}-{i}"] == f"value-{who}-{i}" for who in ("gateway", "cli") for i in range(8))


# --- the callers that word a store problem -------------------------------------------------------

def _bare_plugin(tmp_path, monkeypatch):
    """A layout with a store beside the code and none in the user's keyring dir yet."""
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    crypto.update_store(str(plugin_dir / ".secrets.json"), {"alpha": A, "beta": B})
    monkeypatch.setattr(intake, "_KEYRING_DIR", str(plugin_dir))
    return plugin_dir


def test_a_bare_plugin_layout_keeps_its_entries_when_the_user_copy_takes_over(home, tmp_path, monkeypatch):
    plugin_dir = _bare_plugin(tmp_path, monkeypatch)
    seed_before = (plugin_dir / ".secrets.json").read_bytes()
    assert intake.main(["add", "cli-key", "--from-file", str(_value_file(tmp_path)), "--grant", "ops"]) == 0
    assert _held(_ring(home) / ".secrets.json") == {"alpha": A, "beta": B, "cli-key": C}
    assert (plugin_dir / ".secrets.json").read_bytes() == seed_before


def test_an_unreadable_store_still_points_at_the_master_key(home, store, tmp_path, capsys):
    """The other half of the split: a store this KeyRing can't decrypt keeps its old advice."""
    _key_file().unlink()
    assert intake.main(["add", "cli-key", "--from-file", str(_value_file(tmp_path)), "--grant", "ops"]) == 1
    err = capsys.readouterr().err
    assert "could not be decrypted" in err and ".master_key" not in err and "newer KeyRing" not in err


@pytest.fixture
def imod(home, monkeypatch):
    """The gateway's identity.py with the KeyRing's crypto, loaded as the gateway would reach it."""
    dotted = _load(PLUGIN / "cfkr_crypto.py", "coreforged_mcp.plugins.keyring.cfkr_crypto")
    monkeypatch.setattr(dotted, "_restrict_file_permissions", lambda path: None)
    monkeypatch.setitem(sys.modules, "coreforged_mcp.plugins.keyring.cfkr_crypto", dotted)
    return _load(SRC / "cfmcp_identity.py", "_up265_s06_identity")


def _verify(product):
    return lambda shard: {"product": product, "email_masked": "a***@b.com", "activated_at": "t", "capabilities": []}


def test_claim_refuses_a_newer_keyrings_store_and_never_suggests_starting_fresh(imod, store, monkeypatch):
    monkeypatch.setattr(imod, "verify_shard", _verify("keyring"))
    _set_v(store, 2)
    before = store.read_bytes()
    with pytest.raises(ValueError) as raised:
        imod.claim("a" * 64)
    message = str(raised.value)
    assert "newer KeyRing" in message and "pipx upgrade coreforged-mcp" in message
    assert not any(word in message for word in ("back it up", "start fresh", "master"))
    assert store.read_bytes() == before and not os.path.exists(imod.IDENTITY_FILE)


def test_unclaim_refuses_a_newer_keyrings_store_and_says_to_update(imod, store, monkeypatch):
    monkeypatch.setattr(imod, "verify_shard", _verify("keyring"))
    imod.claim("a" * 64)
    _set_v(store, 2)
    before = store.read_bytes()
    with pytest.raises(ValueError, match="newer KeyRing"):
        imod.unclaim()
    assert store.read_bytes() == before


def test_unclaim_names_the_keys_it_removes_so_the_guard_lets_it_through(imod, store, monkeypatch):
    crypto.update_store(str(store), {"other-key": G})
    monkeypatch.setattr(imod, "verify_shard", _verify("keyring"))
    imod.claim("a" * 64)
    monkeypatch.setattr(imod, "verify_shard", _verify("digital-analytics-manager"))
    imod.claim("b" * 64)
    identity_keys = {"identity-shard-keyring", "identity-product-keyring", "identity-shard-digital-analytics-manager",
                     "identity-product-digital-analytics-manager", "identity-shard", "identity-product"}
    assert set(_held(store)) == {"alpha", "beta", "other-key"} | identity_keys

    assert imod.unclaim("keyring") is True
    assert set(_held(store)) == {"alpha", "beta", "other-key"} | (identity_keys - {
        "identity-shard-keyring", "identity-product-keyring"})
    assert imod.unclaim() is True
    assert _held(store) == {"alpha": A, "beta": B, "other-key": G}


@pytest.fixture
def consolidate(home, store, monkeypatch):
    module = _load(SRC / "cfmcp_consolidate.py", "_up265_s06_consolidate")
    monkeypatch.setattr(module, "_crypto_module", lambda: crypto)
    monkeypatch.setattr(module, "_update_notes", lambda slots: 0)
    ring = _ring(home)
    for name, value in (("KEYRING_DIR", str(ring)), ("SECRETS_PATH", str(store)),
                        ("MANIFEST_PATH", str(ring / "secret_manifest.json")),
                        ("PERMISSIONS_PATH", str(ring / "permissions.json"))):
        monkeypatch.setattr(module, name, value)
    return module


def test_consolidate_refuses_a_newer_keyrings_store_and_does_not_blame_the_master_key(consolidate, store, tmp_path, capsys):
    _set_v(store, 2)
    before = store.read_bytes()
    scan = tmp_path / "scan"
    scan.mkdir()
    (scan / "my-test-api-key.txt").write_text(C, encoding="utf-8")
    with pytest.raises(SystemExit) as exited:
        consolidate.cmd_consolidate(argparse.Namespace(dir=[str(scan)], verbose=False, dry_run=False, force=False))
    assert exited.value.code == 1, "a refusal exits non-zero, so a script can tell (bullet 3c item 7)"
    err = capsys.readouterr().err
    assert "REFUSED" in err and "newer KeyRing" in err and "pipx upgrade coreforged-mcp" in err
    assert "master_key" not in err and C not in err
    assert store.read_bytes() == before


def test_consolidate_keeps_every_key_and_adds_its_own(consolidate, store, tmp_path):
    scan = tmp_path / "scan"
    scan.mkdir()
    (scan / "my-test-api-key.txt").write_text(C, encoding="utf-8")
    consolidate.cmd_consolidate(argparse.Namespace(dir=[str(scan)], verbose=False, dry_run=False, force=False))
    assert _held(store) == {"alpha": A, "beta": B, "my-test-api-key": C}


def test_consolidate_names_only_the_keys_it_sets_so_a_key_it_never_named_is_kept(consolidate, store):
    """What it read can be stale: another writer added a key since. It used to hand the writer a copy of the whole
    store, which the writer refused as one that would drop that key. It now names only the keys it sets (bullet 3b
    item 8, judge-2 L-2), so there is no copy to go stale: the key it never named stays, with no refusal."""
    consolidate._write_encrypted_secrets(str(store), {"gamma": C})
    assert _held(store) == {"alpha": A, "beta": B, "gamma": C}


def _server(name):
    return _load(PLUGIN / "cfkr_server.py", name)


def test_the_server_refuses_a_newer_keyrings_store_with_its_own_message(home, store):
    _set_v(store, 2)
    srv = _server("_up265_s06_server_a")
    with pytest.raises(srv.StoreVersionError) as raised:
        srv._get_secret("alpha")
    message = str(raised.value)
    assert isinstance(raised.value, srv.StoreDecryptError), "every caller that refuses on one refuses on this"
    assert str(store) in message and "newer KeyRing" in message and "pipx upgrade coreforged-mcp" in message
    assert "master" not in message


def test_the_server_still_points_at_the_master_key_for_a_store_it_cannot_decrypt(home, store):
    _key_file().unlink()
    srv = _server("_up265_s06_server_b")
    with pytest.raises(srv.StoreDecryptError) as raised:
        srv._get_secret("alpha")
    assert type(raised.value) is srv.StoreDecryptError and ".master_key" not in str(raised.value)


def test_a_tool_tells_the_caller_to_update_the_gateway(home, store, monkeypatch):
    ring = _ring(home)
    (ring / "permissions.json").write_text(json.dumps({"tester": ["alpha"], "_default": []}), encoding="utf-8")
    monkeypatch.setenv("COREFORGED_CALLER", "tester")
    _set_v(store, 2)
    srv = _server("_up265_s06_server_c")
    reply = srv.keyring_authenticated_request(service="github", secret_name="alpha", method="GET", endpoint="user")
    assert reply == {"error": ("The KeyRing store was written by a newer KeyRing. Update the gateway "
                               "(pipx upgrade coreforged-mcp), then try again."), "errorCategory": "internal", "isRetryable": False}
    ledger = [json.loads(line) for line in (ring / "checkout_ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(row.get("status"), row.get("reason")) for row in ledger] == [("denied", "store_unreadable")]
    assert A not in json.dumps(reply) + json.dumps(ledger)


def test_every_other_failure_to_read_the_store_keeps_its_old_wording(home, store):
    srv = _server("_up265_s06_server_d")
    assert srv._store_unreadable(srv.StoreDecryptError("x")) == "The KeyRing store could not be read (StoreDecryptError)."
    assert srv._store_unreadable(OSError("x")) == "The KeyRing store could not be read (OSError)."


def test_no_tool_words_an_unreadable_store_on_its_own():
    """Five handlers report an unreadable store. They all go through _store_unreadable, so none of
    them can say a newer KeyRing's store is a lost key."""
    source = (PLUGIN / "cfkr_server.py").read_text(encoding="utf-8")
    assert source.count("The KeyRing store could not be read") == 1
    assert source.count("_store_unreadable(e)") == 5
