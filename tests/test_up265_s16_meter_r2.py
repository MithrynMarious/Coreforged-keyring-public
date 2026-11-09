"""UPGRADEPATH-265 S-16 round 2: the judge's round-1 findings and the localhost rule (cfmcp_meter).

- HIGH 1: a folder that refuses new files refuses the new case at once, as "unwritable". The write goes through one
  fixed temporary name under the ledger's lock, so nothing retries under other names.
- HIGH 2 and MEDIUM 3: a website with a backslash, user info, or a scheme not followed by // is refused, never guessed.
- MEDIUM 4: a ledger that can't be opened just now refuses a new case as "busy", and nothing moves. A damaged ledger
  is set aside and its last good copy restored, so no unsynced id and no answer from CoreForged is lost. A set-aside
  that fails changes nothing and refuses the new case as "unwritable".
- localhost, names under .localhost, the loopback addresses and the unspecified ones pass for every product without
  being counted or recorded. Every other IP address is a case, LAN addresses included.
- LOW 10: IPv4 shorthands are read as browsers read them, and key as the dotted form.
- LOW 7: an older answer from CoreForged never replaces a newer one.
- LOW 8: an IPv6 zone id is refused, and no exception the meter raises carries the case.
- LOW 9: a lock file that can't be made refuses the new case.
"""
import datetime
import hashlib
import json
import logging
import os
import subprocess
import tempfile
import threading

import pytest

from checkout_fixtures import child_env
from coreforged_mcp import cfmcp_docked, cfmcp_identity, cfmcp_meter
from coreforged_mcp.cfmcp_meter import MeterError

SHARD_A = hashlib.sha256(b"test shard a").hexdigest()
DAM = "digital-analytics-manager"
EOM = "engine-optimization-manager"
WEBSITES = cfmcp_meter.Terms("website", 5)
SITES = [f"site{n}.test" for n in range(1, 8)]
AT = datetime.datetime(2026, 11, 2, 12, 0, tzinfo=datetime.timezone.utc)


@pytest.fixture
def claimed(monkeypatch):
    shards = {DAM: SHARD_A, EOM: SHARD_A}
    monkeypatch.setattr(cfmcp_identity, "load_all_identities",
                        lambda write_back=True: {slug: {"shard": shard} for slug, shard in shards.items()})
    return shards


def _folder():
    return os.path.join(os.path.expanduser("~"), ".coreforged")


def _meter_files():
    folder = _folder()
    return sorted(n for n in os.listdir(folder) if n.startswith("cfmcp_meter")) if os.path.isdir(folder) else []


def _path():
    return cfmcp_meter.ledger_path(DAM)


def _bytes(path=None):
    with open(path or _path(), "rb") as f:
        return f.read()


def _record_all(sites, slug=DAM):
    return [cfmcp_meter.record(slug, WEBSITES, site) for site in sites]


# --- HIGH 1: a folder that refuses new files ----------------------------------------------------------------------

def test_a_folder_that_refuses_new_files_refuses_the_new_case_at_once(claimed, monkeypatch):
    cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    folder, real_open, tries = os.path.normcase(os.path.abspath(_folder())), os.open, []

    def refusing_open(file, flags, *args, **kwargs):
        name = os.fspath(file)
        if (flags & os.O_CREAT and not name.endswith(".lock")
                and os.path.normcase(os.path.dirname(os.path.abspath(name))) == folder):
            tries.append(os.path.basename(name))
            raise PermissionError(13, "Access is denied")
        return real_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", refusing_open)
    monkeypatch.setattr(tempfile, "TMP_MAX", 50)  # so a writer that retries under new names still ends, and is counted
    before = _bytes()
    new = cfmcp_meter.record(DAM, WEBSITES, SITES[1])
    assert (new.allowed, new.reason, new.recorded) == (False, "unwritable", False)
    assert len(tries) == 1, tries
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[0]).reason == "known"
    assert _bytes() == before


def _my_sid():
    out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True,
                         env=child_env()).stdout
    return out.strip().split(",")[-1].strip().strip('"')


@pytest.mark.skipif(os.name != "nt", reason="a real deny in a Windows access list")
def test_a_real_deny_on_the_folder_refuses_the_new_case_at_once_and_a_known_case_passes(claimed):
    cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    folder, sid, answers = _folder(), _my_sid(), {}

    def both():
        answers["new"] = cfmcp_meter.record(DAM, WEBSITES, SITES[1])
        answers["known"] = cfmcp_meter.record(DAM, WEBSITES, SITES[0])

    subprocess.run(["icacls", folder, "/deny", f"*{sid}:(WD,AD)"], capture_output=True, check=True, env=child_env())
    try:
        worker = threading.Thread(target=both, daemon=True)
        worker.start()
        worker.join(10)
        assert not worker.is_alive(), "record gave no answer within 10 s"
    finally:
        subprocess.run(["icacls", folder, "/remove:d", f"*{sid}"], capture_output=True, check=True, env=child_env())
    assert (answers["new"].allowed, answers["new"].reason) == (False, "unwritable")
    assert answers["known"].reason == "known"


