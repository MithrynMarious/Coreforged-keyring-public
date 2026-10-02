"""The DAM credential step ends with `cf-ga4-credentials` present (EPIC-BIAB-261 S-24, C4).

Two defects, proven fixed here:

(a) The journey's documented credential step must produce a secret named exactly
    what DAM reads (`credentials.SECRET_GA4_CREDENTIALS`). The old step told the
    buyer to drop a GCP-downloaded service-account JSON in `.secrets/` and run
    `consolidate` -- but consolidate's `_is_json_cred` rejects GCP's own download
    naming, and even a recognized SA key is consolidated under `firebase-sa-
    <project>`, never `cf-ga4-credentials`. The rewritten step
    (foundryline/output/digital-analytics/journey/02-platform.md S-08) instead
    uses the already-shipping `coreforged_mcp.plugins.keyring.intake add` command
    with the exact name. This test runs that documented command against a
    fixture SA key and proves DAM's own `credentials.check_credentials` accepts
    what it produced.

(b) consolidate's `cmd_consolidate` used to read/write SECRETS_PATH with bare
    `json.load`/`json.dump`. Harmless on a bare store; on an ENCRYPTED store
    (plugins/keyring/crypto.py's `{"__coreforged_encrypted__": ...}` envelope)
    that silently merged new secrets in as plaintext siblings of the envelope's
    `data` field -- present in the file, invisible to every real reader, since
    decrypt_store only ever looks at `data` (K-258 / consolidate.py:625,632
    pre-fix). This test seeds an encrypted scratch store, runs the fixed
    `cmd_consolidate` against it, and proves the new secret's plaintext value
    never touches disk and the store stays one coherent encrypted envelope.

Every module under test is loaded fresh from `src/` by file path, never via a
bare `import coreforged_mcp...` -- this repo's `coreforged_mcp` resolves to a
stale, materially different site-packages copy (confirmed: its consolidate.py
predates this fix entirely), the same hazard tests/dam_fixtures.py documents.
No real secrets are read: `.secrets.json`/`.secrets/` are never touched, only
fixture JSON under tmp_path, and HOME/USERPROFILE are redirected so the Fernet
master key lives in a scratch dir too.

Filename: test_dam_credpath.py (picked to avoid colliding with biab-tests'
concurrently-authored test_dam_*.py files in this same directory). Fixtures are
local to this file on purpose -- no shared conftest.py dependency.
"""
import argparse
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
KEYRING_DIR = SRC / "plugins" / "keyring"
DAM_DIR = SRC / "plugins" / "digital-analytics"

MARK = "DO-NOT-LEAK-7f3a9c2e1b"  # unique plaintext marker; must never land on disk raw


def _load(name, path):
    """Load a module fresh from an absolute file path, registered under `name`.
    Mirrors tests/dam_fixtures.py's load_module -- duplicated, not imported,
    so this file has no dependency on a concurrently-edited shared module."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def home(monkeypatch, tmp_path):
    """Scratch HOME so the Fernet master key, the store, manifest and
    permissions are all scratch copies. Matches tests/test_keyring_intake.py's
    own `home` fixture."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("KEYRING_SECRET_STORE", "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"):
        monkeypatch.delenv(var, raising=False)
    return h


@pytest.fixture
def crypto_mod():
    """The repo's real plugins/keyring/crypto.py -- never the stale site-packages copy."""
    return _load("_credpath_crypto", KEYRING_DIR / "crypto.py")


@pytest.fixture
def intake_mod():
    """plugins/keyring/intake.py, loaded the same way test_keyring_intake.py loads it
    (sys.path-insert then import, since intake.py's own `from crypto import ...` is a
    bare, non-dotted import that needs KEYRING_DIR on sys.path)."""
    if str(KEYRING_DIR) not in sys.path:
        sys.path.insert(0, str(KEYRING_DIR))
    return _load("_credpath_intake", KEYRING_DIR / "intake.py")


@pytest.fixture
def credentials_mod():
    """DAM's real credentials.py (digital-analytics has a hyphen -- not import-able
    via dotted syntax at all, so file-path loading is the only route)."""
    return _load("_credpath_dam_credentials", DAM_DIR / "credentials.py")


