"""UNBOXING-228 S-21, CipherWard's C-7 on the consent gate (review-UNBOXING228-S21-consent-8b73bc5.md; the Magistrate's
"B and C-7 now", 2026-10-19): allow and disallow take ``by``, how the yes was given, and it has no default.

- allow(name, by) and disallow(name, by): a call without by is Python's own TypeError, raised before either runs, so it
  writes nothing, neither agent_dock.json nor a line in the ledger. The gateway's two callers pass it:
  _keep_the_standing_yes ("elicitation") and _switch_from_the_menu ("menu").
- With by they do what they did: a yes records since and by and writes one line, a yes there already keeps its first
  since and by and writes none, and a by outside STANDING_BY is a ValueError that writes nothing.

The file is the real one, under conftest's scratch home. The ledger's line is a stand-in that records what it is asked
for, as test_s21_consent_gate.py's a_ledger stands in when no gateway is started. The products are two of the table's.
"""
import inspect
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_docked as docked

DAM, PMM = "digital-analytics", "paid-media"  # two plugin names of the product table
# What isn't a way to give the standing yes, each as a by: none of them is in STANDING_BY.
NOT_A_BY = {"the agent": "agent", "the terminal": "tty", "the standing yes": "standing",
            "Menu in capitals": "Menu", "empty": "", "none": None, "a number": 5}


@pytest.fixture
def ledger(monkeypatch) -> list:
    """The ledger's lines for the standing yes, (plugin, on, by) each, kept in place of the KeyRing's writer, which a
    test with no gateway started has none of. Each says it was written, as allow needs to give a yes."""
    lines = []
    monkeypatch.setattr(docked, "_record_standing", lambda name, on, by: lines.append((name, on, by)) or True)
    return lines


def standing() -> Path:
    return Path(docked._path(docked.STANDING_FILE))


def written() -> list:
    """What the standing yes has left in ~/.coreforged, by name: its file, its lock and any temporary file."""
    path = standing()
    return sorted(entry.name for entry in path.parent.glob(path.name + "*"))


def test_allow_and_disallow_take_a_name_and_a_by_and_by_has_no_default():
    for change in (docked.allow, docked.disallow):
        parameters = inspect.signature(change).parameters
        assert list(parameters) == ["name", "by"]
        assert parameters["by"].default is inspect.Parameter.empty
        assert parameters["by"].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD, "positional is allowed"


@pytest.mark.parametrize("change", [docked.allow, docked.disallow], ids=["allow", "disallow"])
def test_a_call_with_no_by_is_a_type_error_and_writes_nothing(ledger, change):
    with pytest.raises(TypeError):
        change(PMM)
    with pytest.raises(TypeError):
        change(name=PMM)
    assert written() == [] and ledger == [], "no file, no lock and no line"
    docked.allow(PMM, "menu")  # a yes there is to keep, and to take away
    before, lines, files = standing().read_bytes(), list(ledger), written()
    with pytest.raises(TypeError):
        change(PMM)
    with pytest.raises(TypeError):
        change(DAM)
    assert standing().read_bytes() == before and ledger == lines and written() == files
    assert docked.read_standing() == ([PMM], None), "the yes there was is still given, and none was added"


@pytest.mark.parametrize("by", docked.STANDING_BY)
def test_with_a_by_allow_and_disallow_do_what_they_did(ledger, by):
    other = next(way for way in docked.STANDING_BY if way != by)
    assert docked.allow(PMM, by) is True
    records, problem = docked.read_standing_records()
    assert problem is None and list(records) == [PMM] and records[PMM]["by"] == by
    assert docked.allow(PMM, other) is False, "a yes there already keeps its first since and by"
    assert docked.read_standing_records() == (records, None)
    assert docked.allow(DAM, by=by) is True, "by may be named"
    assert docked.disallow(PMM, by) is True and docked.disallow(PMM, other) is False
    assert docked.read_standing() == ([DAM], None)
    assert docked.disallow(DAM, by=by) is True
    assert docked.read_standing() == ([], None)
    assert ledger == [(PMM, True, by), (DAM, True, by), (PMM, False, by), (DAM, False, by)], "a line for each change"


@pytest.mark.parametrize("by", NOT_A_BY.values(), ids=NOT_A_BY.keys())
def test_a_by_outside_standing_by_is_still_a_value_error_and_writes_nothing(ledger, by):
    docked.allow(DAM, "menu")  # a yes there is to keep, so there is a file to write over
    before, lines, files = standing().read_bytes(), list(ledger), written()
    for change in (docked.allow, docked.disallow):
        for name in (PMM, DAM):
            with pytest.raises(ValueError):
                change(name, by)
    assert standing().read_bytes() == before and ledger == lines and written() == files
    assert docked.read_standing() == ([DAM], None)


import pytest

# --- S-34 (staged for his sitting) -------------------------------------------------------------------------------------
# This file pins on-demand docking: a claimed, installed product docks only when a task needs it. Every claim now counts, so
# a start docks it unless the buyer's switch turned it off. Each test here runs with every product's switch turned off
# (cfmcp_docked.read_off names them all), the setup these tests were written for, and its assertions are as they were.
@pytest.fixture(autouse=True)
def _every_product_switched_off(request, monkeypatch):
    if request.node.originalname in set():
        return
    from coreforged_mcp import cfmcp_docked, cfmcp_product_install
    monkeypatch.setattr(cfmcp_docked, "read_off", lambda wait=None: (
        {product.plugin for product in cfmcp_product_install._PRODUCTS.values()}, None))