def test_a_temporary_file_a_crash_left_is_replaced_and_none_is_left_behind(claimed):
    cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    with open(_path() + ".tmp", "wb") as f:
        f.write(b"half a ledger")
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[1]).reason == "recorded"
    assert not os.path.exists(_path() + ".tmp")


# --- HIGH 2 and MEDIUM 3: addresses a browser reads another way ---------------------------------------------------

@pytest.mark.parametrize("raw", [
    "http://f.com\\@a.com", "f.com\\@a.com", "https://f.com\\a.com/", "f.com\\", "\\\\f.com",
    "http://user@a.com/", "http://user:pw@a.com/", "user@a.com", "https://@a.com/", "a.com@b.com",
    "http:/f.com", "https:/g.com", "https:g.com", "http:f.com", "HTTPS:g.com", "http:8080", "ftp:/f.com",
    "mailto:someone@a.com", "javascript:alert(1)", "f.com:/x", "f.com:8080x",
])
def test_an_address_a_browser_would_read_another_way_is_refused(raw):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.case_key("website", raw)
    assert refused.value.code == "bad_host"


@pytest.mark.parametrize("raw, key", [
    ("example.com:8080/path", "example.com"), ("shop.example.com:443", "shop.example.com"),
    ("https://example.com/a@b", "example.com"), ("https://example.com/?next=http://other.com", "example.com"),
    ("HTTPS://Example.com", "example.com"), ("localhost:3000", "localhost"),
])
def test_a_host_with_a_port_or_an_at_sign_past_the_host_still_keys(raw, key):
    assert cfmcp_meter.case_key("website", raw) == key


# --- MEDIUM 4: the set-aside --------------------------------------------------------------------------------------

def test_a_ledger_that_cant_be_opened_now_refuses_a_new_case_as_busy_and_nothing_moves(claimed, monkeypatch):
    _record_all(SITES[:2])
    path, real_open = _path(), os.open
    before, files = _bytes(), _meter_files()

    def refusing_reads(file, flags, *args, **kwargs):
        if os.fspath(file) == path and not flags & (os.O_WRONLY | os.O_RDWR):
            raise PermissionError(13, "The file is in use by another process")
        return real_open(file, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", refusing_reads)
    new = cfmcp_meter.record(DAM, WEBSITES, SITES[2])
    assert (new.allowed, new.reason, new.recorded) == (False, "busy", False)
    assert cfmcp_meter.check(DAM, WEBSITES, SITES[2]).reason == "busy"
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[0]).reason == "known"  # read from the last good copy
    assert cfmcp_meter.status(DAM, WEBSITES).problem == "unopenable"
    monkeypatch.setattr(os, "open", real_open)
    assert _meter_files() == files and _bytes() == before
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[2]).reason == "recorded"


def test_a_damaged_ledger_is_set_aside_and_its_last_good_copy_restored_so_nothing_is_lost(claimed, caplog):
    decisions = _record_all(SITES[:5])
    cfmcp_meter.note_coreforged(DAM, count=3, allowance=5, at=AT, synced=[d.case_id for d in decisions[:3]])
    unsynced = cfmcp_meter.unsynced_cases(DAM)
    assert unsynced == [d.case_id for d in decisions[3:]]
    good = _bytes()
    assert _bytes(_path() + ".bak") == good
    with open(_path(), "ab") as f:
        f.write(b"x")  # one byte appended to a full ledger
    caplog.set_level(logging.INFO, logger="coreforged")
    sixth = cfmcp_meter.record(DAM, WEBSITES, SITES[5])
    assert (sixth.allowed, sixth.reason, sixth.count, sixth.allowance, sixth.source) \
        == (False, "over_allowance", 5, 5, "coreforged")
    assert json.loads(_bytes()) == json.loads(good)  # the ledger is its last good copy again
    assert cfmcp_meter.unsynced_cases(DAM) == unsynced
    status = cfmcp_meter.status(DAM, WEBSITES)
    assert (status.local_count, status.coreforged_count, status.coreforged_at, status.problem) \
        == (5, 3, "2026-11-02T12:00:00+00:00", None)
    aside = [n for n in _meter_files() if ".unreadable-" in n]
    assert len(aside) == 1
    with open(os.path.join(_folder(), aside[0]), "rb") as f:
        assert f.read() == good + b"x"
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "not_json" in warnings[0].getMessage()
    assert [cfmcp_meter.record(DAM, WEBSITES, site).reason for site in SITES[5:]] == ["over_allowance"] * 2


