# INTENT: code does SUPPORT = corporate@coreforged.com; check expects support@coreforged.com; spec says his rule 1 (corporate@coreforged.com, never support@coreforged.com), SW1-04
"""UPGRADEPATH-265 S-18: the mid-stream check, where case six of five halts (cfmcp_meter.admit).

Every product calls admit before work on a case begins. A known case passes, whatever the count: known means held by
CoreForged by its last answer, or, before CoreForged has answered, recorded on this computer. localhost passes
uncounted. A new case asks CoreForged first, in one check-in that carries the unsynced cases (50 to a batch), and
CoreForged's answer rules. Offline, or on a 503, a 429, a timeout or an answer that can't be read, this computer's
ledger decides within its allowance and the case syncs later. Answers are ordered by CoreForged's seq and keep its
at. Past 30 plus 14 days with no check-in, a new case waits for one. Each stop has its own words.

Every check-in here goes to a fake CoreForged, modelled on S-17's handler and record_license_cases; never the network.
"""
import datetime
import hashlib
import json
import logging
import os
import re

import pytest

from coreforged_mcp import cfmcp_docked, cfmcp_email_on_file, cfmcp_identity, cfmcp_meter

SHARD = hashlib.sha256(b"test shard s18").hexdigest()
EMAIL = "buyer@example.org"
DAM = "digital-analytics-manager"
WEBSITES = cfmcp_meter.Terms("website", 5)
SITES = [f"site{n}.test" for n in range(1, 61)]
T0 = datetime.datetime(2026, 11, 2, 12, 0, 0, tzinfo=datetime.timezone.utc)
URL = "https://ndklgfuimyfbtzdosfem.supabase.co/functions/v1/license-check-in"
DAY = datetime.timedelta(days=1)


def _iso(moment):
    return moment.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat()


class FakeCoreForged:
    """license-check-in held in memory, answering as S-17's handler and record_license_cases do: offline cases are
    taken oldest first up to twice the allowance and the rest refused, then the ask is known, recorded within the
    allowance, or over_allowance. ``script`` answers first: each item an exception to raise or a (status, body)."""

    def __init__(self, allowance=5, held=(), metered=True, at="2026-12-25T08:00:00+00:00"):
        self.allowance, self.metered, self.at = allowance, metered, at
        self.held = dict.fromkeys(held, "2026-11-01T00:00:00+00:00")
        self.seq, self.calls, self.script = 0, [], []

    def __call__(self, url, body, timeout):
        request = json.loads(body)
        self.calls.append({"url": url, "timeout": timeout, **request})
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, BaseException):
                raise step
            return step
        if (request["shard"], request["email"], request["product"]) != (SHARD, EMAIL, DAM):
            return 404, b'{"error":"check_in_refused"}'
        if not self.metered:
            return 200, json.dumps({"metered": False, "at": self.at}).encode()
        refused = []
        for case in sorted(request["cases"], key=lambda item: (item["first_seen"], item["id"])):
            if case["id"] in self.held:
                continue
            if len(self.held) < 2 * self.allowance:
                self.held[case["id"]] = case["first_seen"]
            else:
                refused.append(case["id"])
        ask, result = request.get("ask"), None
        if ask:
            if ask in self.held:
                result = "known"
            elif len(self.held) < self.allowance:
                self.held[ask], result = self.at, "recorded"
            else:
                result = "over_allowance"
        self.seq += 1
        answer = {"metered": True, "kind": "website", "count": len(self.held), "allowance": self.allowance,
                  "acknowledged": list(self.held), "ask": result, "seq": self.seq, "at": self.at}
        if refused:
            answer["refused"] = refused
        return 200, json.dumps(answer).encode()


def offline(url, body, timeout):
    raise OSError(101, "Network is unreachable")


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


def admit(site, transport, terms=WEBSITES):
    return cfmcp_meter.admit(DAM, terms, site, transport=transport)


def words(stop, kind="website"):
    return cfmcp_meter.stop_words(stop, kind)


def _answer(seq, allowance, acknowledged=(), ask="recorded", at="2026-12-25T08:00:00+00:00", **changes):
    body = {"metered": True, "kind": "website", "count": len(acknowledged), "allowance": allowance,
            "acknowledged": list(acknowledged), "ask": ask, "seq": seq, "at": at}
    body.update(changes)
    return 200, json.dumps({k: v for k, v in body.items() if v is not ...}).encode()


# --- S-18's four ------------------------------------------------------------------------------------------------

