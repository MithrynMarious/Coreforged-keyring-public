"""A revoke's write whose signing refuses ("changed") retires the standing yes's signature too. A write that fails
once is tried again under the same lock before anything is retired, and a failure that lasts still retires. The spend
tells the buyer when it ended every yes, the switch says a newer CoreForged wrote the file as well as that the signature
was retired, and dock-clear says so when its remove fails after the retire.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import argparse
import asyncio
import builtins
import contextlib
import errno
import os
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli as cli
from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gateway
from coreforged_mcp import cfmcp_welcome_page as page
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401
from test_s14q_unreadable_file_retires import REVOKES, _counts, _once_held, _same
from test_s14r_newer_file_and_failed_write import NEWER, _held

RETIRED = "so the standing yes's signature was retired: each product needs a new yes"
APP_JS = Path(page.__file__).parent / "templates" / "welcome_page" / "app.js"


def _writes_fail(monkeypatch, path, times: int, error=None) -> list:
    """The revoke's first ``times`` writes of the file fail with ``error`` (an I/O error unless given); later ones run."""
    real, failed = docked._write, []

    def write(where, *args, **kwargs):
        if len(failed) < times and _same(where, path):
            failed.append(True)
            raise error if error is not None else OSError(errno.EIO, "an I/O error", str(where))
        return real(where, *args, **kwargs)

    monkeypatch.setattr(docked, "_write", write)
    return failed


# --- item 1: a write whose signing refuses ("changed") ------------------------------------------------------------

@pytest.mark.parametrize("revoke", ["disallow", "the spend"])
def test_a_write_whose_signing_refuses_retires_the_signature(revoke, signed_yes, monkeypatch):
    path, old = signed_yes
    failed = _writes_fail(monkeypatch, path, 1, docked.DockedListRefused("changed"))
    with contextlib.suppress(docked.StandingYesRefused):  # a revoke raises it ("changed"); the spend logs it
        REVOKES[revoke][0]()
    assert failed and path.read_bytes() == old
    assert not _counts(), f"the old signed copy still counts after {revoke}"


# --- item 2: one retry under the same lock -------------------------------------------------------------------------

def test_a_write_that_fails_once_is_tried_again_and_ends_no_yes(signed_yes, monkeypatch):
    path, old = signed_yes
    failed = _writes_fail(monkeypatch, path, 1)
    assert docked.disallow(PRODUCT, by="terminal") is True
    assert len(failed) == 1
    records, problem = docked.read_standing_records()
    assert problem is None and PRODUCT not in records, (records, problem)  # signed, without the revoked yes
    path.write_bytes(old)
    assert not _counts(), "the retry let the old signed copy count again"


def test_a_write_that_keeps_failing_still_retires(signed_yes, monkeypatch):
    path, old = signed_yes
    failed = _writes_fail(monkeypatch, path, 2)
    with pytest.raises(OSError) as raised:
        docked.disallow(PRODUCT, by="terminal")
    assert len(failed) == 2 and raised.value.retired == "write"
    assert not _counts()


# --- item 3: the spend tells the buyer -----------------------------------------------------------------------------

def test_the_spend_gives_the_buyer_the_retired_line(signed_yes, monkeypatch):
    path, old = signed_yes
    _writes_fail(monkeypatch, path, 2)
    assert gateway._spend_the_yes_for_one_dock(PRODUCT) == f"the file couldn't be written (OSError), {RETIRED}."


def test_the_agents_dock_carries_the_spends_line_to_the_buyer(signed_yes, monkeypatch):
    path, old = signed_yes
    monkeypatch.setattr(gateway, "_a_yes_for_one_dock", lambda name: True)
    monkeypatch.setattr(gateway, "_spend_the_yes_for_one_dock", lambda name: f"the file couldn't be written (OSError), {RETIRED}.")

    async def docked_now(*args, **kwargs):
        return {"docked": True, "reason": None}

    monkeypatch.setattr(gateway, "_dock_on_the_loop", docked_now)
    result, why = asyncio.run(gateway._the_agents_dock(PRODUCT, {}, None, None, None, None))
    assert result["standing_yes"] == f"the file couldn't be written (OSError), {RETIRED}." and why is None


# --- item 4: the switch on a newer file ----------------------------------------------------------------------------

def test_the_switch_off_on_a_newer_file_says_both(signed_yes, monkeypatch):
    path, old = signed_yes
    _once_held(monkeypatch, path, lambda: path.write_bytes(NEWER))
    assert gateway._switch_from_the_menu(PRODUCT, False)["code"] == "newer_retired"
    assert page.WORDS["standing_newer_retired"] == (f"A newer CoreForged wrote the file, {RETIRED}. Update CoreForged.")
    assert ('if (answer.code === "newer_retired") return [WORDS.standing_newer_retired, true];'
            in APP_JS.read_text(encoding="utf-8"))


# --- item 5: clear's remove fails after its retire -----------------------------------------------------------------

def test_dock_clear_says_the_signature_was_retired_when_its_remove_fails(signed_yes, monkeypatch, capsys):
    path, old = signed_yes
    path.write_bytes(_held(old))
    real = docked._replace

    def replace(source, target):  # S-34: the clear writes the file again with every product off, so its swap fails where the removal did
        if _same(target, path):
            raise OSError(errno.EIO, "an I/O error", str(target))
        return real(source, target)

    monkeypatch.setattr(docked, "_replace", replace)
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    with pytest.raises(SystemExit):
        cli.cmd_dock_held(argparse.Namespace(command="dock-clear"))
    err = capsys.readouterr().err
    assert f"Error: {docked._RETIRED_AT['write'].format(kind='OSError')}, {RETIRED}." in err.splitlines(), err  # S-34: its stage is the write's now
    assert "nothing was changed" not in err
