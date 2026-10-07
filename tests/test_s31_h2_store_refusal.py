"""EPIC-BIAB-261 S-31 H2 -- an unparseable KeyRing store is refused everywhere.

Two defects, proven fixed here:

(a) plugins/keyring/crypto.py's decrypt_store() returned {} on a JSON parse
    error (e.g. a hand-edited trailing comma) instead of raising. A caller
    that treats {} as "the store is empty" merges its own keys into that and
    writes it back, silently discarding every secret the store actually held.
    Repro'd before the fix: decrypt_store() on a trailing-comma store returned
    {}, and identity.claim() then overwrote the store with an envelope holding
    ONLY the two identity-* keys -- the original ciphertext was gone.

(b) An encrypted store with a missing master key made claim() throw a raw
    cryptography.fernet.InvalidToken AFTER identity.json had already been
    written, and crypto._load_master_key() minted a brand-new master key file
    in the process (masking that the real key was lost). Repro'd before the
    fix: claim() raised InvalidToken, identity.json existed afterward, and a
    new .master_key file had been created where none should be without an
    explicit, informed re-key.

Both are run end-to-end through the REAL identity.py and the REAL crypto.py
(not dam_fixtures' fake crypto stand-in, which exists for unrelated
identity.py tests and doesn't model StoreDecryptError) -- this file installs
the real crypto.py module from src/ into sys.modules under its dotted name so
identity.py's lazy `from coreforged_mcp.plugins.keyring.cfkr_crypto import ...`
resolves to it instead of the stale pip-installed copy (see
tests/dam_fixtures.py's module docstring for that hazard).

Lane-extension crumb: plugins/keyring/server.py's _load_secrets() is the data
layer every keyring_* tool reads secrets through. Before this crumb, a corrupt
store surfaced as a raw json.JSONDecodeError straight out of _load_secrets()
(it calls migrate_to_encrypted() before decrypt_store(), and that helper has
its own unguarded json.loads()) -- a buyer's MCP session would have seen an
unwrapped Python exception instead of a clean, actionable message. See
TestServerToolLevelRefusal below.
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
KEYRING_DIR = SRC / "plugins" / "keyring"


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
    return h


@pytest.fixture
def real_crypto(monkeypatch, home):
    """Load the REAL crypto.py and make it the module identity.py's lazy
    import resolves to, for the duration of one test."""
    mod = _load("coreforged_mcp.plugins.keyring.cfkr_crypto", KEYRING_DIR / "cfkr_crypto.py")
    monkeypatch.setitem(sys.modules, "coreforged_mcp.plugins.keyring.cfkr_crypto", mod)
    return mod


@pytest.fixture
def imod(home, real_crypto):
    """identity.py computes COREFORGED_DIR/IDENTITY_FILE/KEYRING_SECRETS_PATH
    from os.path.expanduser("~") at import time -- load it AFTER HOME points
    at the scratch dir so those constants land under it."""
    return _load("_s31_h2_identity", SRC / "cfmcp_identity.py")


def _ok_verify_shard(product="digital-analytics-manager"):
    return lambda shard: {
        "product": product, "email_masked": "a***@b.com",
        "activated_at": "2026-01-01T00:00:00Z", "capabilities": [],
    }


# ── crypto.py unit level ──

class TestDecryptStoreUnit:
    def test_bad_json_raises_typed_error_not_empty_dict(self, real_crypto):
        with pytest.raises(real_crypto.StoreDecryptError):
            real_crypto.decrypt_store('{"a": 1,}')  # trailing comma

    def test_missing_master_key_raises_without_minting_one(self, real_crypto, home):
        encrypted = real_crypto.encrypt_store({"k": "v"})
        key_path = Path(real_crypto._master_key_path())
        assert key_path.exists()
        key_path.unlink()

        with pytest.raises(real_crypto.StoreDecryptError):
            real_crypto.decrypt_store(encrypted)

        assert not key_path.exists(), "must never mint a replacement key as a side effect of a failed read"

    def test_normal_round_trip_still_works(self, real_crypto):
        blob = real_crypto.encrypt_store({"hello": "world"})
        assert real_crypto.decrypt_store(blob) == {"hello": "world"}

    def test_plaintext_migration_path_still_works(self, real_crypto):
        assert real_crypto.decrypt_store('{"a": "b"}') == {"a": "b"}


# ── identity.claim() end-to-end ──

class TestClaimRefusesOnBadStore:
    def test_trailing_comma_store_is_untouched_and_nothing_written(self, imod, home, monkeypatch):
        monkeypatch.setattr(imod, "verify_shard", _ok_verify_shard())
        ring = Path(imod.KEYRING_SECRETS_PATH).parent
        ring.mkdir(parents=True, exist_ok=True)
        store = Path(imod.KEYRING_SECRETS_PATH)
        store.write_text('{"__coreforged_encrypted__": true, "v": 1, "data": "x",}', encoding="utf-8")
        before = store.read_bytes()

        with pytest.raises(ValueError):
            imod.claim("a" * 64)

        assert store.read_bytes() == before, "a corrupt store must be left byte-for-byte untouched"
        assert not os.path.exists(imod.IDENTITY_FILE), (
            "identity.json must not be written when the keyring store refuses -- "
            "claim must not report partial success"
        )

    def test_missing_master_key_over_existing_store_refuses_cleanly(self, imod, home, real_crypto, monkeypatch):
        monkeypatch.setattr(imod, "verify_shard", _ok_verify_shard())
        ring = Path(imod.KEYRING_SECRETS_PATH).parent
        ring.mkdir(parents=True, exist_ok=True)
        store = Path(imod.KEYRING_SECRETS_PATH)
        store.write_text(real_crypto.encrypt_store({"some-secret": "VALUE"}), encoding="utf-8")
        master_key_path = Path(real_crypto._master_key_path())
        assert master_key_path.exists()
        master_key_path.unlink()
        before = store.read_bytes()

        with pytest.raises(ValueError):
            imod.claim("b" * 64)

        assert store.read_bytes() == before, "store must be untouched"
        assert not master_key_path.exists(), "must NOT mint a replacement master key"
        assert not os.path.exists(imod.IDENTITY_FILE), "nothing written when the keyring step refuses"

    def test_healthy_store_claim_still_succeeds(self, imod, home, monkeypatch):
        """Positive control: the refusal path must not break the normal case."""
        monkeypatch.setattr(imod, "verify_shard", _ok_verify_shard())

        result = imod.claim("c" * 64)

        assert result["product"] == "digital-analytics-manager"
        with open(imod.IDENTITY_FILE, encoding="utf-8") as f:
            on_disk = json.load(f)
        assert "digital-analytics-manager" in on_disk["products"]
        with open(imod.KEYRING_SECRETS_PATH, encoding="utf-8") as f:
            store_raw = f.read()
        assert json.loads(store_raw).get("__coreforged_encrypted__") is True


# ── plugins/keyring/server.py's _load_secrets() -- the tool-level data layer ──

def _load_server(name):
    """server.py does `import crypto` as a bare name, resolved against its own
    directory inserted at sys.path[0] -- this makes that resolve to the REAL
    src/ crypto.py (same technique as tests/test_keyring_guards.py's _load())."""
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    spec = importlib.util.spec_from_file_location(name, KEYRING_DIR / "cfkr_server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestServerToolLevelRefusal:
    """_get_secret()/_load_secrets() is what every keyring_* tool call reads a
    secret through (keyring_authenticated_request, keyring_run_cli, caller
    identity resolution). Proving THIS boundary is clean covers all of them at
    the source, without standing up each tool's own precondition chain
    (adapter registry, permissions.json, ledger path, ...) -- out of scope for
    this crumb (server-side tool files are the parity builder's territory;
    this crumb is _load_secrets() only, per the Magistrate's lane grant)."""

    def test_trailing_comma_store_raises_clean_error_untouched(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        srv = _load_server("_s31_h2_srv_a")
        store = tmp_path / "ring_store.json"
        store.write_text('{"__coreforged_encrypted__": true, "v": 1, "data": "x",}', encoding="utf-8")
        monkeypatch.setattr(srv, "SECRETS_PATH", str(store))
        before = store.read_bytes()

        with pytest.raises(srv.StoreDecryptError) as exc_info:
            srv._get_secret("anything")

        message = str(exc_info.value)
        assert store.read_bytes() == before, "a corrupt store must never be rewritten by a read"
        assert "Traceback" not in message
        assert str(store) in message, "the error should name the store so a buyer knows what to check"

    def test_missing_master_key_over_existing_store_raises_clean_error(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        srv = _load_server("_s31_h2_srv_b")
        import cfkr_crypto as real_crypto  # the same module srv's bare `import cfkr_crypto` resolved to

        store = tmp_path / "ring_store.json"
        store.write_text(real_crypto.encrypt_store({"some-secret": "VALUE"}), encoding="utf-8")
        monkeypatch.setattr(srv, "SECRETS_PATH", str(store))
        key_path = Path(real_crypto._master_key_path())
        assert key_path.exists()
        key_path.unlink()
        before = store.read_bytes()

        with pytest.raises(srv.StoreDecryptError):
            srv._get_secret("some-secret")

        assert store.read_bytes() == before
        assert not key_path.exists(), "must not mint a replacement master key on a failed read"

    def test_healthy_store_positive_control(self, tmp_path, monkeypatch):
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        srv = _load_server("_s31_h2_srv_c")
        import cfkr_crypto as real_crypto

        store = tmp_path / "ring_store.json"
        store.write_text(real_crypto.encrypt_store({"my-secret": "VALUE123"}), encoding="utf-8")
        monkeypatch.setattr(srv, "SECRETS_PATH", str(store))

        assert srv._get_secret("my-secret") == "VALUE123"
        assert srv._get_secret("nonexistent") is None