def test_case_six_of_five_halts(claimed, clock):
    fake = FakeCoreForged()
    assert [admit(site, fake).reason for site in SITES[:5]] == ["recorded"] * 5
    sixth = admit(SITES[5], fake)
    assert (sixth.allowed, sixth.reason, sixth.stop, sixth.source, sixth.count, sixth.allowance) \
        == (False, "over_allowance", "over_allowance", "coreforged", 5, 5)
    assert sixth.message == words("over_allowance")
    assert cfmcp_meter.status(DAM, WEBSITES).local_count == 5


def test_a_recorded_case_keeps_working_after_a_halt(claimed, clock):
    fake = FakeCoreForged()
    for site in SITES[:6]:
        admit(site, fake)
    calls = len(fake.calls)
    again = admit(SITES[0], fake)
    assert (again.allowed, again.reason, again.source) == (True, "known", "coreforged")
    assert len(fake.calls) == calls  # a known case needs no check-in


def test_a_wiped_ledger_with_coreforged_reachable_still_halts(claimed, clock):
    fake = FakeCoreForged()
    for site in SITES[:5]:
        admit(site, fake)
    folder = os.path.dirname(cfmcp_meter.ledger_path(DAM))
    for name in os.listdir(folder):
        if name.startswith("cfmcp_meter"):
            os.remove(os.path.join(folder, name))
    sixth = admit(SITES[5], fake)
    assert (sixth.allowed, sixth.reason, sixth.source) == (False, "over_allowance", "coreforged")
    assert admit(SITES[0], fake).reason == "known"  # CoreForged still holds it


def test_coreforged_unreachable_within_the_allowance_does_not_halt(claimed, clock):
    for site in SITES[:5]:
        decision = admit(site, offline)
        assert (decision.allowed, decision.reason, decision.source) == (True, "recorded", "local")
    sixth = admit(SITES[5], offline)
    assert (sixth.allowed, sixth.reason, sixth.stop, sixth.source) \
        == (False, "over_allowance", "over_allowance", "local")
    assert admit(SITES[0], offline).reason == "known"


def test_cases_recorded_offline_sync_at_the_next_check_in(claimed, clock):
    offline_ids = [admit(site, offline).case_id for site in SITES[:3]]
    fake = FakeCoreForged()
    fourth = admit(SITES[3], fake)
    assert (fourth.reason, fourth.source, fourth.count) == ("recorded", "coreforged", 4)
    (call,) = fake.calls
    assert [case["id"] for case in call["cases"]] == offline_ids and call["ask"] == fourth.case_id
    assert {case["first_seen"] for case in call["cases"]} == {_iso(T0)}
    assert cfmcp_meter.unsynced_cases(DAM) == []


# --- an extension, seq and at ------------------------------------------------------------------------------------

def test_an_extension_bought_since_the_last_answer_lets_case_six_in_at_once(claimed, clock):
    fake = FakeCoreForged()
    for site in SITES[:6]:
        admit(site, fake)  # the sixth halts
    fake.allowance = 10
    sixth = admit(SITES[5], fake)
    assert (sixth.allowed, sixth.reason, sixth.allowance) == (True, "recorded", 10)
    assert cfmcp_meter.status(DAM, WEBSITES).allowance == 10


def test_answers_are_ordered_by_seq_and_a_lower_seq_arriving_later_never_replaces_a_higher(claimed, clock):
    a, b, c = (cfmcp_meter.case_id(DAM, "website", site) for site in SITES[:3])
    fake = FakeCoreForged()
    fake.script = [_answer(7, 10, [a]), _answer(3, 5, [a, b]), _answer(7, 6, [a, b, c]), _answer(12, 15, [a, b, c])]
    assert admit(SITES[0], fake).reason == "recorded"
    assert cfmcp_meter.status(DAM, WEBSITES).allowance == 10
    later = admit(SITES[1], fake)  # an older answer: its ask rules this case, but the ledger keeps seq 7
    assert (later.allowed, later.reason) == (True, "recorded")
    assert cfmcp_meter.status(DAM, WEBSITES).allowance == 10
    assert cfmcp_meter.unsynced_cases(DAM) == []  # what it acknowledged is synced all the same
    assert admit(SITES[2], fake).reason == "recorded"  # an equal seq keeps the kept answer
    assert cfmcp_meter.status(DAM, WEBSITES).allowance == 10
    assert admit(SITES[3], fake).reason == "recorded"  # seq skips numbers: 12 outranks 7
    assert cfmcp_meter.status(DAM, WEBSITES).allowance == 15