def test_a_damaged_ledger_that_cant_be_set_aside_is_left_as_it_is_and_the_new_case_refused(claimed, monkeypatch):
    _record_all(SITES[:2])
    with open(_path(), "ab") as f:
        f.write(b"x")
    damaged, files, real_replace = _bytes(), _meter_files(), cfmcp_docked._replace

    def refusing_set_aside(source, target):
        if ".unreadable-" in os.path.basename(target):
            raise PermissionError(13, "Access is denied")
        return real_replace(source, target)

    monkeypatch.setattr(cfmcp_docked, "_replace", refusing_set_aside)
    new = cfmcp_meter.record(DAM, WEBSITES, SITES[2])
    assert (new.allowed, new.reason, new.recorded) == (False, "unwritable", False)
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[0]).reason == "known"  # read from the last good copy
    assert _bytes() == damaged and _meter_files() == files


def test_a_deleted_ledger_is_restored_from_its_last_good_copy(claimed):
    _record_all(SITES[:5])
    os.remove(_path())
    assert cfmcp_meter.status(DAM, WEBSITES).count == 5
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[5]).reason == "over_allowance"
    (license_,) = json.loads(_bytes())["licenses"].values()
    assert len(license_["cases"]) == 5


def test_when_both_copies_are_damaged_both_are_set_aside_and_a_fresh_ledger_begins(claimed):
    _record_all(SITES[:2])
    for path in (_path(), _path() + ".bak"):
        with open(path, "ab") as f:
            f.write(b"x")
    decision = cfmcp_meter.record(DAM, WEBSITES, SITES[2])
    assert (decision.reason, decision.count) == ("recorded", 1)
    assert len([n for n in _meter_files() if ".unreadable-" in n]) == 2


# --- localhost isn't a case; every other address is -------------------------------------------------------------

LOCAL = ["localhost", "LOCALHOST", "http://localhost:3000/", "localhost.", "app.localhost", "www.localhost",
         "http://dev.app.localhost:8080/", "127.0.0.1", "127.0.0.2", "127.255.255.254", "http://127.0.0.1:5000/",
         "127.1", "2130706433", "0x7f.0.0.1", "0177.0.0.1", "[::1]", "http://[::1]:8080/", "[0:0:0:0:0:0:0:1]",
         "[::ffff:127.0.0.1]", "[::ffff:7f00:1]", "0.0.0.0", "0", "[::]", "[::ffff:0.0.0.0]"]


@pytest.mark.parametrize("raw", LOCAL)
@pytest.mark.parametrize("slug", [DAM, EOM])
def test_localhost_by_any_name_passes_uncounted_and_unrecorded_for_every_product(claimed, slug, raw):
    for decision in (cfmcp_meter.check(slug, WEBSITES, raw), cfmcp_meter.record(slug, WEBSITES, raw)):
        assert (decision.allowed, decision.reason, decision.recorded, decision.case_id) == (True, "local", False, None)
    assert _meter_files() == []


def test_localhost_passes_even_when_the_allowance_is_used_up_and_still_counts_nothing(claimed):
    _record_all(SITES[:5])
    assert cfmcp_meter.record(DAM, WEBSITES, "http://localhost:8080/").reason == "local"
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[5]).reason == "over_allowance"
    assert cfmcp_meter.status(DAM, WEBSITES).count == 5


def test_localhost_still_needs_a_claimed_product(claimed):
    claimed.clear()
    assert cfmcp_meter.record(DAM, WEBSITES, "localhost").reason == "unclaimed"


@pytest.mark.parametrize("raw, key", [
    ("192.168.1.10", "192.168.1.10"), ("http://10.0.0.1:8080/", "10.0.0.1"), ("172.16.0.1", "172.16.0.1"),
    ("169.254.1.1", "169.254.1.1"), ("8.8.8.8", "8.8.8.8"), ("1.0.0.0", "1.0.0.0"), ("128.0.0.1", "128.0.0.1"),
    ("[fe80::1]", "fe80::1"), ("[2001:db8::1]", "2001:db8::1"), ("[::ffff:192.168.1.10]", "192.168.1.10"),
    ("localhost.example.com", "localhost.example.com"), ("mylocalhost", "mylocalhost"),
])
def test_every_other_address_is_a_case_lan_addresses_included(claimed, raw, key):
    assert cfmcp_meter.case_key("website", raw) == key
    decision = cfmcp_meter.record(DAM, WEBSITES, raw)
    assert (decision.allowed, decision.reason, decision.recorded) == (True, "recorded", True)


