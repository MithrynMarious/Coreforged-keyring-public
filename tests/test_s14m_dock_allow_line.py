"""dock-allow's line when another program swaps the standing yes in while the buyer's yes is written: it says the file
wasn't signed and its yeses are held, never that nothing was changed, since the swapped file stays on disk.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture): a temp home, a test key made in the test and never
shown, a stand-in terminal and ledger, and no keystore read or written.
"""
import json
import os
from pathlib import Path

from coreforged_mcp import cfmcp_dock_request as request
from coreforged_mcp import cfmcp_docked as docked
from test_s14i_standing_hold import OTHER, PRODUCT, fresh  # noqa: F401  (fresh is a fixture)


def test_dock_allow_says_the_swapped_yes_is_held_never_that_nothing_changed(fresh, monkeypatch, capsys):
    fresh.adopt_if_fresh()
    monkeypatch.setattr(request, "_load_the_ledger", lambda: None)
    monkeypatch.setattr(docked, "_record_standing", lambda name, on, by: True)
    real = docked._replace

    def swapped(temporary, path):
        real(temporary, path)
        if os.path.basename(path) == docked.STANDING_FILE:
            doc = json.loads(Path(path).read_text(encoding="utf-8"))
            doc["products"][OTHER] = dict(doc["products"][PRODUCT])
            Path(path).write_text(json.dumps(doc), encoding="utf-8")

    monkeypatch.setattr(docked, "_replace", swapped)
    assert request.ask_and_write("dock-allow", PRODUCT, None, at_a_terminal=lambda: True, read=lambda prompt: "y") == 1
    err = capsys.readouterr().err
    assert "wasn't signed and nothing in it counts" in err and "dock-keep" in err, err
    assert "Nothing was changed" not in err, err
