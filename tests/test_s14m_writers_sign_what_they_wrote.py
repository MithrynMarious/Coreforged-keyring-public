"""Each of the gateway's writers signs the bytes it wrote, never what it reads back: a file another program swaps in
between the writer's replace and its signing is never signed and never counts, for the standing yes and for the
pass-through approvals. The writer refuses instead, with its own refusal.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture): a temp home, a test key made in the test and never
shown, a stand-in terminal and ledger, and no keystore read or written.
"""
import json
import os
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_passthrough as pt
from test_s14i_standing_hold import OTHER, PRODUCT, fresh  # noqa: F401  (fresh is a fixture)


def test_a_standing_yes_swapped_in_after_its_replace_is_never_signed(fresh, monkeypatch):
    fresh.adopt_if_fresh()
    real = docked._replace

    def swapped(temporary, path):
        real(temporary, path)
        if os.path.basename(path) == docked.STANDING_FILE:  # another program's file, a moment after the replace
            doc = json.loads(Path(path).read_text(encoding="utf-8"))
            doc["products"][OTHER] = dict(doc["products"][PRODUCT])
            Path(path).write_text(json.dumps(doc), encoding="utf-8")

    monkeypatch.setattr(docked, "_replace", swapped)
    with pytest.raises(docked.StandingYesRefused) as refused:
        docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    assert refused.value.code == "changed"
    monkeypatch.setattr(docked, "_replace", real)
    counted = docked.read_standing()[0]
    assert OTHER not in counted and PRODUCT not in counted, "the swapped-in standing yes was signed"


def test_an_approval_swapped_in_after_its_replace_is_never_signed(fresh, monkeypatch):
    fresh.adopt_if_fresh()
    real = os.replace

    def swapped(source, destination, *args, **kwargs):
        real(source, destination, *args, **kwargs)
        if os.path.abspath(destination) == os.path.abspath(pt.record_path()):  # another program's record
            doc = json.loads(Path(destination).read_text(encoding="utf-8"))
            doc["approvals"]["s14m-proxy"]["names"].append("S14M_PLANTED")
            Path(destination).write_text(json.dumps(doc), encoding="utf-8")

    monkeypatch.setattr(pt.os, "replace", swapped)
    with pytest.raises(pt.NotSigned) as refused:
        pt.approve("s14m-proxy", ["S14M_SETTING"])
    assert "changed on disk while it was being written" in str(refused.value)
    monkeypatch.setattr(pt.os, "replace", real)
    assert pt.approval("s14m-proxy") == ((), ()), "the swapped-in approval was signed"


def test_a_write_left_alone_is_signed_and_counts(fresh):
    fresh.adopt_if_fresh()
    docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    pt.approve("s14m-proxy", ["S14M_SETTING"])
    assert PRODUCT in docked.read_standing()[0]
    assert pt.approval("s14m-proxy")[0] == ("S14M_SETTING",)
