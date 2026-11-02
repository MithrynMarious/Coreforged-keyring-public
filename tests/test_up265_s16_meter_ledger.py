"""UPGRADEPATH-265 S-16: the license meter's ledger, ~/.coreforged/cfmcp_meter_<slug>.json (cfmcp_meter).

record checks and records in one step under the ledger's lock: a new case that fits is written once, a known case
always passes and is never counted twice, and a new case past the allowance is refused and not written (S-18 AC2: a
halt stops only the new case). check reads and writes nothing. The ledger holds case ids under a fingerprint of the
shard, never a case or the shard (AC3, AC4). The manifest's allowance rules until CoreForged's answer is noted; then
CoreForged's does, and the count is the larger of the two (AC5). An unreadable ledger is set aside and a fresh one
begins, with one line logged. Nothing logged carries a case, a shard or an email.
"""
import datetime
import hashlib
import hmac
import json
import logging
import os
import stat
import threading

import pytest

from coreforged_mcp import cfmcp_docked, cfmcp_identity, cfmcp_meter
from coreforged_mcp.cfmcp_meter import MeterError

SHARD_A = hashlib.sha256(b"test shard a").hexdigest()
SHARD_B = hashlib.sha256(b"test shard b").hexdigest()
EMAIL = "buyer@example.org"
DAM = "digital-analytics-manager"
WEBSITES = cfmcp_meter.Terms("website", 5)
SITES = ["alpha.example.com", "bravo.example.com", "charlie.example.com", "delta.example.com", "echo.example.com",
         "foxtrot.example.com", "golf.example.com"]
