"""BIAB-261 S-31 H2, second pass: no writer replaces a store it can't read, and a write
that fails leaves the old file whole.

test_s31_h2_store_refusal.py pins the first pass (decrypt_store raises, claim refuses on a
bad KeyRing store, the server refuses cleanly). Probing the 1.2.0 tree afterwards found
the same class of failure in the places that pass touched less:

  * crypto.write_secrets() minted a fresh master key and replaced an ENCRYPTED store whose
    key had gone missing, when called without a decrypt first (every caller decrypted
    first, by habit, not by rule);
  * crypto.write_secrets() and migrate_to_encrypted() wrote the store in place, so a full
    disk or a killed process left it truncated (186 bytes became 70 in the probe);
  * decrypt_store() handed back a list from an envelope that held one;
  * identity.claim() treated an unparseable identity.json as empty and wrote it back with
    only the new product in it, dropping every other product's entry; and it wrote the
    KeyRing store before it looked at identity.json;
  * reading a legacy identity.json that has a shard and no product replaced the file with
    {"products": {}};
  * a consolidate refusal exited 0, so a script couldn't tell nothing had been written.

Everything is fabricated and runs under a scratch HOME. crypto.py, identity.py, cli.py and
consolidate.py load from src/ by path, never through the stale installed package.
"""
import builtins
import contextlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from checkout_fixtures import child_env

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
KEYRING_DIR = SRC / "plugins" / "keyring"
TRAILING_COMMA = '{"__coreforged_encrypted__": true, "v": 1, "data": "x",}'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("KEYRING_SECRET_STORE", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"):
        monkeypatch.delenv(var, raising=False)
    return h


@pytest.fixture
def crypto(monkeypatch, home):
    mod = _load("coreforged_mcp.plugins.keyring.cfkr_crypto", KEYRING_DIR / "cfkr_crypto.py")
    monkeypatch.setitem(sys.modules, "coreforged_mcp.plugins.keyring.cfkr_crypto", mod)
    return mod


@pytest.fixture
def imod(home, crypto, monkeypatch):
    """identity.py computes its paths at import: load it after HOME points at the scratch dir."""
    mod = _load("_s31_h2b_identity", SRC / "cfmcp_identity.py")
    monkeypatch.setattr(mod, "verify_shard", lambda shard: {
        "product": "prod-b", "email_masked": "a***@b.com", "activated_at": "t", "capabilities": []})
    return mod


def _store_path_in(home: Path) -> Path:
    p = home / ".coreforged" / "keyring" / ".secrets.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _store_path(crypto):
    return _store_path_in(Path(crypto._master_key_path()).parent.parent.parent)


@contextlib.contextmanager
def _writes_fail_under(monkeypatch, directory: Path):
    """Inside the block, any file opened for writing under `directory` fails partway through
    its first write (a full disk, a killed process), after part of the data has reached it.
    Scoped: it undoes only its own patch, never the scratch-HOME environment."""
    real_open = builtins.open

    class Flaky:
        def __init__(self, f):
            self._f = f

        def write(self, data):
            self._f.write(data[: max(1, len(data) // 3)])
            self._f.flush()
            raise OSError("disk full (simulated)")

        def __getattr__(self, name):
            return getattr(self._f, name)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return self._f.__exit__(*exc)

    def flaky_open(file, mode="r", *a, **k):
        f = real_open(file, mode, *a, **k)
        try:
            under = os.fspath(file).startswith(str(directory))
        except TypeError:
            under = False
        return Flaky(f) if ("w" in mode and under) else f

    with monkeypatch.context() as m:
        m.setattr(builtins, "open", flaky_open)
        yield


# ── crypto.py: the writer itself ──

class TestWriteSecretsRefusesAnUnreadableStore:
    def test_an_unparseable_store_is_not_replaced(self, crypto):
        store = _store_path(crypto)
        store.write_text(TRAILING_COMMA, encoding="utf-8")
        before = store.read_bytes()

        with pytest.raises(crypto.StoreDecryptError):
            crypto.write_secrets(str(store), {"new": "v"})

        assert store.read_bytes() == before

    def test_an_encrypted_store_whose_master_key_is_gone_is_not_replaced_and_no_key_is_minted(self, crypto):
        store = _store_path(crypto)
        crypto.write_secrets(str(store), {"precious": "value"})
        before = store.read_bytes()
        key = Path(crypto._master_key_path())
        key.unlink()

        with pytest.raises(crypto.StoreDecryptError):
            crypto.write_secrets(str(store), {"only": "new"})

        assert store.read_bytes() == before, "the store is the only copy of what the lost key protected"
        assert not key.exists(), "a replacement key would let the next write bury the old store for good"

    def test_an_empty_store_file_is_not_replaced(self, crypto):
        store = _store_path(crypto)
        store.write_bytes(b"")

        with pytest.raises(crypto.StoreDecryptError):
            crypto.write_secrets(str(store), {"new": "v"})

        assert store.read_bytes() == b""

    def test_a_readable_store_is_still_updated_and_a_new_path_is_still_created(self, crypto):
        """Positive controls: the guard must not stand in the way of ordinary writes."""
        store = _store_path(crypto)
        crypto.write_secrets(str(store), {"k1": "v1"})
        crypto.write_secrets(str(store), {"k1": "v1", "k2": "v2"})
        assert crypto.decrypt_store(store.read_text(encoding="utf-8")) == {"k1": "v1", "k2": "v2"}

        plaintext = store.parent / "plain.json"
        plaintext.write_text('{"a": "b"}', encoding="utf-8")
        crypto.write_secrets(str(plaintext), {"a": "c"})
        assert crypto.decrypt_store(plaintext.read_text(encoding="utf-8")) == {"a": "c"}, (
            "a plaintext store is the migration path and stays writable")


class TestStoreWritesAreOneSwap:
    def test_a_write_that_fails_midway_leaves_the_old_store_whole(self, crypto, monkeypatch):
        store = _store_path(crypto)
        crypto.write_secrets(str(store), {"k1": "v1", "k2": "v2"})
        before = store.read_bytes()

        with _writes_fail_under(monkeypatch, store.parent):
            with pytest.raises(OSError):
                crypto.write_secrets(str(store), {"k1": "v1", "k2": "v2", "k3": "v3"})

        assert store.read_bytes() == before, "a failed write must not truncate the store"
        assert crypto.decrypt_store(store.read_text(encoding="utf-8")) == {"k1": "v1", "k2": "v2"}
        assert [f.name for f in store.parent.iterdir() if f.name.endswith(".tmp")] == []

    def test_migration_of_a_plaintext_store_is_one_swap_too(self, crypto, monkeypatch):
        store = _store_path(crypto)
        store.write_text('{"a": "b"}', encoding="utf-8")
        before = store.read_bytes()
        crypto._load_master_key()  # so the write that fails is the store's, not the key's

        with _writes_fail_under(monkeypatch, store.parent):
            with pytest.raises(OSError):
                crypto.migrate_to_encrypted(str(store))

        assert store.read_bytes() == before

    def test_migration_still_encrypts_a_plaintext_store(self, crypto):
        store = _store_path(crypto)
        store.write_text('{"a": "b"}', encoding="utf-8")
        assert crypto.migrate_to_encrypted(str(store)) is True
        assert crypto.is_encrypted(str(store))
        assert crypto.decrypt_store(store.read_text(encoding="utf-8")) == {"a": "b"}


class TestShapeIsChecked:
    def test_an_envelope_holding_a_list_is_refused(self, crypto):
        blob = crypto.encrypt_store(["not", "a", "store"])
        with pytest.raises(crypto.StoreDecryptError):
            crypto.decrypt_store(blob)

    def test_a_plaintext_store_that_is_a_list_is_not_migrated(self, crypto):
        store = _store_path(crypto)
        store.write_text('["not", "a", "store"]', encoding="utf-8")
        before = store.read_bytes()

        with pytest.raises(crypto.StoreDecryptError):
            crypto.migrate_to_encrypted(str(store))

        assert store.read_bytes() == before


# ── identity.py: claim looks at everything before it writes anything ──

PRODUCT_A_FILE = {"products": {"prod-a": {"shard": "b" * 64, "email_masked": "x", "capabilities": []}}}


def _write_identity(imod, text: str) -> Path:
    p = Path(imod.IDENTITY_FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8"))
    return p


class TestClaimRefusesAnUnreadableIdentityFile:
    def test_an_unparseable_identity_json_is_not_replaced_and_the_other_product_survives(self, imod):
        broken = json.dumps(PRODUCT_A_FILE)[:-1] + ",}"
        p = _write_identity(imod, broken)
        before = p.read_bytes()

        with pytest.raises(ValueError) as refused:
            imod.claim("c" * 64)

        assert p.read_bytes() == before, "prod-a's entry must not be dropped by a claim for prod-b"
        message = str(refused.value)
        assert str(p) in message and "Nothing was changed" in message

    def test_the_keyring_store_is_not_touched_when_identity_json_refuses(self, imod, crypto):
        """The refusal comes before the first write, so there is no half-claimed state."""
        _write_identity(imod, json.dumps(PRODUCT_A_FILE)[:-1] + ",}")
        store = _store_path(crypto)
        crypto.write_secrets(str(store), {"some-secret": "VALUE"})
        before = store.read_bytes()

        with pytest.raises(ValueError):
            imod.claim("c" * 64)

        assert store.read_bytes() == before, "the keyring got the shard while identity.json refused"

    @pytest.mark.parametrize("content", [
        json.dumps({"shard": "d" * 64}),            # a shard and no product: can't be placed
        json.dumps(["not", "an", "identity"]),
        json.dumps({"products": ["a"]}),
        json.dumps({"products": {"prod-a": "not-an-object"}}),
    ])
    def test_content_it_cannot_place_is_refused_not_overwritten(self, imod, content):
        p = _write_identity(imod, content)
        before = p.read_bytes()

        with pytest.raises(ValueError):
            imod.claim("c" * 64)

        assert p.read_bytes() == before

    def test_claim_still_adds_to_a_healthy_file_and_keeps_the_other_product(self, imod):
        _write_identity(imod, json.dumps(PRODUCT_A_FILE))

        imod.claim("c" * 64)

        on_disk = json.loads(Path(imod.IDENTITY_FILE).read_text(encoding="utf-8"))
        assert set(on_disk["products"]) == {"prod-a", "prod-b"}

    def test_a_legacy_flat_file_that_names_its_product_migrates_and_keeps_it(self, imod):
        _write_identity(imod, json.dumps({"shard": "e" * 64, "product": "prod-old", "email_masked": "o"}))

        imod.claim("c" * 64)

        on_disk = json.loads(Path(imod.IDENTITY_FILE).read_text(encoding="utf-8"))
        assert set(on_disk["products"]) == {"prod-old", "prod-b"}

    def test_a_fresh_machine_still_claims(self, imod):
        imod.claim("c" * 64)
        assert "prod-b" in json.loads(Path(imod.IDENTITY_FILE).read_text(encoding="utf-8"))["products"]


class TestAStoreTheSystemWillNotReplaceIsARefusalNotATraceback:
    """On Windows a program holding the store open makes the swap raise PermissionError."""

    def _store_is_locked(self, monkeypatch):
        import contextlib
        real_replace = os.replace

        def replace(src, dst):
            if Path(dst).name == ".secrets.json":
                raise PermissionError("another program has the store open (simulated)")
            return real_replace(src, dst)

        @contextlib.contextmanager
        def locked():
            with monkeypatch.context() as m:
                m.setattr(os, "replace", replace)
                yield
        return locked()

    def test_claim_says_so_and_changes_nothing(self, imod, crypto, monkeypatch):
        store = _store_path(crypto)
        crypto.write_secrets(str(store), {"some-secret": "VALUE"})
        before = store.read_bytes()

        with self._store_is_locked(monkeypatch):
            with pytest.raises(ValueError) as refused:
                imod.claim("c" * 64)

        message = str(refused.value)
        assert "could not be written" in message and "Nothing was changed" in message
        assert "PermissionError" in message
        assert store.read_bytes() == before
        assert not Path(imod.IDENTITY_FILE).exists(), "identity.json must not say 'claimed' when the ring didn't take it"
        assert [f.name for f in store.parent.iterdir() if f.name.endswith(".tmp")] == []

    def test_unclaim_says_so_too(self, imod, crypto, monkeypatch):
        imod.claim("c" * 64)
        store = _store_path(crypto)
        before = store.read_bytes()

        with self._store_is_locked(monkeypatch):
            with pytest.raises(ValueError) as refused:
                imod.unclaim("prod-b")

        assert "could not be written" in str(refused.value)
        assert store.read_bytes() == before


class TestReadingNeverWipesAnIdentityFile:
    def test_a_legacy_file_with_a_shard_and_no_product_survives_a_read(self, imod):
        p = _write_identity(imod, json.dumps({"shard": "d" * 64}))
        before = p.read_bytes()

        imod.load_all_identities()
        imod.load_identity()

        assert p.read_bytes() == before, "reading must not replace content it could not place"

    def test_a_legacy_file_that_does_migrate_is_still_written_back_on_read(self, imod):
        p = _write_identity(imod, json.dumps({"shard": "f" * 64, "product": "prod-old"}))

        imod.load_all_identities()

        assert "products" in json.loads(p.read_text(encoding="utf-8")), "the migration itself still happens"

    def test_an_unparseable_file_reads_as_empty_for_display_and_is_left_alone(self, imod):
        p = _write_identity(imod, "{not json")
        before = p.read_bytes()

        assert imod.load_all_identities() == {}

        assert p.read_bytes() == before


class TestIdentityWriteIsOneSwap:
    def test_a_swap_that_fails_leaves_identity_json_whole_and_no_temp_file(self, imod, monkeypatch):
        p = _write_identity(imod, json.dumps(PRODUCT_A_FILE))
        before = p.read_bytes()

        def refuse(src, dst):
            raise OSError("the swap failed (simulated)")

        with monkeypatch.context() as m:
            m.setattr(imod.os, "replace", refuse)
            with pytest.raises(OSError):
                imod._write_identity_file({"products": {"prod-b": {"shard": "c" * 64}}})

        assert p.read_bytes() == before
        assert [f.name for f in p.parent.iterdir() if f.name.endswith(".tmp")] == []


# ── a refusal says so in the exit status ──

def _run_cli(home: Path, cwd: Path, *args):
    """The real command in a child process: this tree's src on PYTHONPATH, a scratch HOME,
    and nothing else from the caller's environment that could point at a real store."""
    env = child_env()
    env.update({
        "HOME": str(home), "USERPROFILE": str(home),
        "HOMEDRIVE": home.drive, "HOMEPATH": str(home)[len(home.drive):],
        "PYTHONPATH": str(SRC.parent), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
    })
    for var in ("KEYRING_SECRET_STORE", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "COREFORGED_LOADOUT"):
        env.pop(var, None)
    return subprocess.run(
        [sys.executable, "-m", "coreforged_mcp.cfmcp_cli", "--quiet", *args],
        cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )


class TestConsolidateRefusalExitsNonZero:
    def _scan_dir(self, tmp_path):
        d = tmp_path / "scan"
        d.mkdir()
        (d / "my-test-api-key.txt").write_text("NEW-VALUE-not-a-real-secret", encoding="utf-8")
        return d

    def test_an_unparseable_store_stops_consolidate_with_exit_1_and_nothing_written(self, home, tmp_path):
        store = _store_path_in(home)
        store.write_text(TRAILING_COMMA, encoding="utf-8")
        before = store.read_bytes()

        run = _run_cli(home, tmp_path, "consolidate", "--dir", str(self._scan_dir(tmp_path)))

        assert run.returncode == 1, run.stdout + run.stderr
        assert "REFUSED" in run.stderr
        assert store.read_bytes() == before
        assert not (store.parent / ".master_key").exists(), "no master key may be minted over a store it refused"
        assert not (store.parent / "secret_manifest.json").exists(), "a refusal writes nothing at all"

    def test_a_consolidate_that_works_still_exits_zero(self, home, crypto, tmp_path):
        run = _run_cli(home, tmp_path, "consolidate", "--dir", str(self._scan_dir(tmp_path)))

        assert run.returncode == 0, run.stdout + run.stderr
        store = home / ".coreforged" / "keyring" / (".secrets" + ".json")
        assert "my-test-api-key" in crypto.decrypt_store(store.read_text(encoding="utf-8"))


class TestRotateTellsAnUnreadableStoreFromAPlaintextOne:
    def test_an_unparseable_store_is_reported_as_unreadable_not_plaintext(self, monkeypatch, home, crypto):
        rot = _load("_s31_h2b_rotate", SRC / "cfmcp_rotate.py")
        store = _store_path(crypto)
        store.write_text(TRAILING_COMMA, encoding="utf-8")
        Path(rot.MASTER_KEY_PATH).write_text("placeholder-key", encoding="utf-8")
        before = store.read_bytes()

        result = rot.rotate_master_key()

        assert result["status"] == "error"
        assert "could not be read" in result["message"] and "nothing was changed" in result["message"]
        assert "plaintext" not in result["message"]
        assert store.read_bytes() == before
