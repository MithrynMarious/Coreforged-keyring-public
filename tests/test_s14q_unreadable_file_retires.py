"""A standing yes's file that can't be opened under the lock, as a folder put in its place, has its signature retired
before a revoke, a clear or the one-dock spend reports, so the old signed copy, put back, never counts again. A revoke
whose file was taken away under the lock writes its line in the ledger. Revoking a yes that isn't held leaves the file
as it was, and each thread judges the file by its own read.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import contextlib
import os
import threading

import pytest

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gateway
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401

REVOKES = {  # each way a yes is taken away, and whether it raises the error once the signature is retired
    "disallow": (lambda: docked.disallow(PRODUCT, by="terminal"), True),
    "clear_held": (lambda: docked.clear_held(), True),
    "the spend": (lambda: gateway._spend_the_yes_for_one_dock(PRODUCT), False),  # it logs the error instead
}


def _counts() -> bool:
    return PRODUCT in docked.read_standing()[0]


def _same(where, path) -> bool:
    return os.path.normcase(os.path.abspath(str(where))) == os.path.normcase(os.path.abspath(str(path)))


def _once_held(monkeypatch, path, then) -> list:
    """``then()`` runs the first time the standing yes's lock is held, as another program might act while it waits."""
    real, done = docked._lock_beside, []

    @contextlib.contextmanager
    def locked(where, *args, **kwargs):
        with real(where, *args, **kwargs) as held:
            if not done and _same(where, path):
                done.append(True)
                then()
            yield held

    monkeypatch.setattr(docked, "_locked", locked)
    monkeypatch.setattr(docked, "_lock_beside", locked)
    return done


def _swap_for_a_folder(path):
    path.unlink()
    path.mkdir()


# --- a file that can't be opened under the lock -----------------------------------------------------------------------

@pytest.mark.parametrize("revoke", sorted(REVOKES))
def test_a_file_swapped_for_a_folder_under_the_lock_has_its_signature_retired(revoke, signed_yes, monkeypatch):
    path, old = signed_yes
    done = _once_held(monkeypatch, path, lambda: _swap_for_a_folder(path))
    with contextlib.suppress(OSError):  # Windows refuses to open the folder; elsewhere it reads as not a file
        REVOKES[revoke][0]()
    assert done and path.is_dir(), "the file wasn't swapped for a folder under the lock"
    path.rmdir()
    path.write_bytes(old)
    assert not _counts(), f"the old signed copy counts again after {revoke}"


@pytest.mark.parametrize("revoke", sorted(REVOKES))
def test_a_file_the_system_wont_open_under_the_lock_is_retired_before_the_error(revoke, signed_yes, monkeypatch):
    path, old = signed_yes
    real, refused = docked._load_file, []

    def load(where, *args, **kwargs):
        if done and not refused and _same(where, path):
            refused.append(True)
            raise PermissionError(13, "the system refused to open it", str(where))
        return real(where, *args, **kwargs)

    done = _once_held(monkeypatch, path, lambda: None)
    monkeypatch.setattr(docked, "_load", load)
    monkeypatch.setattr(docked, "_load_file", load)
    run, raises = REVOKES[revoke]
    if raises:
        with pytest.raises(PermissionError):
            run()
    else:
        run()
    assert refused, "the file's open was never refused"
    assert path.read_bytes() == old
    assert not _counts(), f"the signed copy still counts after {revoke}"


# --- a file taken away under the lock ---------------------------------------------------------------------------------

def test_a_revoke_whose_file_was_taken_away_under_the_lock_writes_its_line(signed_yes, monkeypatch):
    path, old = signed_yes
    lines = []
    monkeypatch.setattr(docked, "_record_standing", lambda name, on, by: lines.append((name, on, by)) or True)
    done = _once_held(monkeypatch, path, path.unlink)
    docked.disallow(PRODUCT, by="terminal")
    assert done and not path.exists()
    assert lines == [(PRODUCT, False, "terminal")], lines


# --- pins, green by design: each is shown red with its mutant placed --------------------------------------------------

def test_revoking_a_yes_that_isnt_held_leaves_the_file_as_it_was(signed_yes):
    path, old = signed_yes
    other = next(name for name in sorted(docked._products()[0]) if name != PRODUCT)
    assert docked.disallow(other, by="terminal") is False
    assert path.read_bytes() == old
    assert _counts(), "revoking a yes that wasn't held took the held one away"


def test_each_thread_judges_the_file_by_its_own_read(signed_yes, monkeypatch, tmp_path):
    path, old = signed_yes
    elsewhere = tmp_path / "elsewhere" / docked.STANDING_FILE
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(b"not a standing yes")
    real = docked._load

    def load(where, *args, **kwargs):
        answer = real(where, *args, **kwargs)
        reader = threading.Thread(target=real, args=(str(elsewhere),))  # another thread reads, between read and check
        reader.start()
        reader.join()
        return answer

    monkeypatch.setattr(docked, "_load", load)
    assert docked.disallow(PRODUCT, by="terminal") is True, "the revoke judged another thread's read"
    assert not _counts()
