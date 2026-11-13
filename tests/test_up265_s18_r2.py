"""UPGRADEPATH-265 S-18 round 2: the judge's round-1 findings (cfmcp_meter).

- MEDIUM 1: TIMEOUT bounds the whole check-in, from the name lookup and the connection through the status line to
  the last byte of the body, across every batch. A call past it counts as CoreForged couldn't answer, and admit falls
  back. The connection of a call still running at the deadline is shut, so its thread ends.
- LOW 2: after CoreForged refuses the licence (404), a new case stops as "licence_refused" until a check-in gets a
  200, even when later check-ins can't be answered. A known case passes.
- LOW 3: S-16's note_coreforged never erases CoreForged's acknowledged ids or its seq.
- LOW 4: a case CoreForged lets start but this computer's ledger can't record stops as "try_again", so every case
  that started is in the ledger.
- LOW 5: an unreadable shard has its own stop, never "unclaimed".
- LOW 6: the past-the-allowance stop offers an extension only once its link is set.

The servers here listen on 127.0.0.1, on a port each test opens and closes, and the one name lookup is a stub:
nothing leaves the machine.
"""
import contextlib
import datetime
import json
import re
import socket
import threading
import time

import pytest

from coreforged_mcp import cfmcp_docked, cfmcp_email_on_file, cfmcp_identity, cfmcp_meter
from test_up265_s18_admit import DAM, EMAIL, SHARD, SITES, T0, WEBSITES, FakeCoreForged, offline

REFUSED = (404, b'{"error":"check_in_refused"}')
WORKER = "coreforged-meter-check-in"


@pytest.fixture(autouse=True)
def _never_the_network(monkeypatch):
    def refuse(url, body, timeout):
        raise AssertionError("a test reached for the network")

    monkeypatch.setattr(cfmcp_meter, "_transport", refuse, raising=False)
    monkeypatch.setattr(cfmcp_meter, "_TRIED", {}, raising=False)


@pytest.fixture
def claimed(monkeypatch):
    shards = {DAM: SHARD}
    monkeypatch.setattr(cfmcp_identity, "load_all_identities",
                        lambda write_back=True: {slug: {"shard": shard} for slug, shard in shards.items()})
    monkeypatch.setattr(cfmcp_email_on_file, "load_email", lambda: EMAIL)
    return shards


@pytest.fixture
def clock(monkeypatch):
    now = {"at": T0}
    monkeypatch.setattr(cfmcp_meter, "_now", lambda: now["at"])
    return now


def admit(site, transport):
    return cfmcp_meter.admit(DAM, WEBSITES, site, transport=transport)


def words(stop, kind="website"):
    return cfmcp_meter.stop_words(stop, kind)


def _http(status, body=b""):
    head = f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close"
    return (head + "\r\n\r\n").encode("ascii") + body


def _read_request(connection):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = connection.recv(65536)
        if not chunk:
            return
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    match = re.search(rb"(?i)content-length:\s*(\d+)", head)
    while match and len(rest) < int(match.group(1)):
        chunk = connection.recv(65536)
        if not chunk:
            return
        rest += chunk


@contextlib.contextmanager
def serve(response, at_once=0, piece=1 << 20, gap=0.0, limit=6.0):
    """One connection on 127.0.0.1: the first ``at_once`` bytes of ``response`` at once, the rest in ``piece``-byte
    pieces ``gap`` seconds apart, for at most ``limit`` seconds; then it closes."""
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(limit)
    url = f"http://127.0.0.1:{listener.getsockname()[1]}/functions/v1/license-check-in"

    def run():
        with contextlib.suppress(OSError):
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(limit)
                _read_request(connection)
                connection.sendall(response[:at_once])
                stop = time.monotonic() + limit
                for start in range(at_once, len(response), piece):
                    if time.monotonic() > stop:
                        break
                    connection.sendall(response[start:start + piece])
                    time.sleep(gap)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield url
    finally:
        listener.close()
        thread.join(limit + 2)


def _workers_end_within(seconds):
    end = time.monotonic() + seconds
    for thread in [t for t in threading.enumerate() if t.name == WORKER]:
        thread.join(max(0.0, end - time.monotonic()))
    return not [t for t in threading.enumerate() if t.name == WORKER and t.is_alive()]


def _timed_out(url, timeout):
    started = time.monotonic()
    with pytest.raises(OSError):  # TimeoutError among them
        cfmcp_meter._post(url, b"{}", timeout)
    return time.monotonic() - started


# --- MEDIUM 1: the whole call within TIMEOUT --------------------------------------------------------------------

def test_post_gives_the_status_and_the_body():
    with serve(_http(200, b'{"ok": 1}')) as url:
        assert cfmcp_meter._post(url, b"{}", 3.0) == (200, b'{"ok": 1}')
    with serve(_http(503, b'{"error":"check_in_unavailable"}')) as url:
        assert cfmcp_meter._post(url, b"{}", 3.0) == (503, b'{"error":"check_in_unavailable"}')


