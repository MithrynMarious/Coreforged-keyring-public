"""A standing yes there that doesn't verify has its signature retired: a revoke, the one-dock yes's spend (disallow)
and clear_held each take the signature out of the registry before anything says "Done.", so the old signed copy, put
back, never counts again; "Done." is said only when the retire worked. A keep whose file another program changed
after its replace says so, not that the yeses changed while the buyer was asked.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture): a temp home, a test key made in the test and never
shown, a stand-in terminal and ledger, and no keystore read or written.
"""
import argparse
import builtins
import json

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_dock_request as request
from coreforged_mcp import cfmcp_docked as docked
from test_s14n_only_what_was_last_written_verifies import (PRODUCT, _after_the_replace, fresh,  # noqa: F401
                                                           signed_yes)

UNVERIFIABLE = {
    "garbage": lambda old: b"not a standing yes",
    # the same record, written as no writer writes it (wider indent, a blank last line), so its bytes aren't the ones signed
    "re-serialized": lambda old: (json.dumps(json.loads(old.decode("utf-8")), indent=4) + "\n\n").encode("utf-8"),
}


def _ask(kind, monkeypatch):
    monkeypatch.setattr(request, "_load_the_ledger", lambda: None)
    monkeypatch.setattr(docked, "_record_standing", lambda name, on, by: True)
    return request.ask_and_write(kind, PRODUCT, None, at_a_terminal=lambda: True, read=lambda prompt: "y")


def _counts() -> bool:
    return PRODUCT in docked.read_standing()[0]


@pytest.mark.parametrize("unverifiable", sorted(UNVERIFIABLE))
def test_a_dock_revoke_on_an_unverifiable_file_retires_its_signature_before_done(signed_yes, unverifiable,
                                                                                monkeypatch, capsys):
    path, old = signed_yes
    path.write_bytes(UNVERIFIABLE[unverifiable](old))
    assert _ask("dock-revoke", monkeypatch) == 0
    assert "Done." in capsys.readouterr().out
    path.write_bytes(old)
    assert not _counts(), "the old signed copy counts again after dock-revoke said Done."


@pytest.mark.parametrize("unverifiable", sorted(UNVERIFIABLE))
def test_the_spends_disallow_on_an_unverifiable_file_retires_its_signature(signed_yes, unverifiable):
    path, old = signed_yes
    path.write_bytes(UNVERIFIABLE[unverifiable](old))
    docked.disallow(PRODUCT, by="terminal")  # the one-dock yes's spend, as cfmcp_gateway calls it
    path.write_bytes(old)
    assert not _counts(), "the old signed copy counts again after the spend"


@pytest.mark.parametrize("unverifiable", sorted(UNVERIFIABLE))
def test_clear_held_on_an_unverifiable_file_retires_its_signature(signed_yes, unverifiable):
    path, old = signed_yes
    path.write_bytes(UNVERIFIABLE[unverifiable](old))
    docked.clear_held()
    path.write_bytes(old)
    assert not _counts(), "the old signed copy counts again after clear_held"


def test_dock_revoke_says_done_only_when_the_retire_worked(signed_yes, monkeypatch, capsys):
    path, old = signed_yes
    path.write_bytes(UNVERIFIABLE["garbage"](old))

    def cannot(identity):
        raise OSError("the registry can't be written")

    monkeypatch.setattr(docked._signing(), "retire", cannot, raising=False)
    assert _ask("dock-revoke", monkeypatch) == 1
    out = capsys.readouterr()
    assert "Done." not in out.out
    assert "Nothing was changed." in out.err


def test_a_keep_whose_file_was_swapped_after_its_replace_says_so(signed_yes, monkeypatch, capsys):
    path, old = signed_yes
    path.write_bytes(UNVERIFIABLE["re-serialized"](old))  # held: the same yes, not as it was signed
    assert PRODUCT in docked.held_standing()
    _after_the_replace(monkeypatch, docked, path, lambda target: target.write_bytes(b"{}"))
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    with pytest.raises(SystemExit):
        cli.cmd_dock_held(argparse.Namespace(command="dock-keep"))
    err = capsys.readouterr().err
    assert "changed while you were asked" not in err
    assert "while your keep was being written" in err
    assert "nothing was changed" not in err
    assert not _counts()
