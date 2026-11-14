"""`keyring add` and `keyring oauth` refuse a caller named like any secret on the ring (1.5.4, UNBOXING-228 S-41, run 2).

Run 1 refused a caller that is the name of the secret being added. CipherWard's U2 (E-1696) found the rest of the
hole: another secret's name as the caller was granted, and the restart line named it (COREFORGED_CALLER=alpha). A
caller named like any secret on the ring, in the store or the manifest, is now refused the same way, and so is a launch
name that maps to one. `keyring oauth` runs the same check. `keyring revoke-grant` does not, so a grant a 1.5.3 ring
made to such a caller can still be taken back.

The refusal's sentences are drafts for the Magistrate's yes; these tests check what each one has to say (it names the
caller, says why that is no caller to grant to, and ends "Nothing was stored.") and not every word.

Every test runs under a scratch HOME with fabricated values. No output, error or ledger line carries one.
"""
import json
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

FAKE = "s41b-fake-value-0003"  # the value `add` is given, for a secret that is not on the ring yet
STORE = {"alpha": "s41b-fake-alpha-0001", "beta": "s41b-fake-beta-0002"}
MANIFEST = {"secrets": {"alpha": {"service": "svc-a", "description": "the first"},
                        "beta": {"service": "svc-b", "description": "the second"}}}
GRANTS = {"demiourgia": ["alpha", "beta"], "pmm": ["alpha"], "_default": []}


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


def _build(home, permissions: dict, store: dict | None = None) -> Path:
    """A ring that holds ``store`` (alpha and beta unless told otherwise), listed and granted as the constants say."""
    ring = home / ".coreforged" / "keyring"
    ring.mkdir(parents=True, exist_ok=True)
    crypto.update_store(str(ring / ".secrets.json"), STORE if store is None else store)
    (ring / "secret_manifest.json").write_text(json.dumps(MANIFEST, indent=2), encoding="utf-8")
    (ring / "permissions.json").write_text(json.dumps(permissions, indent=2), encoding="utf-8")
    return ring


def _grants(ring: Path) -> dict:
    return json.loads((ring / "permissions.json").read_text(encoding="utf-8"))


def _held(ring: Path) -> dict:
    return crypto.decrypt_store((ring / ".secrets.json").read_text(encoding="utf-8"))


def _snapshot(ring: Path) -> dict:
    """Every file under the ring, by relative name, with its bytes: what a refusal must leave exactly as it found it."""
    return {str(p.relative_to(ring)): p.read_bytes() for p in sorted(ring.rglob("*")) if p.is_file()}


def _value_file(tmp_path, text: str) -> Path:
    path = tmp_path / "incoming" / "value.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _said(capsys) -> tuple[str, str]:
    seen = capsys.readouterr()
    return seen.out, seen.err


def _add(*argv) -> int:
    return intake.main(["add", *argv])


def _refused_as_a_secrets_name(rc: int, out: str, err: str) -> None:
    assert rc == 1, "a refusal exits non-zero"
    assert "name of a secret on the KeyRing" in err, "it says why"
    assert "not a caller you can grant to" in err
    assert err.strip().endswith("Nothing was stored.")
    assert out == "" and "Restart" not in err, "no restart line names the caller"
    assert not [v for v in (FAKE, *STORE.values()) if v in out + err], "no value in anything it says"


# --- keyring add ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("caller", ["alpha", "ALPHA", "beta"], ids=["exact", "upper", "the-other-secret"])
def test_add_refuses_a_caller_named_like_another_secret_in_the_store(home, tmp_path, capsys, caller):
    ring = _build(home, GRANTS)
    before = _snapshot(ring)
    rc = _add("gamma", "--from-file", str(_value_file(tmp_path, FAKE)), "--grant", caller)
    out, err = _said(capsys)
    _refused_as_a_secrets_name(rc, out, err)
    assert f"'{caller}' is the name of a secret" in err, "it names the caller"
    assert _snapshot(ring) == before, "nothing on the ring changed, and gamma was not added"


@pytest.mark.parametrize("secrets", [
    {"alpha": {"service": "svc-a"}, "listed-only": {"service": "svc-l"}},
    [{"name": "alpha", "service": "svc-a"}, {"name": "listed-only", "service": "svc-l"}],
], ids=["manifest-map", "manifest-list"])
def test_add_refuses_a_caller_named_like_a_secret_only_the_manifest_lists(home, tmp_path, capsys, secrets):
    ring = _build(home, GRANTS, store={"alpha": STORE["alpha"]})
    (ring / "secret_manifest.json").write_text(json.dumps({"secrets": secrets}), encoding="utf-8")
    before = _snapshot(ring)
    rc = _add("gamma", "--from-file", str(_value_file(tmp_path, FAKE)), "--grant", "listed-only")
    out, err = _said(capsys)
    _refused_as_a_secrets_name(rc, out, err)
    assert "'listed-only' is the name of a secret" in err
    assert _snapshot(ring) == before