def test_a_trickled_status_line_ends_at_the_timeout_and_its_thread_ends():
    with serve(_http(200, b"{}"), piece=1, gap=0.2) as url:
        assert _timed_out(url, 1.0) < 1.5
        assert _workers_end_within(2.0)


def test_a_trickled_body_ends_at_the_timeout_and_its_thread_ends():
    response = _http(200, b'{"metered": true' + b" " * 300 + b"}")
    with serve(response, at_once=response.index(b"\r\n\r\n") + 4, piece=1, gap=0.2) as url:
        assert _timed_out(url, 1.0) < 1.5
        assert _workers_end_within(2.0)


def test_a_stalled_name_lookup_ends_at_the_timeout(monkeypatch):
    def stalled(*args, **kwargs):  # the lookup, stubbed: no real DNS
        time.sleep(3)
        raise socket.gaierror(socket.EAI_AGAIN, "a stalled lookup, in a test")

    monkeypatch.setattr(socket, "getaddrinfo", stalled)
    assert _timed_out("https://check-in.invalid/functions/v1/license-check-in", 0.5) < 1.0


def test_an_answer_over_256_kb_is_refused():
    with serve(_http(200, b"x" * (256 * 1024 + 1))) as url, pytest.raises(OSError):
        cfmcp_meter._post(url, b"{}", 5.0)


def test_admit_falls_back_when_the_check_in_trickles_past_its_timeout(claimed, clock, monkeypatch):
    monkeypatch.setattr(cfmcp_meter, "TIMEOUT", 1.0)
    with serve(_http(200, b"{}"), piece=1, gap=0.2) as url:
        monkeypatch.setattr(cfmcp_identity, "VERIFY_ENDPOINT", url.rsplit("/", 1)[0] + "/verify-shard")
        started = time.monotonic()
        decision = cfmcp_meter.admit(DAM, WEBSITES, SITES[0], transport=cfmcp_meter._post)
        elapsed = time.monotonic() - started
    assert (decision.allowed, decision.reason, decision.source) == (True, "recorded", "local")
    assert elapsed < 1.6


def test_the_timeout_bounds_every_batch_of_a_check_in_together(claimed, clock, monkeypatch):
    monkeypatch.setattr(cfmcp_meter, "TIMEOUT", 1.0)
    big = cfmcp_meter.Terms("website", 60)
    for minute, site in enumerate(SITES[:55]):
        clock["at"] = T0 + datetime.timedelta(minutes=minute)
        cfmcp_meter.admit(DAM, big, site, transport=offline)
    fake = FakeCoreForged(allowance=60)

    def slow(url, body, timeout):
        time.sleep(1.1)  # the first batch takes the whole budget
        return fake(url, body, timeout)

    decision = cfmcp_meter.admit(DAM, big, SITES[55], transport=slow)
    assert (decision.reason, decision.source) == ("recorded", "local")  # its batch was never sent in time
    assert [len(call["cases"]) for call in fake.calls] == [50] and fake.calls[0]["timeout"] <= 1.0


def test_a_later_batch_gets_only_what_is_left_of_the_timeout(claimed, clock, monkeypatch):
    monkeypatch.setattr(cfmcp_meter, "TIMEOUT", 1.0)
    big = cfmcp_meter.Terms("website", 60)
    for minute, site in enumerate(SITES[:55]):
        clock["at"] = T0 + datetime.timedelta(minutes=minute)
        cfmcp_meter.admit(DAM, big, site, transport=offline)
    fake = FakeCoreForged(allowance=60)

    def slow(url, body, timeout):
        time.sleep(0.6)
        return fake(url, body, timeout)

    cfmcp_meter.admit(DAM, big, SITES[55], transport=slow)
    first, second = (call["timeout"] for call in fake.calls)
    assert first > 0.9 and second <= 0.45  # the second batch is given what the first left, never a fresh TIMEOUT


# --- LOW 2: a 404 is remembered until a 200 ---------------------------------------------------------------------

def test_after_a_404_new_cases_stop_until_a_check_in_gets_a_200(claimed, clock):
    fake = FakeCoreForged()
    for site in SITES[:2]:
        admit(site, fake)  # 2 of 5 used
    fake.script = [REFUSED]
    assert admit(SITES[2], fake).reason == "licence_refused"
    for failure in [(503, b'{"error":"check_in_unavailable"}'), (429, b'{"error":"too_many_attempts"}'),
                    TimeoutError("timed out"), OSError(101, "unreachable")]:
        fake.script = [failure]
        stopped = admit(SITES[3], fake)
        assert (stopped.allowed, stopped.reason, stopped.stop, stopped.message) \
            == (False, "licence_refused", "licence_refused", words("licence_refused")), failure
    assert admit(SITES[3], offline).reason == "licence_refused"
    assert admit(SITES[0], offline).reason == "known"  # a known case still passes
    assert cfmcp_meter.status(DAM, WEBSITES).local_count == 2  # nothing new was recorded
    started = admit(SITES[3], fake)  # CoreForged answers 200 again, and the refusal is over
    assert (started.allowed, started.reason, started.source) == (True, "recorded", "coreforged")
    assert admit(SITES[4], offline).reason == "recorded"