def test_coreforgeds_at_is_kept_never_this_computers_clock(claimed, clock):
    fake = FakeCoreForged(at="2026-12-25T08:00:00+00:00")  # far ahead of this computer's clock, T0
    first = admit(SITES[0], fake)
    assert cfmcp_meter.status(DAM, WEBSITES).coreforged_at == "2026-12-25T08:00:00+00:00"
    with open(cfmcp_meter.ledger_path(DAM), encoding="utf-8") as f:
        (license_,) = json.load(f)["licenses"].values()
    assert license_["cases"][first.case_id]["first_seen"] == "2026-12-25T08:00:00+00:00"
    fake.at = "2020-01-01T00:00:00+00:00"  # dated long before the kept answer, but with the higher seq
    admit(SITES[1], fake)
    assert cfmcp_meter.status(DAM, WEBSITES).coreforged_at == "2020-01-01T00:00:00+00:00"


# --- after the sync ----------------------------------------------------------------------------------------------

def test_a_case_coreforged_refused_at_the_sync_stops_and_is_named(claimed, clock):
    fake = FakeCoreForged(held=[f"{n:064x}" for n in range(9)])  # nine cases from other machines
    offline_ids = []
    for minute, site in enumerate(SITES[:5]):
        clock["at"] = T0 + datetime.timedelta(minutes=minute)
        offline_ids.append(admit(site, offline).case_id)
    clock["at"] = T0 + datetime.timedelta(hours=1)
    sixth = admit(SITES[5], fake)  # the sync takes the oldest offline case, up to ten, and refuses four
    assert (sixth.allowed, sixth.reason, sixth.stop) == (False, "over_allowance", "over_allowance")
    assert sixth.stopped == tuple(offline_ids[1:])
    assert sixth.notice == words("stopped_at_sync")
    again = admit(SITES[2], fake)  # a refused case halts like a new one past the allowance
    assert (again.allowed, again.reason, again.stop) == (False, "over_allowance", "over_allowance")
    assert fake.calls[-1]["cases"] == []  # and isn't sent again as an offline case
    assert admit(SITES[0], fake).reason == "known"  # the case it took keeps working
    assert admit(SITES[3], offline).reason == "over_allowance"  # offline too, a refused case stays stopped


def test_a_local_known_case_coreforged_does_not_hold_is_treated_as_new(claimed, clock):
    fake = FakeCoreForged()
    for site in SITES[:5]:
        admit(site, fake)
    forged = cfmcp_meter.case_id(DAM, "website", SITES[5])  # an id the buyer computes with their own shard
    path = cfmcp_meter.ledger_path(DAM)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    (license_,) = data["licenses"].values()
    license_["cases"][forged] = {"first_seen": _iso(T0), "synced": True}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[5]).reason == "known"  # S-16's local view passes it
    sixth = admit(SITES[5], fake)
    assert (sixth.allowed, sixth.reason) == (False, "over_allowance")
    assert fake.calls[-1]["ask"] == forged
    assert admit(SITES[5], offline).reason == "over_allowance"


# --- the stops ---------------------------------------------------------------------------------------------------

def test_each_stop_has_its_own_words_and_none_uses_anothers():
    stops = ("over_allowance", "try_again", "overdue", "licence_refused", "stopped_at_sync", "unclaimed")
    said = {stop: words(stop) for stop in stops}
    assert len(set(said.values())) == len(stops)
    support = cfmcp_meter.SUPPORT
    assert support == "corporate@coreforged.com" and cfmcp_meter.EXTENSION_LINK == ""
    over, again, overdue, refused = (said[s] for s in ("over_allowance", "try_again", "overdue", "licence_refused"))
    assert support in over and "in use" in over and "try again" not in over.lower()
    assert "try again" in again.lower() and support not in again and "in use" not in again
    assert "extension" not in again.lower() and "connect" not in again.lower()
    assert "connect" in overdue.lower() and "try again" in overdue.lower() and "44 days" in overdue
    assert support not in overdue and "in use" not in overdue and "extension" not in overdue.lower()
    assert "recognize" in refused and support in refused and "try again" not in refused.lower()
    assert "in use" not in refused and "extension" not in refused.lower()
    assert "Google Ads accounts" in words("over_allowance", "ad_account") and "website" not in words(
        "over_allowance", "ad_account")


def test_with_an_extension_link_the_stop_offers_it_and_still_names_support_for_teams(monkeypatch):
    monkeypatch.setattr(cfmcp_meter, "EXTENSION_LINK", "https://example.com/extension")
    said = words("over_allowance")
    assert "https://example.com/extension" in said and cfmcp_meter.SUPPORT in said and "extension" in said


