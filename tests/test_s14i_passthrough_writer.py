"""No path writes a signed pass-through approval without the buyer at a real terminal (S-14i): the record's own writer
refuses as approve and revoke do, so a direct write with no terminal, from a product's own code, or before the
KeyRing's signing is set up writes nothing and signs nothing. approved_for leaves out a name held back at startup.

Safety: nothing is started. HOME, USERPROFILE, APPDATA and LOCALAPPDATA point at tmp_path, and the record's and the
signatures' paths are checked to be there. signing_key is always a stand-in: a test key made in the test and never
shown, or none, so no keystore is read. Every value is a stand-in.
"""
import os
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_passthrough as pt
from coreforged_mcp import cfmcp_terminal as terminal

PLUGIN = "s14i-proxy"
NAMED = "S14I_TOOL_SETTING"
KEY_LIKE = "".join(("s14iStandIn", "0Value9Xy8Zw7Qa1b2c3"))  # looks like a key; not a credential  pragma: allowlist secret


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setenv(NAMED, "s14i-stand-in-value")
    assert Path(pt.record_path()).resolve().is_relative_to(h.resolve()), "the record isn't in tmp_path"
    return h


def _key(monkeypatch, key):
    module = docked._signing()
    monkeypatch.setattr(module, "signing_key", lambda create=False: key)
    return module


@pytest.fixture
def signing(home, monkeypatch):
    """The KeyRing's signing, set up in the scratch home with a test key that exists only in this test."""
    module = _key(monkeypatch, os.urandom(32))
    assert Path(module._registry_path()).resolve().is_relative_to(home.resolve()), "the signatures aren't in tmp_path"
    module._write_registry({}, ())
    return module


def _as(monkeypatch, at_a_terminal, products_call=False):
    monkeypatch.setattr(terminal, "_at_a_terminal", lambda: at_a_terminal)
    monkeypatch.setattr(docked, "_a_products_own_call", lambda: products_call)


def _doc():
    return {"version": pt.VERSION,
            "approvals": {PLUGIN: {"names": [NAMED], "keys": [], "at": "2026-11-05T00:00:00+00:00"}}}


@pytest.mark.parametrize("how", ["no terminal", "a product's own call"])
def test_a_direct_write_that_isnt_the_buyers_writes_and_signs_nothing(how, signing, monkeypatch):
    _as(monkeypatch, at_a_terminal=how != "no terminal", products_call=how == "a product's own call")
    with pytest.raises(pt.NotTheBuyer):
        pt._write(_doc())
    assert not Path(pt.record_path()).exists(), "the writer wrote an approval"
    assert pt.IDENTITY not in signing._load_registry()["sigs"], "the writer signed an approval"
    assert pt.approval(PLUGIN) == ((), ()), "startup would pass the name"


def test_a_direct_write_before_the_keyrings_signing_is_set_up_writes_nothing(home, monkeypatch):
    signing = _key(monkeypatch, None)
    _as(monkeypatch, at_a_terminal=True)
    with pytest.raises(pt.NotSigned):
        pt._write(_doc())
    assert not Path(pt.record_path()).exists() and signing._load_registry() is None


def test_the_buyers_own_direct_write_is_signed_and_read(signing, monkeypatch):
    _as(monkeypatch, at_a_terminal=True)
    pt._write(_doc())
    assert pt.approval(PLUGIN) == ((NAMED,), ())


def test_a_revoke_with_nothing_to_take_back_still_refuses_with_no_terminal(signing, monkeypatch):
    _as(monkeypatch, at_a_terminal=False)
    with pytest.raises(pt.NotTheBuyer):
        pt.revoke(PLUGIN)


def test_approved_for_leaves_out_a_name_held_back_at_startup(signing, monkeypatch):
    _as(monkeypatch, at_a_terminal=True)
    pt.approve(PLUGIN, [NAMED])  # its value was plain at the yes, so the yes warned of no key
    assert pt.approved_for(PLUGIN) == (NAMED,)
    monkeypatch.setenv(NAMED, KEY_LIKE)
    assert pt.approved_for(PLUGIN) == (), "a held name came back as approved"


def test_approved_for_keeps_a_name_the_yes_warned_of(signing, monkeypatch):
    _as(monkeypatch, at_a_terminal=True)
    monkeypatch.setenv(NAMED, KEY_LIKE)
    pt.approve(PLUGIN, [NAMED], keys=[NAMED])
    assert pt.approved_for(PLUGIN) == (NAMED,)
