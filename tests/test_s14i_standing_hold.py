"""The standing yes is held for one yes (S-14i, on the product owner's word, "Hold them for one yes"): the KeyRing's
first run no longer signs agent_dock.json as it finds it, and before that run nothing verifies, so a planted record
never counts by itself. A record no yes signed is held, and status lists it, until the buyer keeps it with one command
in their own terminal, or clears it. A new yes while yeses are held throws none away.

Safety: nothing is started. HOME, USERPROFILE, APPDATA and LOCALAPPDATA point at tmp_path, and the standing yes's and
the signatures' paths are checked to be there. signing_key is a stand-in: none until the first run makes a test key,
which exists only in the test and is never shown, so no keystore is read or written. Every record is a stand-in.
"""
import argparse
import builtins
import json
import os
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gw
from coreforged_mcp import cfmcp_terminal as terminal
from coreforged_mcp.cfmcp_product_install import _PRODUCTS

PRODUCT, OTHER = sorted({product.plugin for product in _PRODUCTS.values() if not product.bundled})[:2]


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """A home the KeyRing never ran in: no signing key and no signatures until its first run makes them."""
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    module = docked._signing()
    made = {}
    monkeypatch.setattr(module, "signing_key",
                        lambda create=False: made.setdefault("key", os.urandom(32)) if create else made.get("key"))
    monkeypatch.setattr(module, "_ADOPTED_IN_THIS_PROCESS", False)
    monkeypatch.setattr(module, "_REGISTERED", {})
    monkeypatch.setattr(module, "_WRITER_ONLY", set(), raising=False)
    assert Path(module._registry_path()).resolve().is_relative_to(h.resolve()), "the signatures aren't in tmp_path"
    assert _standing().resolve().is_relative_to(h.resolve()), "the standing yes isn't in tmp_path"
    assert module._load_registry() is None and module.signing_key() is None
    monkeypatch.setattr(docked, "_record_standing", lambda name, on, by: True)  # the ledger's line, a stand-in
    _at_the_terminal(monkeypatch)
    return module


def _standing():
    return Path(docked._path(docked.STANDING_FILE))


def _plant(*plugins):
    _standing().parent.mkdir(parents=True, exist_ok=True)
    records = {plugin: {"since": "2026-10-18T19:35:03+00:00", "by": "menu"} for plugin in plugins or (PRODUCT,)}
    _standing().write_text(json.dumps({"version": 2, "products": records}), encoding="utf-8")


def _at_the_terminal(monkeypatch, there=True, products_call=False, answer="y"):
    monkeypatch.setattr(terminal, "_at_a_terminal", lambda: there)
    monkeypatch.setattr(docked, "_a_products_own_call", lambda: products_call)
    monkeypatch.setattr(builtins, "input", lambda prompt="": answer)


def _command(name):
    cli.cmd_dock_held(argparse.Namespace(command=name))


def test_cipherwards_planted_standing_yes_before_the_first_run_passes_nothing(fresh):
    _plant()
    assert docked.read_standing()[0] == [], "a planted standing yes counted before the first run"
    fresh.adopt_if_fresh()
    assert docked.read_standing()[0] == [], "the first run adopted a planted standing yes"
    assert docked.STANDING_FILE not in fresh._load_registry()["sigs"], "the first run signed it"


def test_a_standing_yes_planted_after_the_first_run_passes_nothing(fresh):
    fresh.adopt_if_fresh()
    _plant()
    assert docked.read_standing()[0] == [], "a read signed a planted standing yes"
    assert docked.STANDING_FILE not in fresh._load_registry()["sigs"]


def test_a_yes_written_before_the_first_run_is_held_and_never_adopted(fresh):
    docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    fresh.adopt_if_fresh()
    assert docked.read_standing()[0] == [], "the first run adopted a yes nothing signed"
    assert list(docked.held_standing()) == [PRODUCT]


def test_a_held_yes_is_listed_in_status_and_counts_only_after_dock_keep(fresh, capsys):
    _plant()
    fresh.adopt_if_fresh()
    status = gw._agent_dock()
    assert status["standing_yes"] == [] and status["held"] == [PRODUCT] and "dock-keep" in status["held_note"]
    _command("dock-keep")
    assert docked.read_standing()[0] == [PRODUCT], "the kept yes doesn't count"
    assert "held" not in gw._agent_dock() and docked.held_standing() == {}
    assert "Kept:" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["no terminal", "a product's own call"])
