"""A busy one-dock spend whose retire can't write its guard file gives the buyer a line, not a crash. The guard line says
a yes may still count and how to revoke it. A retire changes the generation again right after it retires the signature,
so a writer that read the generation between the two steps and signs after the retire is stopped.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import concurrent.futures
import contextlib

import pytest

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gateway
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401
from test_s14q_unreadable_file_retires import _counts
from test_s14w_keep_spend_errors_and_pins import _held_up, _second_product

BUSY_LINE = ("the yes for one dock wasn't spent (busy), so it can still count: revoke it with "
             f"`coreforged-mcp dock-revoke {PRODUCT}`.")
GUARD_WORDS = ("the retire's guard file couldn't be written (PermissionError), so the standing yes's signature was "
               "retired, but a program that was writing could sign a yes again: if one still counts, revoke it with "
               "`coreforged-mcp dock-revoke {plugin}`")


def _guard_fails(monkeypatch):
    def bump():
        raise PermissionError(13, "the guard file is held")

    monkeypatch.setattr(docked, "_bump_retire_generation", bump)


# --- the busy spend's line ----------------------------------------------------------------------------------------------

def test_a_busy_spend_whose_guard_cant_be_written_gives_the_line_not_a_raise(signed_yes, monkeypatch):
    path, old = signed_yes
    other = _second_product()
    read, go = _held_up(monkeypatch)
    _guard_fails(monkeypatch)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(lambda: docked.allow_at_a_terminal(other, once=False, until=None))
        assert read.wait(20)
        said = pool.submit(gateway._spend_the_yes_for_one_dock, PRODUCT).result()
        retired = not docked._standing_verifies(str(path))
        go.set()
        with contextlib.suppress(docked.StandingYesRefused):
            holder.result()
    assert said == BUSY_LINE
    assert said.stage == "not_spent"
    assert retired, "the busy spend left the standing yes's signature in place"


# --- the guard line ------------------------------------------------------------------------------------------------------

def test_the_guard_line_says_a_yes_may_still_count_and_how_to_revoke_it(signed_yes, monkeypatch):
    path, old = signed_yes
    path.write_bytes(b"not a standing yes")  # there but not verifying, so the revoke retires the signature
    _guard_fails(monkeypatch)
    with pytest.raises(OSError) as raised:
        docked.disallow(PRODUCT, by="terminal")
    assert getattr(raised.value, "retired", None) == "guard"
    assert docked.retired_words(raised.value) == GUARD_WORDS.format(plugin="<plugin>")


def test_a_spends_guard_line_names_the_product_to_revoke(signed_yes, monkeypatch):
    path, old = signed_yes
    path.write_bytes(b"not a standing yes")
    _guard_fails(monkeypatch)
    said = gateway._spend_the_yes_for_one_dock(PRODUCT)
    assert said == GUARD_WORDS.format(plugin=PRODUCT) + "."
    assert "each product needs a new yes" not in said, "the guard line claims every yes ended when one may not have"


# --- the window between the bump and the signature's retire -------------------------------------------------------------

def test_a_writer_that_read_between_the_bump_and_the_retire_cant_make_the_yes_count_again(signed_yes, monkeypatch):
    other = _second_product()
    docked.allow_at_a_terminal(other, once=False, until=None)  # a second yes, so the writer has one to revoke
    signing = docked._signing()
    real_retire, held = signing.retire, []
    read, go = _held_up(monkeypatch)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        def retire(*args, **kwargs):  # the bump is done and the file still verifies: a writer reads both, then waits
            held.append(pool.submit(docked.disallow, other, "terminal"))
            assert read.wait(20)
            return real_retire(*args, **kwargs)

        monkeypatch.setattr(signing, "retire", retire)
        docked._retire_standing()  # without the lock, as a busy spend's retire is
        go.set()  # the writer signs only now, after the whole retire
        with contextlib.suppress(Exception):
            held[0].result(30)
    assert not _counts(), "a writer that read between the bump and the retire made the yes count again"


def test_a_retire_changes_the_generation_before_and_right_after_the_signatures_retire(signed_yes, monkeypatch):
    signing = docked._signing()
    calls, real_bump, real_retire = [], docked._bump_retire_generation, signing.retire

    def bump():
        calls.append("bump")
        real_bump()

    def retire(*args, **kwargs):
        calls.append("retire")
        return real_retire(*args, **kwargs)

    monkeypatch.setattr(docked, "_bump_retire_generation", bump)
    monkeypatch.setattr(signing, "retire", retire)
    docked._retire_standing()
    assert calls == ["bump", "retire", "bump"]


def test_a_second_generation_write_that_fails_still_says_the_guard_is_missing(signed_yes, monkeypatch):
    real_bump, calls = docked._bump_retire_generation, []

    def bump():
        calls.append(True)
        if len(calls) > 1:
            raise PermissionError(13, "the guard file is held")
        real_bump()

    monkeypatch.setattr(docked, "_bump_retire_generation", bump)
    with pytest.raises(OSError) as raised:
        docked._retire_standing()
    assert getattr(raised.value, "retired", None) == "guard"
    assert calls == [True, True]
    assert not _counts(), "the signature was not retired"
