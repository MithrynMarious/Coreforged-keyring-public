"""A revoke judges the standing yes's file by the bytes it read this time, or by none. When the file is taken away
while the revoke waits for the lock, the bytes an earlier read left on the thread never stand in for it, so the
signature is retired and the old signed copy, put back, doesn't count again: through disallow, and through the
one-dock spend in a worker thread that read the signed file earlier.

Safety: test_s14i_standing_hold's stand-ins (its fresh fixture), through test_s14n's signed_yes: a temp home, a test
key made in the test and never shown, and no keystore read or written.
"""
import concurrent.futures
import contextlib

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_gateway as gateway
from test_s14n_only_what_was_last_written_verifies import PRODUCT, fresh, signed_yes  # noqa: F401


def _taken_away_once_held(monkeypatch, path) -> list:
    """The file is deleted the first time the lock is held, as another program might while the revoke waits for it."""
    real, gone = docked._locked, []

    @contextlib.contextmanager
    def locked(*args, **kwargs):
        with real(*args, **kwargs) as held:
            if not gone and path.exists():
                path.unlink()
                gone.append(True)
            yield held

    monkeypatch.setattr(docked, "_locked", locked)
    return gone


def _counts() -> bool:
    return PRODUCT in docked.read_standing()[0]


def test_disallow_on_a_file_taken_away_under_the_lock_retires_the_signature(signed_yes, monkeypatch):
    path, old = signed_yes
    assert PRODUCT in docked.read_standing_records()[0]  # this thread's last read is the signed file
    gone = _taken_away_once_held(monkeypatch, path)
    docked.disallow(PRODUCT, by="terminal")
    assert gone, "the file wasn't taken away under the lock"
    path.write_bytes(old)
    assert not _counts(), "the old signed copy counts again after the revoke"


def test_the_spend_in_a_worker_that_read_the_file_earlier_retires_the_signature(signed_yes, monkeypatch):
    path, old = signed_yes
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as worker:  # one thread, reused as the loop's workers are
        assert PRODUCT in worker.submit(docked.read_standing_records).result()[0]
        gone = _taken_away_once_held(monkeypatch, path)
        worker.submit(gateway._spend_the_yes_for_one_dock, PRODUCT).result()
    assert gone, "the file wasn't taken away under the lock"
    path.write_bytes(old)
    assert not _counts(), "the old signed copy counts again after the spend"


def test_a_revoke_with_the_file_in_place_still_takes_the_yes_away(signed_yes):
    path, old = signed_yes
    assert PRODUCT in docked.read_standing_records()[0]
    assert docked.disallow(PRODUCT, by="terminal") is True
    assert not _counts()
    path.write_bytes(old)
    assert not _counts(), "the old signed copy counts again after an ordinary revoke"
