"""UPGRADEPATH-265 S-16 round 3: the judge's recheck of round 2 (cfmcp_meter).

- MEDIUM 1: a kept answer dated more than a few minutes (5) ahead of this machine's clock no longer outranks the next
  answer, so an extension or a refund lands, and a forged far-future date isn't permanent. Within the skew, answers
  still order by date. An answer is stored whatever its date.
- LOW 2: while the ledger's last good copy can't be written, a new case is refused as "unwritable" and the ledger is
  put back as it was; a known case passes. The copy never leads the ledger.
- LOW 3: a backslash anywhere is refused, after the host too.
"""
import datetime
import hashlib
import logging
import os

import pytest

from coreforged_mcp import cfmcp_docked, cfmcp_identity, cfmcp_meter
from coreforged_mcp.cfmcp_meter import MeterError

SHARD_A = hashlib.sha256(b"test shard a").hexdigest()
DAM = "digital-analytics-manager"
WEBSITES = cfmcp_meter.Terms("website", 5)
SITES = [f"site{n}.test" for n in range(1, 8)]
NOW = datetime.datetime(2026, 11, 2, 19, 0, 0, tzinfo=datetime.timezone.utc)


@pytest.fixture
def claimed(monkeypatch):
    shards = {DAM: SHARD_A}
    monkeypatch.setattr(cfmcp_identity, "load_all_identities",
                        lambda write_back=True: {slug: {"shard": shard} for slug, shard in shards.items()})
    return shards


@pytest.fixture
def clock(monkeypatch):
    """This machine's clock, held at NOW."""
    monkeypatch.setattr(cfmcp_meter, "_now", lambda: NOW)
    return NOW


def _path():
    return cfmcp_meter.ledger_path(DAM)


def _bytes(path=None):
    with open(path or _path(), "rb") as f:
        return f.read()


def _record_all(sites):
    return [cfmcp_meter.record(DAM, WEBSITES, site) for site in sites]


def _iso(moment):
    return moment.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat()


# --- MEDIUM 1: a future-dated answer ------------------------------------------------------------------------------

def test_a_far_future_answer_gives_way_to_the_next_so_an_extension_lands(claimed, clock):
    _record_all(SITES[:5])
    cfmcp_meter.note_coreforged(DAM, count=5, allowance=5, at=NOW + datetime.timedelta(days=365))
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[5]).reason == "over_allowance"
    extended = cfmcp_meter.note_coreforged(DAM, count=5, allowance=10)
    assert (extended.count, extended.allowance, extended.at, extended.stale) == (5, 10, _iso(NOW), False)
    status = cfmcp_meter.status(DAM, WEBSITES)
    assert (status.allowance, status.coreforged_at) == (10, _iso(NOW))
    sixth = cfmcp_meter.record(DAM, WEBSITES, SITES[5])
    assert (sixth.reason, sixth.count, sixth.allowance) == ("recorded", 6, 10)


@pytest.mark.parametrize("ahead, outranks", [
    (datetime.timedelta(0), True), (datetime.timedelta(minutes=2), True), (datetime.timedelta(minutes=5), True),
    (datetime.timedelta(minutes=5, seconds=1), False), (datetime.timedelta(hours=1), False),
    (datetime.timedelta(days=365), False),
])
def test_a_kept_answer_a_little_ahead_still_orders_by_date_and_one_further_ahead_gives_way(claimed, clock, ahead,
                                                                                          outranks):
    cfmcp_meter.note_coreforged(DAM, count=1, allowance=5, at=NOW + ahead)
    earlier = cfmcp_meter.note_coreforged(DAM, count=2, allowance=7, at=NOW - datetime.timedelta(days=1))
    assert earlier.stale is outranks
    status = cfmcp_meter.status(DAM, WEBSITES)
    assert (status.allowance, status.coreforged_count) == ((5, 1) if outranks else (7, 2))


def test_an_answer_is_stored_whatever_its_date(claimed, clock):
    far = NOW + datetime.timedelta(days=365)
    answer = cfmcp_meter.note_coreforged(DAM, count=1, allowance=5, at=far)
    assert (answer.at, answer.stale) == (_iso(far), False)
    assert cfmcp_meter.status(DAM, WEBSITES).coreforged_at == _iso(far)


def test_a_far_future_answer_gives_way_even_to_an_answer_dated_before_this_machines_clock(claimed, clock):
    cfmcp_meter.note_coreforged(DAM, count=0, allowance=50, at=NOW + datetime.timedelta(days=3650))
    refund = cfmcp_meter.note_coreforged(DAM, count=0, allowance=0, at=NOW - datetime.timedelta(hours=2))
    assert (refund.allowance, refund.stale) == (0, False)
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[0]).reason == "over_allowance"