@pytest.fixture
def consolidate_mod(monkeypatch, crypto_mod):
    """consolidate.py, with its crypto seam pinned to the repo's real crypto_mod.

    Without this pin, consolidate.py's `_crypto_module()` would do
    `from coreforged_mcp.plugins.keyring import crypto`, which in this
    environment resolves against the stale installed package (see module
    docstring) -- not a correctness problem for the Fernet format itself, but
    it would mean this test is no longer pinned to the repo's actual code,
    which is the one thing dam_fixtures.py's loading convention exists to
    guarantee. Pinning the seam function directly is simpler and more certain
    than fighting sys.modules import-order for a three-level dotted package.
    """
    mod = _load("_credpath_consolidate", SRC / "consolidate.py")
    monkeypatch.setattr(mod, "_crypto_module", lambda: crypto_mod)
    monkeypatch.setattr(mod, "_update_notes", lambda slots: 0)  # unrelated feature; avoid side effects
    return mod


@pytest.fixture
def ga4_sa_keyfile(tmp_path):
    """A fixture JSON shaped like a real GCP service-account key download --
    not a real secret, no network, no .secrets/ involvement."""
    sa_key = {
        "type": "service_account",
        "project_id": "test-project-123",
        "private_key_id": "abc123",
        "private_key": f"-----BEGIN PRIVATE KEY-----\n{MARK}\n-----END PRIVATE KEY-----\n",
        "client_email": "dam-test@test-project-123.iam.gserviceaccount.com",
        "client_id": "111111111111111111",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    # GCP's own download naming (project-hash.json) -- the exact shape consolidate's
    # _is_json_cred was found to reject. The rewritten doc step never routes this
    # through consolidate at all, so that recognition gap is moot for part (a).
    p = tmp_path / "incoming" / "test-project-123-a1b2c3d4e5f6.json"
    p.parent.mkdir()
    p.write_text(json.dumps(sa_key, separators=(",", ":")), encoding="utf-8")
    return p


def _ring_files_text(home: Path) -> str:
    ring = home / ".coreforged" / "keyring"
    if not ring.exists():
        return ""
    return "".join(f.read_text(encoding="utf-8", errors="replace") for f in ring.rglob("*") if f.is_file())


# ── (a) the documented step produces the exact name DAM reads ──

def test_documented_intake_step_produces_the_name_dam_reads(
    home, ga4_sa_keyfile, intake_mod, credentials_mod, capsys
):
    """Runs the journey's new S-08 step verbatim: `intake add cf-ga4-credentials
    --from-file <sa-key.json> --grant dam`. Then proves, using DAM's own real
    credentials.py (not a re-implementation), that the secret is readable and
    passes DAM's service-account validation."""
    secret_name = credentials_mod.SECRET_GA4_CREDENTIALS
    assert secret_name == "cf-ga4-credentials"  # pins the name the docs must use

    rc = intake_mod.main([
        "add", secret_name, "--from-file", str(ga4_sa_keyfile), "--grant", "dam",
    ])
    out = capsys.readouterr()
    assert rc == 0, out.err
    assert MARK not in out.out + out.err, "intake must never echo the credential value"
    assert MARK not in _ring_files_text(home), "intake must never write the value in plaintext"

    store_path = home / ".coreforged" / "keyring" / ".secrets.json"
    assert store_path.exists()

    def _dam_style_get_secret(name: str):
        """Replicates plugins/digital-analytics/server.py's _keyring_get_secret:
        a direct file read + decrypt_store + dict .get(), no permission check."""
        crypto = sys.modules["_credpath_crypto"] if "_credpath_crypto" in sys.modules else None
        if crypto is None:
            crypto = _load("_credpath_crypto", KEYRING_DIR / "crypto.py")
        raw = store_path.read_text(encoding="utf-8")
        return crypto.decrypt_store(raw).get(name)

    value = _dam_style_get_secret(secret_name)
    assert value is not None, "DAM's own read path must find the secret by its exact name"
    assert json.loads(value)["client_email"].startswith("dam-test@")

    results = credentials_mod.check_credentials(_dam_style_get_secret)
    assert results["ga4"]["status"] == "ok", results["ga4"]
    assert results["ga4"]["type"] == "service_account"
    # GSC falls back to the GA4 credential when no dedicated GSC secret exists.
    assert results["gsc"]["status"] == "ok", results["gsc"]


@pytest.mark.parametrize("bad_caller", ["default", "_default", "admin"])
def test_the_doc_must_not_tell_buyers_to_grant_a_blocked_caller(home, ga4_sa_keyfile, intake_mod, bad_caller):
    """Guards the doc's own example: intake refuses these caller names outright,
    so the rewritten journey step must not suggest one of them."""
    rc = intake_mod.main([
        "add", "cf-ga4-credentials", "--from-file", str(ga4_sa_keyfile), "--grant", bad_caller,
    ])
    assert rc == 1


# ── (b) an encrypted scratch store never gains plaintext keys ──

def test_consolidate_never_writes_plaintext_beside_an_encrypted_store(
    home, tmp_path, consolidate_mod, crypto_mod, monkeypatch
):
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True)
    store_path = ring / ".secrets.json"
    manifest_path = ring / "secret_manifest.json"
    perms_path = ring / "permissions.json"

    # Seed an ALREADY-ENCRYPTED store, exactly the pre-condition the bug report
    # names: "on an already-encrypted store, consolidate writes new keys in
    # PLAINTEXT beside the encrypted envelope."
    pre_existing = {"existing-service-secret": f"EXISTING-{MARK}-VALUE"}
    store_path.write_text(crypto_mod.encrypt_store(pre_existing), encoding="utf-8")
    assert crypto_mod.is_encrypted(str(store_path))
    before_raw = store_path.read_text(encoding="utf-8")

    monkeypatch.setattr(consolidate_mod, "KEYRING_DIR", str(ring))
    monkeypatch.setattr(consolidate_mod, "SECRETS_PATH", str(store_path))
    monkeypatch.setattr(consolidate_mod, "MANIFEST_PATH", str(manifest_path))
    monkeypatch.setattr(consolidate_mod, "PERMISSIONS_PATH", str(perms_path))

    scan_dir = tmp_path / "scan"
    scan_dir.mkdir()
    (scan_dir / "my-test-api-key.txt").write_text(f"NEW-{MARK}-VALUE", encoding="utf-8")

    args = argparse.Namespace(dir=[str(scan_dir)], verbose=False, dry_run=False, force=False)
    consolidate_mod.cmd_consolidate(args)

    after_raw = store_path.read_text(encoding="utf-8")
    assert f"EXISTING-{MARK}-VALUE" not in before_raw, "sanity: the seed store really is opaque ciphertext"
    assert f"NEW-{MARK}-VALUE" not in after_raw, (
        "the new secret's value must never appear in plaintext in the store file"
    )
    assert crypto_mod.is_encrypted(str(store_path)), "the store must still be one coherent encrypted envelope"

    envelope = json.loads(after_raw)
    assert set(envelope.keys()) == {"__coreforged_encrypted__", "v", "data"}, (
        "no plaintext secret may sit as a sibling field next to the envelope -- "
        "that sibling-field shape is exactly the pre-fix defect"
    )

    decrypted = crypto_mod.decrypt_store(after_raw)
    assert decrypted["existing-service-secret"] == f"EXISTING-{MARK}-VALUE", "pre-existing secret must survive"
    assert decrypted["my-test-api-key"] == f"NEW-{MARK}-VALUE", "new secret must be present, readable, correct"


