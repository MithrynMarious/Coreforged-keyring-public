"""S-14j: the pass-through writer never makes the KeyRing's signing key and refuses a key with no signatures, and
sign-control keeps the gateway's own signed records while their bytes still verify, never signing them as they stand.

Safety: HOME, USERPROFILE, APPDATA and LOCALAPPDATA point at tmp_path, and COREFORGED_MASTER_KEY_BACKEND is "file", so
the signing key is the KeyRing's own file fallback inside that home: no OS keystore is read or written. The key and the
signatures' paths are checked to be in tmp_path, and the key is never shown. Every value is a stand-in.
"""
import argparse
import builtins
import json
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_passthrough as pt
from coreforged_mcp import cfmcp_terminal as terminal
from coreforged_mcp.cfmcp_product_install import _PRODUCTS

PLUGIN = "s14j-proxy"
NAMED, ADDED = "S14J_TOOL_SETTING", "S14J_TOOL_REGION"
PRODUCT, OTHER = sorted({product.plugin for product in _PRODUCTS.values() if not product.bundled})[:2]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home the KeyRing never ran in, with its real signing: the key is the file fallback, made only on a first run."""
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    monkeypatch.setenv(NAMED, "s14j-stand-in-value")
    signing = docked._signing()
    for path in (signing._registry_path(), signing._sign_key_file(), pt.record_path()):
        assert Path(path).resolve().is_relative_to(h.resolve()), f"{path} isn't in tmp_path"
    assert signing.get_master_key_store() is None, "an OS keystore would be used"
    assert signing.signing_key(create=False) is None and signing._load_registry() is None
    monkeypatch.setattr(signing, "_REGISTERED", {})
    monkeypatch.setattr(signing, "_KEPT", {}, raising=False)
    monkeypatch.setattr(signing, "_ADOPTED_IN_THIS_PROCESS", False)
    monkeypatch.setattr(terminal, "_at_a_terminal", lambda: True)
    monkeypatch.setattr(docked, "_a_products_own_call", lambda: False)
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    monkeypatch.setattr(docked, "_record_standing", lambda name, on, by: True)  # the ledger's line, a stand-in
    return h


def _doc():
    return {"version": pt.VERSION, "approvals": {PLUGIN: {"names": [NAMED], "keys": [], "at": "2026-11-05T08:00:00+00:00"}}}


def _first_run():
    signing = docked._signing()
    signing.adopt_if_fresh()
    assert signing.signing_key(create=False) is not None and signing._load_registry() is not None
    return signing


def _sign_control(monkeypatch, read_first=False):
    """`coreforged-mcp keyring sign-control`, as a process of its own runs it: nothing an earlier read or write
    registered, and no first run of its own. ``read_first``: the process reads the standing yes before it re-signs."""
    signing = docked._signing()
    monkeypatch.setattr(signing, "_REGISTERED", {})
    monkeypatch.setattr(signing, "_KEPT", {}, raising=False)
    monkeypatch.setattr(signing, "_ADOPTED_IN_THIS_PROCESS", False)
    if read_first:
        docked.read_standing()
    import cfkr_intake
    monkeypatch.setattr(cfkr_intake, "_stdin_is_terminal", lambda: True)
    cli._cmd_keyring_sign_control(argparse.Namespace())
    monkeypatch.setattr(signing, "_REGISTERED", {})  # the gateway's next start, a process of its own
    monkeypatch.setattr(signing, "_ADOPTED_IN_THIS_PROCESS", False)


# --- the writer and the signing key -----------------------------------------------------------------------------------

def test_the_writer_never_makes_the_signing_key(home):
    with pytest.raises(pt.NotSigned):
        pt._write(_doc())
    with pytest.raises(pt.NotSigned):
        pt.approve(PLUGIN, [NAMED])
    signing = docked._signing()
    assert signing.signing_key(create=False) is None, "the writer made the KeyRing's signing key"
    assert not Path(signing._sign_key_file()).exists() and signing._load_registry() is None
    assert not Path(pt.record_path()).exists()


def test_a_signing_key_with_no_signatures_refuses(home):
    signing = docked._signing()
    assert signing.signing_key(create=True) is not None  # a real key in this home's file, and no registry
    with pytest.raises(pt.NotSigned):
        pt._write(_doc())
    assert signing._load_registry() is None and not Path(pt.record_path()).exists(), "the writer wrote with no registry"


# --- sign-control keeps what still verifies ---------------------------------------------------------------------------

def test_an_approval_still_counts_after_sign_control(home, monkeypatch):
    monkeypatch.setattr(__import__("cfkr_intake"), "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(__import__("cfkr_intake"), "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    _first_run()
    pt.approve(PLUGIN, [NAMED])
    assert pt.approval(PLUGIN) == ((NAMED,), ())
    _sign_control(monkeypatch)
    assert pt.approval(PLUGIN) == ((NAMED,), ()), "sign-control dropped the approval's signature"


def test_an_approval_edited_before_sign_control_loses_its_signature(home, monkeypatch):
    monkeypatch.setattr(__import__("cfkr_intake"), "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(__import__("cfkr_intake"), "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    _first_run()
    pt.approve(PLUGIN, [NAMED])
    record = Path(pt.record_path())
    old = record.read_bytes()
    doc = json.loads(old.decode("utf-8"))
    doc["approvals"][PLUGIN]["names"].append(ADDED)
    record.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    _sign_control(monkeypatch)
    assert pt.approval(PLUGIN) == ((), ()), "sign-control signed an edited approval"
    record.write_bytes(old)  # the old copy, put back after the re-sign
    assert pt.approval(PLUGIN) == ((), ()), "sign-control carried the edited record's signature forward unchecked"


def test_a_standing_yes_still_counts_after_sign_control(home, monkeypatch):
    monkeypatch.setattr(__import__("cfkr_intake"), "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(__import__("cfkr_intake"), "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    _first_run()
    docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    assert docked.read_standing()[0] == [PRODUCT]
    _sign_control(monkeypatch)
    assert docked.read_standing()[0] == [PRODUCT], "sign-control dropped the standing yes's signature"


def test_sign_control_never_signs_an_edited_standing_yes(home, monkeypatch):
    monkeypatch.setattr(__import__("cfkr_intake"), "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(__import__("cfkr_intake"), "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    _first_run()
    docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    path = Path(docked._path(docked.STANDING_FILE))
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["products"][OTHER] = dict(doc["products"][PRODUCT])
    path.write_text(json.dumps(doc), encoding="utf-8")
    _sign_control(monkeypatch, read_first=True)
    assert docked.read_standing()[0] == [], "sign-control signed an edited standing yes as it stood"