def test_keeping_or_clearing_refuses_anyone_but_the_buyer_at_a_terminal(how, fresh, monkeypatch):
    _plant()
    fresh.adopt_if_fresh()
    shown = docked.held_standing()
    _at_the_terminal(monkeypatch, there=how != "no terminal", products_call=how == "a product's own call")
    for name in ("dock-keep", "dock-clear"):
        with pytest.raises(SystemExit):
            _command(name)
    with pytest.raises(docked.StandingYesRefused):
        docked.keep_held(shown)
    with pytest.raises(docked.StandingYesRefused):
        docked.clear_held()
    assert docked.read_standing()[0] == [] and list(docked.held_standing()) == [PRODUCT]


def test_dock_keep_never_makes_the_signing_key(fresh):
    _plant()
    with pytest.raises(docked.StandingYesRefused) as refused:
        docked.keep_held(docked.held_standing())
    assert refused.value.code == "not_signed"
    assert fresh.signing_key() is None and fresh._load_registry() is None, "keeping made the signing"


def test_dock_keep_signs_nothing_the_buyer_was_not_shown(fresh):
    _plant()
    fresh.adopt_if_fresh()
    shown = docked.held_standing()
    _plant(PRODUCT, OTHER)
    with pytest.raises(docked.StandingYesRefused) as refused:
        docked.keep_held(shown)
    assert refused.value.code == "changed" and docked.read_standing()[0] == []


def test_dock_clear_clears_the_held_yeses(fresh, capsys):
    _plant()
    fresh.adopt_if_fresh()
    _command("dock-clear")
    assert docked.held_standing() == {} and docked.read_standing()[0] == []
    assert _standing().exists(), "S-34: the file stays, with every product off in it"
    assert docked.read_off() == (set(docked._products()[0]), None), "signed, every product off, as a damaged file reads"
    assert "Cleared:" in capsys.readouterr().out


def test_a_new_yes_while_yeses_are_held_throws_none_away(fresh):
    _plant()
    fresh.adopt_if_fresh()
    with pytest.raises(docked.StandingYesRefused) as refused:
        docked.allow_at_a_terminal(OTHER, once=False, until=None)
    assert refused.value.code == "held" and list(docked.held_standing()) == [PRODUCT]
    assert docked.read_standing()[0] == []


def test_a_fresh_install_with_no_standing_yes_changes_nothing(fresh):
    assert docked.read_standing() == ([], None)
    fresh.adopt_if_fresh()
    assert docked.read_standing() == ([], None) and not _standing().exists()
    assert docked.STANDING_FILE not in fresh._load_registry()["sigs"]
    assert "held" not in gw._agent_dock()


def test_the_buyers_yes_after_the_first_run_counts_and_an_edit_to_it_passes_nothing(fresh):
    fresh.adopt_if_fresh()
    docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    assert docked.read_standing()[0] == [PRODUCT]
    doc = json.loads(_standing().read_text(encoding="utf-8"))
    doc["products"][OTHER] = dict(doc["products"][PRODUCT])
    _standing().write_text(json.dumps(doc), encoding="utf-8")
    assert docked.read_standing()[0] == [], "an edited standing yes counted"


def test_the_standing_yes_is_checked_on_the_very_bytes_it_counts(fresh, monkeypatch):
    """A writer that swaps a planted file in around the parse, and the signed one back after it, gains nothing: the
    read checks the signature on the bytes it parsed (CipherWard's S-14i LOW)."""
    fresh.adopt_if_fresh()
    docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    signed = _standing().read_bytes()
    doc = json.loads(signed.decode("utf-8"))
    doc["products"][OTHER] = dict(doc["products"][PRODUCT])
    planted, real = json.dumps(doc).encode("utf-8"), docked._load_file

    def swapped(path, *args, **kwargs):
        if os.path.basename(path) != docked.STANDING_FILE:
            return real(path, *args, **kwargs)
        Path(path).write_bytes(planted)
        try:
            return real(path, *args, **kwargs)
        finally:
            Path(path).write_bytes(signed)

    monkeypatch.setattr(docked, "_load_file", swapped)
    assert docked.read_standing()[0] == [], "a product swapped in around the parse counted"
    assert OTHER not in docked.held_standing() or docked.read_standing()[0] == []