SITE_WORDS = ["example", "alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "bcher", "xn--"]


@pytest.fixture
def claimed(monkeypatch):
    """The product's shard as cfmcp_identity's reader gives it, beside the buyer's email, which the meter never uses or
    logs. A test changes the dict to claim another shard or to unclaim."""
    shards = {DAM: SHARD_A}
    monkeypatch.setattr(cfmcp_identity, "load_all_identities", lambda write_back=True: {
        slug: {"shard": shard, "email": EMAIL, "email_masked": "b***r@example.org"} for slug, shard in shards.items()})
    return shards


def _folder():
    return os.path.join(os.path.expanduser("~"), ".coreforged")


def _meter_files():
    folder = _folder()
    return sorted(n for n in os.listdir(folder) if n.startswith("cfmcp_meter")) if os.path.isdir(folder) else []


def _ledger_bytes():
    with open(cfmcp_meter.ledger_path(DAM), "rb") as f:
        return f.read()


def _ledger():
    return json.loads(_ledger_bytes())


def _record_all(sites):
    return [cfmcp_meter.record(DAM, WEBSITES, site) for site in sites]


def test_the_ledger_is_named_with_the_prefix_under_the_home_folder(claimed):
    assert cfmcp_meter.ledger_path(DAM) == os.path.join(_folder(), "cfmcp_meter_digital-analytics-manager.json")
    cfmcp_meter.record(DAM, WEBSITES, "example.com")
    assert _meter_files() == ["cfmcp_meter_digital-analytics-manager.json",
                              "cfmcp_meter_digital-analytics-manager.json.bak",
                              "cfmcp_meter_digital-analytics-manager.json.lock"]  # and no temporary file left behind


def test_a_new_case_is_recorded_once_and_a_repeat_in_another_spelling_is_not_counted(claimed):
    first = cfmcp_meter.record(DAM, WEBSITES, "https://www.Example.com/a?b")
    assert (first.allowed, first.reason, first.recorded, first.count, first.allowance, first.source) \
        == (True, "recorded", True, 1, 5, "manifest")
    again = cfmcp_meter.record(DAM, WEBSITES, "example.com")
    assert (again.allowed, again.reason, again.recorded, again.count) == (True, "known", False, 1)
    assert again.case_id == first.case_id
    (license_,) = _ledger()["licenses"].values()
    assert list(license_["cases"]) == [first.case_id]
    assert cfmcp_meter.status(DAM, WEBSITES).count == 1


def test_the_ledger_holds_ids_never_the_site_the_shard_or_the_email(claimed):
    decisions = _record_all(["https://www.Example.com/a?b", "https://bücher.de/", *SITES[:2]])
    data = _ledger()
    assert data["version"] == 1 and data["product"] == DAM and set(data) == {"version", "product", "licenses"}
    ((fingerprint, license_),) = data["licenses"].items()
    assert len(fingerprint) == 32 and set(fingerprint) <= set("0123456789abcdef") and fingerprint not in SHARD_A
    assert set(license_) == {"cases", "coreforged"} and license_["coreforged"] is None
    assert list(license_["cases"]) == [d.case_id for d in decisions]
    for record in license_["cases"].values():
        assert set(record) == {"first_seen", "synced"} and record["synced"] is False
        assert datetime.datetime.fromisoformat(record["first_seen"]).utcoffset() == datetime.timedelta(0)
    for name in _meter_files():
        with open(os.path.join(_folder(), name), "rb") as f:
            raw = f.read().lower()
        assert not [word for word in SITE_WORDS if word.encode() in raw], name
        assert not any(SHARD_A[i:i + 16].encode() in raw for i in range(len(SHARD_A) - 15)), name
        assert EMAIL.encode() not in raw and b"b***r" not in raw, name


def test_case_six_of_five_is_refused_and_not_written_and_a_known_case_still_passes(claimed):
    assert [d.reason for d in _record_all(SITES[:5])] == ["recorded"] * 5
    before = _ledger_bytes()
    sixth = cfmcp_meter.record(DAM, WEBSITES, SITES[5])
    assert (sixth.allowed, sixth.reason, sixth.recorded, sixth.count, sixth.allowance) \
        == (False, "over_allowance", False, 5, 5)
    assert _ledger_bytes() == before
    known = cfmcp_meter.record(DAM, WEBSITES, "https://" + SITES[0] + "/again")
    assert (known.allowed, known.reason, known.recorded) == (True, "known", False)
    assert _ledger_bytes() == before
    assert cfmcp_meter.check(DAM, WEBSITES, SITES[5]).reason == "over_allowance"
    assert cfmcp_meter.check(DAM, WEBSITES, SITES[1]).reason == "known"


def test_a_known_case_passes_even_when_the_count_is_over_coreforgeds_allowance(claimed):
    _record_all(SITES[:3])
    cfmcp_meter.note_coreforged(DAM, count=3, allowance=2)
    new = cfmcp_meter.record(DAM, WEBSITES, SITES[3])
    assert (new.allowed, new.reason, new.count, new.allowance, new.source) \
        == (False, "over_allowance", 3, 2, "coreforged")
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[2]).reason == "known"


def test_check_reads_and_writes_nothing(claimed):
    fits = cfmcp_meter.check(DAM, WEBSITES, SITES[0])
    assert (fits.allowed, fits.reason, fits.recorded, fits.count, fits.allowance) == (True, "fits", False, 0, 5)
    assert fits.case_id == cfmcp_meter.case_id(DAM, "website", SITES[0])
    assert _meter_files() == []
    cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    before = _ledger_bytes()
    assert cfmcp_meter.check(DAM, WEBSITES, SITES[1]).reason == "fits"
    assert _ledger_bytes() == before and cfmcp_meter.status(DAM, WEBSITES).count == 1


def test_two_concurrent_records_at_four_of_five_exactly_one_wins(claimed, monkeypatch):
    _record_all(SITES[:4])
    load = cfmcp_meter._load

    def slow_load(*args, **kwargs):  # widen the window between reading the count and writing the case
        found = load(*args, **kwargs)
        threading.Event().wait(0.3)
        return found

    monkeypatch.setattr(cfmcp_meter, "_load", slow_load)
    start, results = threading.Barrier(2), {}

    def race(site):
        start.wait()
        results[site] = cfmcp_meter.record(DAM, WEBSITES, site)

    threads = [threading.Thread(target=race, args=(site,)) for site in SITES[4:6]]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(d.reason for d in results.values()) == ["over_allowance", "recorded"]
    (license_,) = _ledger()["licenses"].values()
    assert len(license_["cases"]) == 5