def test_a_busy_ledger_offline_says_try_again_never_the_extension(claimed, clock, monkeypatch):
    admit(SITES[0], offline)
    monkeypatch.setattr(cfmcp_docked, "_LOCK_WAIT", 0.2)
    with cfmcp_docked._lock_beside(cfmcp_meter.ledger_path(DAM)):
        new = admit(SITES[1], offline)
        known = admit(SITES[0], offline)
    assert (new.allowed, new.reason, new.stop, new.message) == (False, "busy", "try_again", words("try_again"))
    assert known.reason == "known"


def test_a_licence_coreforged_does_not_recognise_stops_a_new_case_and_a_known_one_passes(claimed, clock):
    fake = FakeCoreForged()
    admit(SITES[0], fake)
    fake.script = [(404, b'{"error":"check_in_refused"}')]
    new = admit(SITES[1], fake)
    assert (new.allowed, new.reason, new.stop, new.message) \
        == (False, "licence_refused", "licence_refused", words("licence_refused"))
    assert admit(SITES[0], fake).reason == "known"


def test_an_unclaimed_product_stops_with_its_own_words(claimed, clock):
    claimed.clear()
    stopped = admit(SITES[0], FakeCoreForged())
    assert (stopped.allowed, stopped.reason, stopped.stop, stopped.message) \
        == (False, "unclaimed", "unclaimed", words("unclaimed"))


# --- what CoreForged can't answer --------------------------------------------------------------------------------

FAILURES = [
    (429, b'{"error":"too_many_attempts"}'), (503, b'{"error":"check_in_unavailable"}'),
    (400, b'{"error":"invalid_cases"}'), (500, b"oops"), TimeoutError("timed out"), OSError(101, "unreachable"),
    ConnectionResetError(104, "reset"), (200, b"not json"), (200, b"[]"), (200, b'{"metered": true}'),
    _answer(0, 5), _answer("1", 5), _answer(True, 5), _answer(1, 5, ["not an id"]), _answer(1, 5, ask="maybe"),
    _answer(1, 5, ask=None), _answer(1, 5, at=...), _answer(1, 5, at="yesterday"), _answer(1, 5, kind="email"),
    _answer(1, -1), _answer(1, 5, metered=...), _answer(1, 5, refused="all"),
]


@pytest.mark.parametrize("failure", FAILURES)
def test_an_answer_coreforged_could_not_give_falls_back_to_this_computers_allowance(claimed, clock, failure):
    fake = FakeCoreForged()
    fake.script = [failure]
    decision = admit(SITES[0], fake)
    assert (decision.allowed, decision.reason, decision.source) == (True, "recorded", "local")
    assert cfmcp_meter.status(DAM, WEBSITES).coreforged_count is None  # nothing was noted
    assert cfmcp_meter.unsynced_cases(DAM) == [decision.case_id]  # it syncs later


def test_coreforged_saying_the_product_is_not_metered_passes_and_keeps_no_answer(claimed, clock):
    fake = FakeCoreForged(metered=False)  # its answer carries no seq
    decision = admit(SITES[0], fake)
    assert (decision.allowed, decision.reason, decision.source) == (True, "unmetered", "coreforged")
    assert cfmcp_meter.status(DAM, WEBSITES).coreforged_count is None


def test_coreforgeds_yes_waits_when_this_computers_ledger_is_busy(claimed, clock, monkeypatch):
    fake = FakeCoreForged()
    admit(SITES[0], fake)
    monkeypatch.setattr(cfmcp_docked, "_LOCK_WAIT", 0.2)
    with cfmcp_docked._lock_beside(cfmcp_meter.ledger_path(DAM)):
        decision = admit(SITES[1], fake)
    assert (decision.allowed, decision.reason, decision.stop, decision.source) \
        == (False, "busy", "try_again", "coreforged")
    assert admit(SITES[1], fake).reason == "known"


def test_without_an_email_on_file_there_is_no_check_in_and_this_computer_decides(claimed, clock, monkeypatch):
    monkeypatch.setattr(cfmcp_email_on_file, "load_email", lambda: None)
    fake = FakeCoreForged()
    decision = admit(SITES[0], fake)
    assert (decision.allowed, decision.reason, decision.source) == (True, "recorded", "local") and fake.calls == []


def test_localhost_and_an_unmetered_product_pass_without_a_check_in(claimed, clock):
    fake = FakeCoreForged()
    assert admit("http://localhost:3000/", fake).reason == "local"
    assert cfmcp_meter.admit(DAM, None, "anything", transport=fake).reason == "unmetered"
    assert fake.calls == []


# --- the 30-plus-14-day window -----------------------------------------------------------------------------------