# --- LOW 2: a copy that can't be kept -----------------------------------------------------------------------------

def test_while_a_directory_stands_where_the_copy_goes_a_new_case_is_refused_and_a_known_one_passes(claimed):
    _record_all(SITES[:2])
    copy = _path() + ".bak"
    os.remove(copy)
    os.mkdir(copy)  # nothing can be written where the copy goes
    before = _bytes()
    for site in SITES[2:5]:
        new = cfmcp_meter.record(DAM, WEBSITES, site)
        assert (new.allowed, new.reason, new.recorded) == (False, "unwritable", False)
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[0]).reason == "known"
    assert _bytes() == before  # the ledger is put back as it was
    assert not os.path.exists(_path() + ".tmp")
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.note_coreforged(DAM, count=2, allowance=5)
    assert refused.value.code == "unwritable"
    assert _bytes() == before
    os.rmdir(copy)
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[2]).reason == "recorded"
    assert _bytes(copy) == _bytes()


def _refusing_replace(monkeypatch, refuse):
    """cfmcp_docked._replace refusing the replaces ``refuse(target, nth)`` names; nth counts replaces onto target."""
    real, seen = cfmcp_docked._replace, {}

    def replace(source, target):
        seen[target] = seen.get(target, 0) + 1
        if refuse(target, seen[target]):
            raise PermissionError(13, "Access is denied")
        return real(source, target)

    monkeypatch.setattr(cfmcp_docked, "_replace", replace)


def test_a_copy_that_cant_be_written_puts_the_ledger_back_and_refuses_the_new_case(claimed, monkeypatch, caplog):
    _record_all(SITES[:2])
    ledger, copy = _bytes(), _bytes(_path() + ".bak")
    _refusing_replace(monkeypatch, lambda target, nth: target.endswith(".bak"))
    caplog.set_level(logging.WARNING, logger="coreforged")
    new = cfmcp_meter.record(DAM, WEBSITES, SITES[2])
    assert (new.allowed, new.reason, new.recorded) == (False, "unwritable", False)
    assert (_bytes(), _bytes(_path() + ".bak")) == (ledger, copy)
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[1]).reason == "known"
    assert cfmcp_meter.status(DAM, WEBSITES).count == 2
    assert caplog.records  # the refusal is logged, not silent


def test_a_copy_that_cant_be_written_after_a_restore_leaves_the_ledger_missing_and_the_copy_as_it_was(claimed,
                                                                                                    monkeypatch):
    _record_all(SITES[:2])
    copy = _bytes(_path() + ".bak")
    os.remove(_path())  # the copy restores it at the next write
    _refusing_replace(monkeypatch, lambda target, nth: target.endswith(".bak"))
    new = cfmcp_meter.record(DAM, WEBSITES, SITES[2])
    assert (new.allowed, new.reason) == (False, "unwritable")
    assert not os.path.exists(_path()) and _bytes(_path() + ".bak") == copy
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[0]).reason == "known"  # from the copy
    assert cfmcp_meter.status(DAM, WEBSITES).count == 2


def test_the_copy_never_leads_the_ledger(claimed, monkeypatch):
    _record_all(SITES[:2])
    ledger, copy = _bytes(), _bytes(_path() + ".bak")
    _refusing_replace(monkeypatch, lambda target, nth: target == _path())
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[2]).reason == "unwritable"
    assert (_bytes(), _bytes(_path() + ".bak")) == (ledger, copy)


def test_if_the_ledger_cant_be_put_back_either_it_keeps_the_case_and_says_so(claimed, monkeypatch, caplog):
    _record_all(SITES[:2])
    copy = _bytes(_path() + ".bak")
    _refusing_replace(monkeypatch, lambda target, nth: target.endswith(".bak") or (target == _path() and nth > 1))
    caplog.set_level(logging.WARNING, logger="coreforged")
    new = cfmcp_meter.record(DAM, WEBSITES, SITES[2])
    assert (new.allowed, new.reason, new.recorded, new.count) == (True, "recorded", True, 3)  # it is in the ledger
    assert _bytes(_path() + ".bak") == copy  # a write behind, never ahead
    assert any("write behind" in r.getMessage() for r in caplog.records)


# --- LOW 3: a backslash after the host ----------------------------------------------------------------------------

@pytest.mark.parametrize("raw", ["a.com\\path", "https://a.com/path\\x", "a.com/\\", "https://a.com/?q=\\",
                                 "https://a.com/#\\", "http://a.com:8080/x\\y"])
def test_a_backslash_anywhere_is_refused_after_the_host_too(raw):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.case_key("website", raw)
    assert refused.value.code == "bad_host"