def test_the_manifests_allowance_rules_until_coreforged_answers_then_coreforgeds_and_the_larger_count(claimed):
    _record_all(SITES[:3])
    status = cfmcp_meter.status(DAM, WEBSITES)
    assert (status.count, status.allowance, status.source, status.local_count, status.coreforged_count) \
        == (3, 5, "manifest", 3, None)
    cfmcp_meter.note_coreforged(DAM, count=2, allowance=8)
    status = cfmcp_meter.status(DAM, WEBSITES)
    assert (status.count, status.allowance, status.source, status.local_count, status.coreforged_count) \
        == (3, 8, "coreforged", 3, 2)
    cfmcp_meter.note_coreforged(DAM, count=7, allowance=8)
    assert (cfmcp_meter.status(DAM, WEBSITES).count, cfmcp_meter.status(DAM, WEBSITES).allowance) == (7, 8)
    fits = cfmcp_meter.record(DAM, WEBSITES, SITES[3])
    assert (fits.reason, fits.count, fits.allowance, fits.source) == ("recorded", 7, 8, "coreforged")
    cfmcp_meter.note_coreforged(DAM, count=8, allowance=8)
    full = cfmcp_meter.record(DAM, WEBSITES, SITES[4])  # four here, under the manifest's five, but CoreForged counts 8
    assert (full.allowed, full.reason, full.count, full.allowance) == (False, "over_allowance", 8, 8)


def test_coreforgeds_answer_is_kept_with_its_time_and_marks_the_cases_it_acknowledged_as_synced(claimed):
    decisions = _record_all(SITES[:3])
    assert cfmcp_meter.unsynced_cases(DAM) == [d.case_id for d in decisions]
    at = datetime.datetime(2026, 11, 2, 12, 0, 0, tzinfo=datetime.timezone.utc)
    answer = cfmcp_meter.note_coreforged(DAM, count=2, allowance=5, at=at,
                                         synced=[decisions[0].case_id, decisions[1].case_id, "f" * 64])
    assert (answer.count, answer.allowance, answer.at, answer.marked) == (2, 5, "2026-11-02T12:00:00+00:00", 2)
    assert cfmcp_meter.unsynced_cases(DAM) == [decisions[2].case_id]
    (license_,) = _ledger()["licenses"].values()
    assert license_["coreforged"] == {"count": 2, "allowance": 5, "at": "2026-11-02T12:00:00+00:00"}
    assert [r["synced"] for r in license_["cases"].values()] == [True, True, False]
    status = cfmcp_meter.status(DAM, WEBSITES)
    assert (status.unsynced, status.coreforged_at) == (1, "2026-11-02T12:00:00+00:00")


@pytest.mark.parametrize("answer", [dict(count=-1, allowance=5), dict(count=1, allowance=-1),
                                    dict(count=True, allowance=5), dict(count=1, allowance="5"),
                                    dict(count=1.0, allowance=5),
                                    dict(count=1, allowance=5, at=datetime.datetime(2026, 11, 2, 12, 0))])
def test_an_answer_that_isnt_one_is_refused_and_nothing_is_written(claimed, answer):
    with pytest.raises(MeterError) as refused:
        cfmcp_meter.note_coreforged(DAM, **answer)
    assert refused.value.code == "bad_answer"
    assert _meter_files() == []


def test_a_new_shard_starts_its_own_count_and_the_old_ones_cases_stay_its_own(claimed):
    first = _record_all(SITES[:5])
    claimed[DAM] = SHARD_B
    status = cfmcp_meter.status(DAM, WEBSITES)
    assert (status.count, status.allowance, status.source) == (0, 5, "manifest")
    again = cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    assert (again.reason, again.count) == ("recorded", 1) and again.case_id != first[0].case_id
    assert len(_ledger()["licenses"]) == 2
    raw = _ledger_bytes()
    assert SHARD_A.encode() not in raw and SHARD_B.encode() not in raw
    claimed[DAM] = SHARD_A
    assert cfmcp_meter.status(DAM, WEBSITES).count == 5