def test_add_refuses_a_launch_name_that_maps_to_the_name_of_a_secret(home, tmp_path, capsys):
    ring = _build(home, GRANTS)
    (ring / "caller_aliases.json").write_text(json.dumps({"aliases": {"demiourgia": "beta"}}), encoding="utf-8")
    before = _snapshot(ring)
    rc = _add("gamma", "--from-file", str(_value_file(tmp_path, FAKE)), "--grant", "demiourgia")
    out, err = _said(capsys)
    _refused_as_a_secrets_name(rc, out, err)
    assert "the launch name 'demiourgia' maps to 'beta', which is the name of a secret" in err
    assert _snapshot(ring) == before


def test_the_secrets_own_name_still_gets_the_sentence_he_approved_when_the_manifest_lists_it(home, tmp_path, capsys):
    ring = _build(home, GRANTS, store={"alpha": STORE["alpha"]})
    (ring / "secret_manifest.json").write_text(
        json.dumps({"secrets": {"alpha": {"service": "svc-a"}, "gamma": {"service": "svc-g"}}}), encoding="utf-8")
    before = _snapshot(ring)
    rc = _add("gamma", "--from-file", str(_value_file(tmp_path, FAKE)), "--grant", "gamma")
    out, err = _said(capsys)
    assert rc == 1 and "is the secret's own name" in err and "name of a secret on the KeyRing" not in err
    assert err.strip().endswith("Nothing was stored.") and out == ""
    assert _snapshot(ring) == before


def test_a_caller_named_like_a_secret_is_refused_before_anything_is_typed(home, capsys, monkeypatch):
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)  # a person at a terminal...
    monkeypatch.setattr(intake, "_prompt_hidden", lambda name, declared: pytest.fail("the key was asked for first"))
    ring = _build(home, GRANTS)
    before = _snapshot(ring)
    rc = _add("gamma", "--prompt", "--grant", "alpha")
    out, err = _said(capsys)
    assert rc == 1 and "name of a secret on the KeyRing" in err
    assert _snapshot(ring) == before


@pytest.mark.parametrize("caller", ["demiourgia", "alpha-seat", "seat-alpha", "alph"],
                         ids=["a-caller", "starts-with-a-name", "ends-with-a-name", "inside-a-name"])
def test_add_still_grants_a_caller_that_is_no_secrets_name(home, tmp_path, capsys, caller):
    ring = _build(home, GRANTS)
    rc = _add("gamma", "--from-file", str(_value_file(tmp_path, FAKE)), "--grant", caller)
    out, err = _said(capsys)
    assert rc == 0
    assert "gamma" in _grants(ring)[caller]
    assert _held(ring) == {**STORE, "gamma": FAKE}
    assert FAKE not in out + err, "a key that was stored is never echoed either"


# --- keyring oauth ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("caller", ["alpha", "BETA"], ids=["exact", "upper"])
def test_oauth_refuses_a_caller_named_like_a_secret_on_the_ring(home, capsys, caller):
    ring = _build(home, GRANTS)
    before = _snapshot(ring)
    rc = intake.main(["oauth", "google-ads", "--grant", caller])
    out, err = _said(capsys)
    assert rc == 1
    assert "name of a secret on the KeyRing" in err and err.strip().endswith("Nothing was stored.")
    assert "terminal" not in err, "refused for the name, not for the missing terminal"
    assert "Restart" not in out + err
    assert _snapshot(ring) == before


# --- keyring revoke-grant ----------------------------------------------------------------------------------------------

def test_a_grant_to_a_caller_named_like_another_secret_can_still_be_revoked(home, capsys):
    # What a 1.5.3 ring made: a caller named alpha, holding beta. `add` refuses it now; taking it back is not refused.
    ring = _build(home, {"alpha": ["beta"], "demiourgia": ["alpha"], "_default": []})
    assert intake.main(["revoke-grant", "beta", "--grant", "alpha"]) == 0
    assert _grants(ring) == {"demiourgia": ["alpha"], "_default": []}
    assert _held(ring) == STORE
