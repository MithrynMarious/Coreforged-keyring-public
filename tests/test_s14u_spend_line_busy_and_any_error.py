"""The buyer sees the spend's line: coreforged_dock (and so the terminal's dock) and the page's Dock both carry it, and
the page shows why every yes ended. A spend that finds the lock busy retires the signature, since the one-dock yes
can't be taken away and would count again, and says so. Any error from the write or its signing retires, and the
"changed" words stay pinned.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import asyncio
import concurrent.futures
import types
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gateway
from coreforged_mcp import cfmcp_welcome_page as page
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401
from test_s14q_unreadable_file_retires import _counts
from test_s14t_changed_retry_and_words import _writes_fail

RETIRED = "so the standing yes's signature was retired: each product needs a new yes"
LINE = f"the file couldn't be written (PermissionError), {RETIRED}."
APP_JS = Path(page.__file__).parent / "templates" / "welcome_page" / "app.js"


# --- LOW 1: the spend's line reaches the buyer ---------------------------------------------------------------------

def test_coreforged_dock_gives_the_buyer_the_spends_line(signed_yes, monkeypatch):
    monkeypatch.setattr(gateway, "_discover_plugins", lambda: {PRODUCT: {"name": PRODUCT}})
    monkeypatch.setattr(gateway, "_dock_gate", lambda *args: None)
    monkeypatch.setattr(gateway, "_claimed_plugins", lambda: {PRODUCT})
    monkeypatch.setattr(gateway, "_docked_now", lambda name: True)
    monkeypatch.setattr(docked, "add_docked", lambda name: None)

    async def agents_dock(*args, **kwargs):  # the agent's dock, its one-dock yes spent and every yes ended
        return {"docked": True, "reason": None, "standing_yes": LINE}, None

    monkeypatch.setattr(gateway, "_the_agents_dock", agents_dock)
    said = asyncio.run(gateway.coreforged_dock(types.SimpleNamespace(session=None), PRODUCT))
    assert said["standing_yes"] == LINE and said["docked"] is True and said["code"] is None, said


def test_the_pages_dock_carries_the_spends_line(signed_yes, monkeypatch):
    monkeypatch.setattr(gateway, "forget_the_no", lambda name: None)
    monkeypatch.setattr(gateway, "_a_yes_for_one_dock", lambda name: True)
    monkeypatch.setattr(gateway, "_from_the_page", lambda *args, **kwargs: {"code": None})
    monkeypatch.setattr(gateway, "_spend_the_yes_for_one_dock", lambda name: LINE)
    monkeypatch.setattr(gateway, "_docked_now", lambda name: True)
    assert gateway._dock_from_the_menu(PRODUCT) == {"docked": True, "code": None, "restart_needed": False,
                                                    "standing_yes": LINE}


def test_the_page_shows_why_every_yes_ended_after_its_dock():
    js = APP_JS.read_text(encoding="utf-8")
    assert 'if (typeof answer.standing_yes === "string") {' in js
    assert 'return [`${said} ${WORDS.standing_retired}`, "failed"];' in js


# --- LOW 2: a spend that finds the lock busy -----------------------------------------------------------------------

def test_a_spend_that_finds_the_lock_busy_retires_and_says_so(signed_yes, monkeypatch):
    path, old = signed_yes
    monkeypatch.setattr(docked, "_LOCK_WAIT", 0.3)
    with docked._lock_beside(str(path)), concurrent.futures.ThreadPoolExecutor(max_workers=1) as worker:
        said = worker.submit(gateway._spend_the_yes_for_one_dock, PRODUCT).result()
    assert said == f"another program held the file, {RETIRED}."
    assert path.read_bytes() == old
    assert not _counts(), "the one-dock yes still counts after a spend that found the lock busy"


# --- INFO: any error from the signing, and the "changed" words --------------------------------------------------------

def test_any_error_from_the_write_retires_before_it_is_raised(signed_yes, monkeypatch):
    path, old = signed_yes
    _writes_fail(monkeypatch, path, 1, RuntimeError("the signing failed in a way no one foresaw"))
    with pytest.raises(RuntimeError) as raised:
        docked.disallow(PRODUCT, by="terminal")
    assert raised.value.retired == "write"
    assert not _counts(), "the old signed copy counts after an unforeseen error"


def test_a_refused_signing_says_another_program_changed_the_file(signed_yes, monkeypatch):
    path, old = signed_yes
    _writes_fail(monkeypatch, path, 1, docked.DockedListRefused("changed"))
    with pytest.raises(docked.StandingYesRefused) as raised:
        docked.disallow(PRODUCT, by="terminal")
    assert docked.retired_words(raised.value) == f"another program changed the file while it was being written, {RETIRED}"