# --- LOW 3: note_coreforged and CoreForged's ids ----------------------------------------------------------------

def test_note_coreforged_never_erases_coreforgeds_ids_or_its_seq(claimed, clock):
    fake = FakeCoreForged()
    for site in SITES[:5]:
        admit(site, fake)
    forged = cfmcp_meter.case_id(DAM, "website", SITES[5])
    path = cfmcp_meter.ledger_path(DAM)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    (license_,) = data["licenses"].values()
    license_["cases"][forged] = {"first_seen": "2026-11-02T12:00:00+00:00", "synced": True}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    noted = cfmcp_meter.note_coreforged(DAM, count=1, allowance=50)
    assert (noted.stale, noted.allowance) == (True, 5)  # CoreForged's own ordered answer stays
    assert cfmcp_meter.status(DAM, WEBSITES).allowance == 5
    sixth = admit(SITES[5], fake)
    assert (sixth.allowed, sixth.reason) == (False, "over_allowance") and fake.calls[-1]["ask"] == forged


# --- LOW 4: every started case is in the ledger -----------------------------------------------------------------

def test_a_case_coreforged_lets_start_but_the_ledger_cant_record_says_try_again(claimed, clock, monkeypatch):
    fake = FakeCoreForged()
    admit(SITES[0], fake)
    monkeypatch.setattr(cfmcp_docked, "_LOCK_WAIT", 0.2)
    with cfmcp_docked._lock_beside(cfmcp_meter.ledger_path(DAM)):
        held = admit(SITES[1], fake)
    assert (held.allowed, held.reason, held.stop, held.message) == (False, "busy", "try_again", words("try_again"))
    again = admit(SITES[1], fake)  # the next try gets CoreForged's known, and the ledger records it
    assert (again.allowed, again.reason) == (True, "known")
    for site in SITES[2:5]:
        assert admit(site, offline).reason == "recorded"  # offline, new cases fill the allowance
    assert admit(SITES[1], offline).reason == "known"  # and the case that started never stops


def test_a_case_the_ledger_already_holds_starts_even_when_the_answer_cant_be_noted(claimed, clock, monkeypatch):
    fake = FakeCoreForged()
    admit(SITES[1], fake)
    admit(SITES[0], offline)  # recorded here, not yet synced
    monkeypatch.setattr(cfmcp_docked, "_LOCK_WAIT", 0.2)
    with cfmcp_docked._lock_beside(cfmcp_meter.ledger_path(DAM)):
        held = admit(SITES[0], fake)
    assert (held.allowed, held.reason, held.source) == (True, "known", "coreforged")


# --- LOW 5: an unreadable shard ---------------------------------------------------------------------------------

def test_an_unreadable_shard_has_its_own_stop_and_never_says_to_claim_again(clock, monkeypatch):
    def unreadable(write_back=True):
        raise RuntimeError("a newer KeyRing wrote the store")

    monkeypatch.setattr(cfmcp_identity, "load_all_identities", unreadable)
    stopped = admit(SITES[0], FakeCoreForged())
    assert (stopped.allowed, stopped.reason, stopped.stop) == (False, "shard_unreadable", "shard_unreadable")
    assert stopped.message == words("shard_unreadable") != words("unclaimed")
    assert "claim it" not in stopped.message.lower() and "isn't claimed" not in stopped.message
    assert cfmcp_meter.SUPPORT in stopped.message and "try again" not in stopped.message.lower()


# --- LOW 6: the extension's gate --------------------------------------------------------------------------------

def test_with_no_extension_link_the_stop_never_mentions_an_extension(monkeypatch):
    monkeypatch.setattr(cfmcp_meter, "EXTENSION_LINK", "")
    for kind in ("website", "ad_account"):
        said = words("over_allowance", kind)
        assert "extension" not in said.lower() and cfmcp_meter.SUPPORT in said and " at ." not in said


def test_with_the_link_set_the_extension_form_names_it(monkeypatch):
    monkeypatch.setattr(cfmcp_meter, "EXTENSION_LINK", "https://example.com/extension")
    assert "buy an extension at https://example.com/extension." in words("over_allowance")
    assert "buy an extension at https://example.com/extension." in words("over_allowance", "ad_account")