def test_an_unclaimed_product_has_no_allowance_and_nothing_is_written(claimed):
    claimed.clear()
    for decision in (cfmcp_meter.check(DAM, WEBSITES, SITES[0]), cfmcp_meter.record(DAM, WEBSITES, SITES[0])):
        assert (decision.allowed, decision.reason, decision.recorded, decision.allowance) \
            == (False, "unclaimed", False, None)
    status = cfmcp_meter.status(DAM, WEBSITES)
    assert (status.metered, status.claimed, status.allowance, status.problem) == (True, False, None, "unclaimed")
    for call in (lambda: cfmcp_meter.note_coreforged(DAM, count=0, allowance=5),
                 lambda: cfmcp_meter.unsynced_cases(DAM)):
        with pytest.raises(MeterError) as refused:
            call()
        assert refused.value.code == "unclaimed"
    assert _meter_files() == []


def test_a_store_that_cant_be_read_gives_no_shard_and_the_meter_refuses(monkeypatch):
    def unreadable(write_back=True):
        raise RuntimeError("a newer KeyRing wrote the store")

    monkeypatch.setattr(cfmcp_identity, "load_all_identities", unreadable)
    decision = cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    assert (decision.allowed, decision.reason) == (False, "shard_unreadable")
    assert _meter_files() == []


def test_an_unmetered_product_passes_and_nothing_is_written(claimed):
    for decision in (cfmcp_meter.record(DAM, None, "anything"), cfmcp_meter.check(DAM, None, "anything")):
        assert (decision.allowed, decision.reason, decision.recorded) == (True, "unmetered", False)
    assert cfmcp_meter.status(DAM, None).metered is False
    assert _meter_files() == []


@pytest.mark.parametrize("content, problem", [
    (b"{not json", "not_json"),
    (b"\xff\xfe\x00garbage", "not_json"),
    (b"[]", "not_a_ledger"),
    (json.dumps({"version": 99, "product": DAM, "licenses": {}}).encode(), "newer"),
    (json.dumps({"version": "1", "product": DAM, "licenses": {}}).encode(), "not_version"),
    (json.dumps({"version": 1, "product": "engine-optimization-manager", "licenses": {}}).encode(), "other_product"),
    (json.dumps({"version": 1, "product": DAM, "licenses": {"ab" * 16: {"cases": {"x": {}}, "coreforged": None}}})
     .encode(), "not_a_ledger"),
])
def test_an_unreadable_ledger_is_set_aside_and_a_fresh_one_begins(claimed, caplog, content, problem):
    os.makedirs(_folder(), exist_ok=True)
    path = cfmcp_meter.ledger_path(DAM)
    with open(path, "wb") as f:
        f.write(content)
    assert cfmcp_meter.status(DAM, WEBSITES).problem == problem  # a reader leaves it where it is
    assert cfmcp_meter.check(DAM, WEBSITES, SITES[0]).reason == "fits"
    with open(path, "rb") as f:
        assert f.read() == content
    caplog.set_level(logging.INFO, logger="coreforged")
    decision = cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    assert (decision.allowed, decision.reason, decision.count) == (True, "recorded", 1)
    aside = [n for n in _meter_files() if n.startswith("cfmcp_meter_digital-analytics-manager.json.unreadable-")]
    assert len(aside) == 1
    with open(os.path.join(_folder(), aside[0]), "rb") as f:
        assert f.read() == content
    (license_,) = _ledger()["licenses"].values()
    assert list(license_["cases"]) == [decision.case_id]
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and problem in warnings[0].getMessage()
    assert cfmcp_meter.status(DAM, WEBSITES).problem is None