# --- LOW 10: IPv4 shorthands --------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw, key", [
    ("192.168.1", "192.168.0.1"), ("3232235777", "192.168.1.1"), ("0xc0.0xa8.1.1", "192.168.1.1"),
    ("0300.0250.1.1", "192.168.1.1"), ("0xC0A80101", "192.168.1.1"), ("192.168.257", "192.168.1.1"),
    ("1234567890", "73.150.2.210"), ("10.1", "10.0.0.1"), ("http://0x0A.0.0.1:8080/", "10.0.0.1"),
    ("4294967295", "255.255.255.255"), ("1.2.3.4.", "1.2.3.4"),
    ("127.1", "127.0.0.1"), ("2130706433", "127.0.0.1"), ("0x7f.0.0.1", "127.0.0.1"), ("0177.0.0.1", "127.0.0.1"),
])
def test_an_ipv4_shorthand_keys_as_its_dotted_form_as_browsers_read_it(raw, key):
    assert cfmcp_meter.case_key("website", raw) == key


@pytest.mark.parametrize("raw", ["256.0.0.1", "1.2.3.256", "1.2.3.4.5", "08.0.0.1", "09", "0x1g.0.0.1", "example.123",
                                 "4294967296", "999999999999"])
def test_a_host_that_ends_in_a_number_but_isnt_an_ipv4_address_is_refused(raw):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.case_key("website", raw)
    assert refused.value.code == "bad_host"


# --- LOW 7: the newest answer -------------------------------------------------------------------------------------

def test_an_older_answer_from_coreforged_never_replaces_a_newer_one(claimed):
    (first,) = _record_all(SITES[:1])
    cfmcp_meter.note_coreforged(DAM, count=1, allowance=5, at=AT)
    older = cfmcp_meter.note_coreforged(DAM, count=0, allowance=50, at=AT - datetime.timedelta(days=30),
                                        synced=[first.case_id])
    assert (older.count, older.allowance, older.at, older.marked, older.stale) \
        == (1, 5, "2026-11-02T12:00:00+00:00", 1, True)
    status = cfmcp_meter.status(DAM, WEBSITES)
    assert (status.allowance, status.coreforged_count, status.coreforged_at, status.unsynced) \
        == (5, 1, "2026-11-02T12:00:00+00:00", 0)
    newer = cfmcp_meter.note_coreforged(DAM, count=2, allowance=6, at=AT + datetime.timedelta(days=1))
    assert (newer.count, newer.allowance, newer.at, newer.stale) == (2, 6, "2026-11-03T12:00:00+00:00", False)


# --- LOW 8: zone ids, and errors that carry nothing ---------------------------------------------------------------

@pytest.mark.parametrize("raw", ["http://[fe80::1%ü]/", "http://[fe80::1%25eth0]/", "[fe80::1%eth0]",
                                 "http://[fe80::1%251]/"])
def test_an_ipv6_zone_id_is_refused(claimed, raw):
    for call in (lambda: cfmcp_meter.case_key("website", raw), lambda: cfmcp_meter.case_id(DAM, "website", raw),
                 lambda: cfmcp_meter.check(DAM, WEBSITES, raw), lambda: cfmcp_meter.record(DAM, WEBSITES, raw)):
        with pytest.raises(MeterError) as refused:
            call()
        assert refused.value.code == "bad_host"
    assert _meter_files() == []


@pytest.mark.parametrize("raw", [
    "http://[fe80::1%üsecret]/", "http://[::1", "https://secret-client.com:port/", "x" * 64 + ".secret-client.com",
    "http://secretü.com\\@a.com", "https:secret-client.com", "secret-client.com\x00", "https://user@secret.com/",
    "secret.123", 12345,
])
def test_no_exception_the_meter_raises_carries_the_case(claimed, raw):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.record(DAM, WEBSITES, raw)
    error = refused.value
    assert error.__context__ is None and error.__cause__ is None
    assert getattr(error, "object", None) is None
    text = str(error) + repr(error.args)
    assert "secret" not in text and "ü" not in text and "12345" not in text


# --- LOW 9: the lock file ----------------------------------------------------------------------------------------

def test_a_lock_file_that_cant_be_made_refuses_the_new_case_and_a_known_case_passes(claimed):
    cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    lock = _path() + ".lock"
    os.remove(lock)
    os.mkdir(lock)  # nothing can make a file under that name now
    before = _bytes()
    new = cfmcp_meter.record(DAM, WEBSITES, SITES[1])
    assert (new.allowed, new.reason, new.recorded) == (False, "unwritable", False)
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[0]).reason == "known"
    assert _bytes() == before
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.note_coreforged(DAM, count=1, allowance=5)
    assert refused.value.code == "unwritable"
