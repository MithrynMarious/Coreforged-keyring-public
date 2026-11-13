"""A re-sign never signs a gateway record as it stands, even in the process whose writer registered it (S-14j's judges'
LOW 1): a file that only its own writer signs is kept through a re-sign while its bytes still verify, and dropped once
they don't. That holds for the intake's own re-sign too, which names nothing to keep.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture): a temp home, a test key made in the test and never
shown, a stand-in terminal and ledger, and no keystore read or written.
"""
import json
from pathlib import Path

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_passthrough as pt
from test_s14i_standing_hold import OTHER, PRODUCT, _standing, fresh  # noqa: F401  (fresh is a fixture)


def test_a_resign_in_the_writers_process_never_signs_an_edited_standing_yes(fresh, monkeypatch):
    monkeypatch.setattr(fresh, "_KEPT", {})
    fresh.adopt_if_fresh()
    docked.allow_at_a_terminal(PRODUCT, once=False, until=None)  # its writer registers the file
    doc = json.loads(_standing().read_text(encoding="utf-8"))
    doc["products"][OTHER] = dict(doc["products"][PRODUCT])
    _standing().write_text(json.dumps(doc), encoding="utf-8")
    fresh.resign(require_terminal=False)  # the intake's own re-sign: nothing named to keep
    assert OTHER not in docked.read_standing()[0], "a re-sign signed an edited standing yes as it stood"


def test_a_resign_in_the_writers_process_never_signs_an_edited_approval(fresh, monkeypatch):
    monkeypatch.setattr(fresh, "_KEPT", {})
    fresh.adopt_if_fresh()
    pt.approve("s14k-proxy", ["S14K_SETTING"])  # its writer registers the record
    record = Path(pt.record_path())
    doc = json.loads(record.read_text(encoding="utf-8"))
    doc["approvals"]["s14k-proxy"]["names"].append("S14K_ADDED")
    record.write_text(json.dumps(doc), encoding="utf-8")
    fresh.resign(require_terminal=False)
    assert pt.approval("s14k-proxy") == ((), ()), "a re-sign signed an edited approval as it stood"