def test_consolidate_refuses_rather_than_overwrite_an_undecryptable_store(
    home, tmp_path, consolidate_mod, monkeypatch
):
    """Mirrors test_keyring_intake.py's test_an_unreadable_store_is_refused_not_replaced:
    a store this run cannot decrypt (wrong/missing master key, corrupt envelope) must be
    left untouched, never silently treated as empty and clobbered."""
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True)
    store_path = ring / ".secrets.json"
    store_path.write_text(
        json.dumps({"__coreforged_encrypted__": True, "v": 1, "data": "not-a-fernet-token"}),
        encoding="utf-8",
    )
    before = store_path.read_bytes()

    monkeypatch.setattr(consolidate_mod, "KEYRING_DIR", str(ring))
    monkeypatch.setattr(consolidate_mod, "SECRETS_PATH", str(store_path))
    monkeypatch.setattr(consolidate_mod, "MANIFEST_PATH", str(ring / "secret_manifest.json"))
    monkeypatch.setattr(consolidate_mod, "PERMISSIONS_PATH", str(ring / "permissions.json"))

    scan_dir = tmp_path / "scan"
    scan_dir.mkdir()
    (scan_dir / "my-test-api-key.txt").write_text(f"NEW-{MARK}-VALUE", encoding="utf-8")

    args = argparse.Namespace(dir=[str(scan_dir)], verbose=False, dry_run=False, force=False)
    consolidate_mod.cmd_consolidate(args)

    assert store_path.read_bytes() == before, "an undecryptable store must be left byte-for-byte untouched"