def test_the_window_due_at_30_days_and_new_cases_wait_past_44(claimed, clock):
    fake = FakeCoreForged(at=_iso(T0))
    admit(SITES[0], fake)  # the last check-in, at CoreForged's T0
    tries = []

    def offline_counted(url, body, timeout):
        tries.append(json.loads(body))
        raise OSError(101, "Network is unreachable")

    clock["at"] = T0 + 30 * DAY - datetime.timedelta(seconds=1)
    assert admit(SITES[0], offline_counted).reason == "known" and tries == []  # not due: no check-in
    clock["at"] = T0 + 30 * DAY
    assert admit(SITES[0], offline_counted).reason == "known"  # due: tried, and the known case passes
    assert len(tries) == 1 and tries[0]["ask"] is None
    assert admit(SITES[0], offline_counted).reason == "known" and len(tries) == 1  # tried once, not at every call
    clock["at"] = T0 + 44 * DAY
    assert admit(SITES[1], offline).reason == "recorded"  # within the grace, this computer decides
    clock["at"] = T0 + 44 * DAY + datetime.timedelta(seconds=1)
    late = admit(SITES[2], offline)
    assert (late.allowed, late.reason, late.stop, late.message) == (False, "overdue", "overdue", words("overdue"))
    assert admit(SITES[0], offline).reason == "known" and admit(SITES[1], offline).reason == "known"
    fake.at = _iso(clock["at"])
    assert admit(SITES[2], fake).reason == "recorded"  # one check-in, and new cases start again
    assert admit(SITES[3], offline).reason == "recorded"


def test_with_no_check_in_ever_the_window_runs_from_the_first_case(claimed, clock):
    admit(SITES[0], offline)
    clock["at"] = T0 + 44 * DAY + datetime.timedelta(seconds=1)
    assert admit(SITES[1], offline).reason == "overdue"
    assert admit(SITES[0], offline).reason == "known"


# --- the contract, batches and the log ---------------------------------------------------------------------------

def test_the_check_in_carries_the_contract(claimed, clock):
    pending = admit(SITES[0], offline).case_id
    fake = FakeCoreForged()
    decision = admit(SITES[1], fake)
    (call,) = fake.calls
    assert call["url"] == URL and 0 < call["timeout"] <= 5
    assert (call["shard"], call["email"], call["product"], call["ask"]) == (SHARD, EMAIL, DAM, decision.case_id)
    assert call["cases"] == [{"id": pending, "first_seen": _iso(T0)}]
    assert set(call) == {"url", "timeout", "shard", "email", "product", "cases", "ask"}


def test_more_than_fifty_unsynced_cases_go_in_batches_of_fifty_oldest_first(claimed, clock):
    big, ids = cfmcp_meter.Terms("website", 60), []
    for minute, site in enumerate(SITES[:55]):
        clock["at"] = T0 + datetime.timedelta(minutes=minute)
        ids.append(cfmcp_meter.admit(DAM, big, site, transport=offline).case_id)
    fake = FakeCoreForged(allowance=60)
    clock["at"] = T0 + datetime.timedelta(hours=2)
    decision = cfmcp_meter.admit(DAM, big, SITES[55], transport=fake)
    assert decision.reason == "recorded"
    assert [len(call["cases"]) for call in fake.calls] == [50, 5]
    assert [call["ask"] for call in fake.calls] == [None, decision.case_id]
    assert [case["id"] for call in fake.calls for case in call["cases"]] == ids
    assert cfmcp_meter.unsynced_cases(DAM) == []


def test_unsynced_cases_with_their_first_seen_sit_beside_unsynced_cases(claimed, clock):
    ids = [admit(site, offline).case_id for site in SITES[:2]]
    assert cfmcp_meter.unsynced_with_first_seen(DAM) == [{"id": case, "first_seen": _iso(T0)} for case in ids]
    assert cfmcp_meter.unsynced_cases(DAM) == ids


def test_the_shard_the_email_and_the_cases_never_reach_a_log(claimed, clock, caplog):
    caplog.set_level(logging.DEBUG)
    fake = FakeCoreForged()
    decisions = [admit(site, fake) for site in SITES[:6]]
    fake.script = [(503, b"{}"), (200, b"garbage"), OSError(101, "unreachable"), (404, b"{}")]
    decisions += [admit(site, fake) for site in SITES[6:10]]
    assert any(record.name == "coreforged.meter" for record in caplog.records)
    for line in (record.getMessage() for record in caplog.records):
        assert SHARD not in line and EMAIL not in line and not re.search(r"site\d", line), line
        assert not [d.case_id for d in decisions if d.case_id and d.case_id in line], line