def test_a_ledger_held_by_another_program_still_passes_a_known_case_and_a_new_one_waits(claimed, monkeypatch):
    cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    monkeypatch.setattr(cfmcp_docked, "_LOCK_WAIT", 0.2)
    with cfmcp_docked._lock_beside(cfmcp_meter.ledger_path(DAM)):
        new = cfmcp_meter.record(DAM, WEBSITES, SITES[1])
        known = cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    assert (new.allowed, new.reason, new.recorded) == (False, "busy", False)
    assert (known.allowed, known.reason) == (True, "known")
    with pytest.raises(MeterError) as refused, cfmcp_docked._lock_beside(cfmcp_meter.ledger_path(DAM)):
        cfmcp_meter.note_coreforged(DAM, count=1, allowance=5)
    assert refused.value.code == "busy"


def test_a_ledger_that_cant_be_written_refuses_the_new_case_and_still_passes_a_known_one(claimed, monkeypatch):
    cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    before = _ledger_bytes()

    def full_disk(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cfmcp_meter, "_write", full_disk)
    new = cfmcp_meter.record(DAM, WEBSITES, SITES[1])
    assert (new.allowed, new.reason, new.recorded) == (False, "unwritable", False)
    assert cfmcp_meter.record(DAM, WEBSITES, SITES[0]).reason == "known"
    assert _ledger_bytes() == before


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes; on Windows the profile folder's access list applies")
def test_the_ledger_is_owner_only_on_posix(claimed):
    cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    cfmcp_meter.note_coreforged(DAM, count=1, allowance=5)
    assert stat.S_IMODE(os.stat(cfmcp_meter.ledger_path(DAM)).st_mode) == 0o600


def test_the_shard_comes_from_cfmcp_identitys_reader_and_nothing_is_written_back(monkeypatch, tmp_path):
    where = tmp_path / "identity"
    where.mkdir()
    identity_file = where / "identity.json"
    identity_file.write_text(json.dumps({"products": {DAM: {"shard": SHARD_A, "email_masked": "b***r@example.org"}}}),
                             encoding="utf-8")
    monkeypatch.setattr(cfmcp_identity, "IDENTITY_FILE", str(identity_file))
    monkeypatch.setattr(cfmcp_identity, "KEYRING_SECRETS_PATH", str(where / "no-store" / ".secrets.json"))
    before = identity_file.read_bytes()
    decision = cfmcp_meter.record(DAM, WEBSITES, "https://www.example.com/")
    message = "\x1f".join(("coreforged meter case id v1", DAM, "website", "example.com")).encode("ascii")
    assert decision.reason == "recorded"
    assert decision.case_id == hmac.new(SHARD_A.encode("utf-8"), message, hashlib.sha256).hexdigest()
    assert identity_file.read_bytes() == before


def test_nothing_logged_carries_a_case_a_shard_or_an_email(claimed, caplog):
    caplog.set_level(logging.DEBUG)
    decisions = [cfmcp_meter.record(DAM, WEBSITES, "https://" + site + "/client") for site in SITES[:6]]
    assert decisions[-1].reason == "over_allowance"
    cfmcp_meter.check(DAM, WEBSITES, SITES[6])
    cfmcp_meter.status(DAM, WEBSITES)
    cfmcp_meter.note_coreforged(DAM, count=5, allowance=5, synced=cfmcp_meter.unsynced_cases(DAM))
    with open(cfmcp_meter.ledger_path(DAM), "wb") as f:
        f.write(b"{broken")
    cfmcp_meter.record(DAM, WEBSITES, SITES[0])
    refusals = []
    for terms, raw in ((WEBSITES, "https://exa mple.com/secret-client"), (WEBSITES, "secret-client..com"),
                       (cfmcp_meter.Terms("ad_account", 5), "123-456-78901")):
        with pytest.raises(MeterError) as refused:
            cfmcp_meter.record(DAM, terms, raw)
        refusals.append(str(refused.value))
    assert not [text for text in refusals if "secret" in text or "78901" in text or "mple" in text]
    assert any(r.name == "coreforged.meter" for r in caplog.records)
    for line in [r.getMessage() for r in caplog.records]:
        assert not [word for word in SITE_WORDS if word in line.lower()], line
        assert SHARD_A not in line and EMAIL not in line and "b***r" not in line, line
        assert not [d.case_id for d in decisions if d.case_id in line], line
