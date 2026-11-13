"""dock-keep carries the retire generation into its write, so a keep that read before a retire can't make a yes count
again. No error from the write escapes the spend, so the buyer always gets its line. After another gateway's retire
the spend says the file didn't match its signature. And two pins: an allow's record write carries the generation, and
a retire changes the generation before it retires the signature, so a writer signing between the two steps is stopped.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import concurrent.futures
import contextlib
import json
import threading

import pytest

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gateway
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401
from test_s14q_unreadable_file_retires import _counts
from test_s14t_changed_retry_and_words import _writes_fail

RETIRED = "so the standing yes's signature was retired: each product needs a new yes"


def _held_up(monkeypatch) -> tuple:
    """The first replace of the standing yes waits once its writer has read the file, until the test says go."""
    read, go, real = threading.Event(), threading.Event(), docked._replace

    def replace(source, target):
        if not read.is_set():
            read.set()
            assert go.wait(20)
        return real(source, target)

    monkeypatch.setattr(docked, "_replace", replace)
    monkeypatch.setattr(docked, "_LOCK_WAIT", 0.3)
    return read, go


def _race(monkeypatch, write) -> str:
    """``write`` holds the lock past its read while a busy spend retires, then signs. Returns the spend's line."""
    read, go = _held_up(monkeypatch)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(write)
        assert read.wait(20)
        said = pool.submit(gateway._spend_the_yes_for_one_dock, PRODUCT).result()
        go.set()
        with contextlib.suppress(docked.StandingYesRefused):
            holder.result()
    return said


def _second_product() -> str:
    return next(name for name in sorted(docked._products()[0]) if name != PRODUCT)


# --- item 2: dock-keep -----------------------------------------------------------------------------------------------

def test_a_keep_that_read_before_a_busy_spends_retire_cant_make_the_yes_count_again(signed_yes, monkeypatch):
    path, old = signed_yes
    path.write_bytes((json.dumps(json.loads(old.decode("utf-8")), indent=4) + "\n\n").encode("utf-8"))  # held
    shown = docked.held_standing()
    assert PRODUCT in shown
    said = _race(monkeypatch, lambda: docked.keep_held(shown))
    assert said == f"another program held the file, {RETIRED}."
    assert not _counts(), "the one-dock yes counts again after a keep that read before the retire signed"


# --- item 3: no error escapes the spend ------------------------------------------------------------------------------

@pytest.mark.parametrize("error", [RuntimeError("unforeseen"), LookupError("unforeseen"), TypeError("unforeseen")],
                         ids=["RuntimeError", "LookupError", "TypeError"])
def test_no_error_from_the_write_escapes_the_spend(error, signed_yes, monkeypatch):
    path, old = signed_yes
    _writes_fail(monkeypatch, path, 1, error)
    assert gateway._spend_the_yes_for_one_dock(PRODUCT) == f"the file couldn't be written ({type(error).__name__}), {RETIRED}."
    assert not _counts()


# --- item 4: after another gateway's retire -------------------------------------------------------------------------

def test_a_spend_after_another_gateways_retire_says_the_file_didnt_match_its_signature(signed_yes):
    path, old = signed_yes
    docked._retire_standing()  # as another gateway retires it: the file stays byte for byte as it was
    assert path.read_bytes() == old
    said = gateway._spend_the_yes_for_one_dock(PRODUCT)
    assert said == f"the file didn't match its signature, {RETIRED}."


# --- item 5: pins for X4 and X5 ---------------------------------------------------------------------------------------

def test_an_allow_that_read_before_a_busy_spends_retire_cant_make_the_yes_count_again(signed_yes, monkeypatch):
    other = _second_product()
    _race(monkeypatch, lambda: docked.allow_at_a_terminal(other, once=False, until=None))
    assert not _counts(), "the one-dock yes counts again after an allow that read before the retire signed"


def test_a_writer_signing_between_the_retires_two_steps_is_stopped(signed_yes, monkeypatch):
    path, old = signed_yes
    other = _second_product()
    docked.allow_at_a_terminal(other, once=False, until=None)  # a second yes, so the holder has one to revoke
    signing = docked._signing()
    real_retire, first, done = signing.retire, [], threading.Event()

    def retire(*args, **kwargs):  # the spend's retire lets the holder sign right after it, before the retire returns
        answer = real_retire(*args, **kwargs)
        if not first:
            first.append(True)
            go.set()
            assert done.wait(20)
        return answer

    def holder():
        try:
            docked.disallow(other, by="terminal")
        finally:
            done.set()

    read, go = _held_up(monkeypatch)
    monkeypatch.setattr(signing, "retire", retire)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        held = pool.submit(holder)
        assert read.wait(20)
        pool.submit(gateway._spend_the_yes_for_one_dock, PRODUCT).result()
        with contextlib.suppress(docked.StandingYesRefused):
            held.result()
    assert not _counts(), "a writer that signed between the retire's two steps made the yes count again"
