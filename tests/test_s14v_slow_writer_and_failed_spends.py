"""A writer that read the standing yes before a retire can't sign it after: it reads the retire generation with the
file and checks it once it has signed, so the one-dock yes a busy spend retired never counts again. Every failed spend
retires, and when even the retire fails the buyer is told the yes wasn't spent. The dock answers carry the retire's
stage, so the page can name a newer CoreForged, and a spend that retires a held or vanished file says so. Any kind of
error from the signing retires.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import asyncio
import concurrent.futures
import contextlib
import threading
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gateway
from coreforged_mcp import cfmcp_welcome_page as page
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401
from test_s14q_unreadable_file_retires import _counts, _once_held
from test_s14r_newer_file_and_failed_write import NEWER, _held
from test_s14t_changed_retry_and_words import _writes_fail

RETIRED = "so the standing yes's signature was retired: each product needs a new yes"
APP_JS = Path(page.__file__).parent / "templates" / "welcome_page" / "app.js"


def _spend_busy(monkeypatch, path):
    """The spend, run while this thread holds the standing yes's lock, so it finds the lock busy."""
    monkeypatch.setattr(docked, "_LOCK_WAIT", 0.3)
    with docked._lock_beside(str(path)), concurrent.futures.ThreadPoolExecutor(max_workers=1) as worker:
        return worker.submit(gateway._spend_the_yes_for_one_dock, PRODUCT).result()


# --- LOW 1: a slower writer can't undo a busy spend's retire -------------------------------------------------------

def test_a_writer_that_read_before_a_busy_spends_retire_cant_make_the_yes_count_again(signed_yes, monkeypatch):
    path, old = signed_yes
    other = next(name for name in sorted(docked._products()[0]) if name != PRODUCT)
    docked.allow_at_a_terminal(other, once=False, until=None)  # a second yes, so the holder has one to revoke
    assert _counts()
    monkeypatch.setattr(docked, "_LOCK_WAIT", 0.3)
    read, go, real = threading.Event(), threading.Event(), docked._replace

    def replace(source, target):  # the holder has read the file under its lock, and waits here until the test says go
        if not read.is_set():
            read.set()
            assert go.wait(20)
        return real(source, target)

    monkeypatch.setattr(docked, "_replace", replace)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(docked.disallow, other, "terminal")
        assert read.wait(20)
        said = pool.submit(gateway._spend_the_yes_for_one_dock, PRODUCT).result()  # busy: it retires
        go.set()
        with contextlib.suppress(docked.StandingYesRefused):
            holder.result()
    assert said == f"another program held the file, {RETIRED}."
    assert not _counts(), "the one-dock yes counts again after the slower writer signed"


# --- LOW 2: every failed spend retires -----------------------------------------------------------------------------

def test_a_spend_whose_lock_file_cant_be_opened_retires_and_says_so(signed_yes, monkeypatch):
    path, old = signed_yes

    def locked(*args, **kwargs):
        raise PermissionError(13, "the lock file can't be opened")

    monkeypatch.setattr(docked, "_locked", locked)
    said = gateway._spend_the_yes_for_one_dock(PRODUCT)
    assert said == f"the yes for one dock couldn't be spent (PermissionError), {RETIRED}."
    assert not _counts()


def test_a_busy_spend_whose_retire_fails_tells_the_buyer_the_yes_wasnt_spent(signed_yes, monkeypatch):
    path, old = signed_yes

    def retire():
        raise docked.DockedListRefused("not_retired")

    monkeypatch.setattr(docked, "_retire_standing", retire)
    said = _spend_busy(monkeypatch, path)
    assert said == (f"the yes for one dock wasn't spent (busy), so it can still count: revoke it with "
                    f"`coreforged-mcp dock-revoke {PRODUCT}`.")
    assert said.stage == "not_spent"
    assert page.WORDS["standing_not_spent"] == ("CoreForged couldn't spend the yes for this one dock, so it can still "
                                                "count: turn its standing yes off here.")
    assert ('if (answer.standing_yes_stage === "not_spent") return [`${said} ${WORDS.standing_not_spent}`, "failed"];'
            in APP_JS.read_text(encoding="utf-8"))


# --- INFO: the retire's stage reaches the page, and held or vanished files say so -----------------------------------

def test_the_agents_dock_carries_the_retires_stage(signed_yes, monkeypatch):
    path, old = signed_yes
    _once_held(monkeypatch, path, lambda: path.write_bytes(NEWER))
    monkeypatch.setattr(gateway, "_a_yes_for_one_dock", lambda name: True)

    async def docked_now(*args, **kwargs):
        return {"docked": True, "reason": None}

    monkeypatch.setattr(gateway, "_dock_on_the_loop", docked_now)
    result, why = asyncio.run(gateway._the_agents_dock(PRODUCT, {}, None, None, None, None))
    assert result["standing_yes"] == f"a newer gateway wrote the file, {RETIRED}."
    assert result["standing_yes_stage"] == "newer"


def test_coreforged_dock_and_the_pages_dock_carry_the_stage(signed_yes, monkeypatch):
    line = f"a newer gateway wrote the file, {RETIRED}."
    monkeypatch.setattr(gateway, "_discover_plugins", lambda: {PRODUCT: {"name": PRODUCT}})
    monkeypatch.setattr(gateway, "_dock_gate", lambda *args: None)
    monkeypatch.setattr(gateway, "_claimed_plugins", lambda: {PRODUCT})
    monkeypatch.setattr(gateway, "_docked_now", lambda name: True)
    monkeypatch.setattr(docked, "add_docked", lambda name: None)

    async def agents_dock(*args, **kwargs):
        return {"docked": True, "reason": None, "standing_yes": line, "standing_yes_stage": "newer"}, None

    monkeypatch.setattr(gateway, "_the_agents_dock", agents_dock)
    said = asyncio.run(gateway.coreforged_dock(type("Ctx", (), {"session": None})(), PRODUCT))
    assert said["standing_yes_stage"] == "newer", said
    spent = gateway._Spent(line)
    spent.stage = "newer"
    monkeypatch.setattr(gateway, "forget_the_no", lambda name: None)
    monkeypatch.setattr(gateway, "_a_yes_for_one_dock", lambda name: True)
    monkeypatch.setattr(gateway, "_from_the_page", lambda *args, **kwargs: {"code": None})
    monkeypatch.setattr(gateway, "_spend_the_yes_for_one_dock", lambda name: spent)
    assert gateway._dock_from_the_menu(PRODUCT)["standing_yes_stage"] == "newer"
    js = APP_JS.read_text(encoding="utf-8")
    assert ('if (answer.standing_yes_stage === "newer") return [`${said} ${WORDS.standing_newer_retired}`, "failed"];'
            in js)


def test_a_spend_on_a_held_file_says_the_signature_was_retired(signed_yes):
    path, old = signed_yes
    path.write_bytes(_held(old))  # edited unsigned before the spend, so its yeses are held already
    said = gateway._spend_the_yes_for_one_dock(PRODUCT)
    assert said == f"the file had been changed outside CoreForged, {RETIRED}."
    assert said.stage == "held"


# --- INFO: a second kind of error from the signing -----------------------------------------------------------------

@pytest.mark.parametrize("error", [LookupError("an unforeseen lookup"), TypeError("an unforeseen type")],
                         ids=["LookupError", "TypeError"])
def test_another_kind_of_error_from_the_write_retires(error, signed_yes, monkeypatch):
    path, old = signed_yes
    _writes_fail(monkeypatch, path, 1, error)
    with pytest.raises(type(error)):
        docked.disallow(PRODUCT, by="terminal")
    assert not _counts()
