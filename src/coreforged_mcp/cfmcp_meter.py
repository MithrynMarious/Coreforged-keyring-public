"""The license meter: one mechanism every paid product counts its cases through (UPGRADEPATH-265 S-16).

A product's plugin.json says what a case is and how many come with a license, in a "meter" block such as
``"meter": {"case": "website", "included": 5}``. The kinds are "website", a site's host name (DAM and EOM), and
"ad_account", a Google Ads customer id (Paid Media). A product without the block isn't metered: the KeyRing is free.
A block this gateway can't read is refused, and never taken for no block.

A case is known by its id, an HMAC-SHA256 keyed with the product's identity shard over a version label, the product's
slug, the kind and the case's key. One site has one id on every machine its license runs on, and another id under any
other license or product. The ledger, ~/.coreforged/cfmcp_meter_<slug>.json, holds ids and never a case. It keeps each
license's cases under a fingerprint of its shard, never the shard, so a claim with another shard counts on its own.
Each case keeps when it was first seen and whether CoreForged has it yet ("synced"), and each license keeps
CoreForged's last answer. Every write holds the OS lock beside the ledger and lands in one replace, so a reader never
sees half a file.

The allowance is the manifest's "included" until CoreForged has answered, then CoreForged's, and the count is the
larger of the ledger's cases and CoreForged's count. A known case always passes, even over the allowance: only a new
case past it is refused, and that case isn't written. An unreadable ledger is set aside under a new name and a fresh
one begins.

Nothing here talks to CoreForged: S-17's client calls note_coreforged with its answer. Nothing logged, and no error,
carries a case, a shard or an email. A case id may appear in a log line, shortened.
"""
import contextlib
import dataclasses
import datetime
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import stat
import tempfile
import unicodedata
import urllib.parse
from collections.abc import Iterable

from coreforged_mcp import cfmcp_docked, cfmcp_identity

log = logging.getLogger("coreforged.meter")

KINDS = ("website", "ad_account")
VERSION = 1  # the ledger's format
MAX_BYTES = 8 * 1024 * 1024  # a ledger larger than this isn't one this gateway wrote

# The derivation's labels. Changing one changes every case id, and CoreForged would then count each known case again.
_ID_LABEL = "coreforged meter case id v1"
_FINGERPRINT_LABEL = "coreforged meter license v1"
_SEPARATOR = "\x1f"  # no slug, kind or case key can hold it, so the fields can't run into each other
_SHORT = 12  # the characters of a case id a log line carries

_SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_AD_ACCOUNT = re.compile(r"[0-9]{10}")
_CASE_ID = re.compile(r"[0-9a-f]{64}")
_FINGERPRINT = re.compile(r"[0-9a-f]{32}")


class MeterError(ValueError):
    """A call the meter can't answer. ``code`` names what was wrong: bad_slug, bad_manifest, bad_meter_block,
    unknown_kind, bad_included, bad_terms, empty_case, bad_host, bad_ad_account, unclaimed, shard_unreadable,
    bad_answer, busy or unwritable. The message never carries the case, a shard or an email."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclasses.dataclass(frozen=True)
class Terms:
    """What a product meters: its kind of case and how many come with a license (its plugin.json's "meter" block).
    Terms made in code are held to the manifest's rules."""
    kind: str
    included: int

    def __post_init__(self):
        if not isinstance(self.kind, str) or self.kind not in KINDS:
            raise MeterError("unknown_kind", "a meter's case is one of " + ", ".join(KINDS))
        if not _whole(self.included) or self.included < 1:
            raise MeterError("bad_included", "a meter's included is a whole number of cases, 1 or more")


@dataclasses.dataclass(frozen=True)
class Decision:
    """The meter's answer about one case. ``reason`` is one of:

    - "known": the case is in the ledger already. It passes and is never counted again, over the allowance or not.
    - "fits" (check only): a new case the allowance has room for. Nothing was written.
    - "recorded" (record only): a new case that fit, now in the ledger.
    - "over_allowance": a new case past the allowance. It is refused and not written.
    - "unclaimed" or "shard_unreadable": the product has no shard here, so it has no allowance.
    - "busy" or "unwritable" (record only): a new case that fit but couldn't be recorded, because another program held
      the ledger or it couldn't be written. It waits; a known case still passes.
    - "unmetered": the product has no meter block, so every case passes.

    ``count`` is the count the decision used, after this call: the larger of the ledger's and CoreForged's.
    ``allowance`` is the allowance, and ``source`` where it came from: "manifest" until CoreForged has answered, then
    "coreforged". Both are None without a shard or a meter."""
    allowed: bool
    reason: str
    case_id: str | None = None
    recorded: bool = False
    count: int = 0
    allowance: int | None = None
    source: str | None = None

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class Status:
    """Where a product's license stands: whether it is metered and claimed (claimed is looked up for a metered product
    only), the count used, the allowance and its source, the ledger's own count, CoreForged's last count and when it
    answered, how many cases CoreForged doesn't have yet, and ``problem``: "unclaimed", "shard_unreadable", or why the
    ledger couldn't be read. An unreadable ledger counts as empty until a record or a noted answer sets it aside."""
    metered: bool
    claimed: bool
    count: int = 0
    allowance: int | None = None
    source: str | None = None
    local_count: int = 0
    coreforged_count: int | None = None
    coreforged_at: str | None = None
    unsynced: int = 0
    problem: str | None = None

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class Answer:
    """CoreForged's answer as the ledger keeps it (``at`` in UTC, to the second), and how many cases it marked synced."""
    count: int
    allowance: int
    at: str
    marked: int = 0

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


_UNMETERED = Decision(True, "unmetered")


# --- the manifest's block -----------------------------------------------------------------------------------------

def read_terms(manifest) -> Terms | None:
    """The meter a product's plugin.json declares, or None when it has no "meter" block, as the product isn't metered.
    Raises MeterError for a block this gateway can't read: an unknown kind, or an "included" that isn't a whole number
    of 1 or more. That is never taken for no block."""
    if not isinstance(manifest, dict):
        raise MeterError("bad_manifest", "a product's plugin.json is an object")
    if "meter" not in manifest:
        return None
    block = manifest["meter"]
    if not isinstance(block, dict):
        raise MeterError("bad_meter_block", 'a meter block is an object with "case" and "included"')
    return Terms(block.get("case"), block.get("included"))


# --- case keys ----------------------------------------------------------------------------------------------------

def case_key(kind: str, raw) -> str:
    """A raw case's key, by kind: a website's host name, or an ad account's customer id. Raises MeterError for an
    unknown kind, or for a case that isn't one of its kind."""
    normalise = _NORMALISERS.get(kind) if isinstance(kind, str) else None
    if normalise is None:
        raise MeterError("unknown_kind", "a case is one of " + ", ".join(KINDS))
    return normalise(raw)


def _website_key(raw) -> str:
    """A website's key, its host name. A bare domain or a URL is taken. The scheme, user info, port, path, query and
    one trailing dot are dropped, the name is lowercased and IDNA-encoded, and one leading "www." is folded when a
    domain stays behind it. A subdomain is a case of its own, and an IP address keys as its usual written form. The
    www. and subdomain rules are open to correction, and changing either changes the ids of the sites it touches."""
    if not isinstance(raw, str):
        raise MeterError("bad_host", "a website is given as text")
    text = raw.strip()
    if not text:
        raise MeterError("empty_case", "a website is a domain or a URL")
    if any(ch.isspace() or unicodedata.category(ch).startswith("C") for ch in text):
        raise MeterError("bad_host", "a website's address holds no spaces or control characters")
    try:
        parts = urllib.parse.urlsplit(text if _SCHEME.match(text) else "//" + text)
        host = parts.hostname or ""
        parts.port  # a port that isn't a number means the address isn't one
    except ValueError:
        raise MeterError("bad_host", "the address could not be read as a domain or a URL") from None
    if host.endswith("."):
        host = host[:-1]
    if not host:
        raise MeterError("bad_host", "the address names no host")
    with contextlib.suppress(ValueError):
        return ipaddress.ip_address(host).compressed
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise MeterError("bad_host", "the host name could not be IDNA-encoded") from None
    labels = host.split(".")
    if len(host) > 253 or not all(_HOST_LABEL.fullmatch(label) for label in labels):
        raise MeterError("bad_host", "a host name is labels of letters, digits and inner hyphens")
    if labels[0] == "www" and len(labels) > 2:
        return host[len("www."):]
    return host


def _ad_account_key(raw) -> str:
    """An ad account's key, its Google Ads customer id: exactly 10 digits once hyphens and spaces are gone."""
    text = raw.strip().replace("-", "").replace(" ", "") if isinstance(raw, str) else ""
    if not _AD_ACCOUNT.fullmatch(text):
        raise MeterError("bad_ad_account", "a Google Ads customer id is 10 digits, written as 3, 3 and 4")
    return text


_NORMALISERS = {"website": _website_key, "ad_account": _ad_account_key}


# --- case ids -----------------------------------------------------------------------------------------------------

def case_id(slug: str, kind: str, raw) -> str:
    """The case's id under the product's license: 64 hex characters that never hold the case. Raises MeterError for a
    bad slug, kind or case, and without a shard ("unclaimed", "shard_unreadable")."""
    slug = _checked(slug)
    key = case_key(kind, raw)
    shard, problem = _shard(slug)
    if problem:
        raise MeterError(problem, "the product has no shard here, so it has no allowance")
    return _case_id(shard, slug, kind, key)


def _case_id(shard: str, slug: str, kind: str, key: str) -> str:
    message = _SEPARATOR.join((_ID_LABEL, slug, kind, key)).encode("ascii")
    return hmac.new(shard.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _fingerprint(shard: str, slug: str) -> str:
    """The license's name in the ledger: keyed from the shard and never the shard, so a claim with another shard keeps
    a count of its own."""
    message = _SEPARATOR.join((_FINGERPRINT_LABEL, slug)).encode("ascii")
    return hmac.new(shard.encode("utf-8"), message, hashlib.sha256).hexdigest()[:32]


def _shard(slug: str) -> tuple[str | None, str | None]:
    """The product's shard by cfmcp_identity's reader, which merges identity.json with the KeyRing's per-product
    identity-shard-<slug> and here writes nothing back; or None and why: "unclaimed", or "shard_unreadable" when the
    reader can't answer (a store a newer KeyRing wrote, say). Its error is never repeated, as it can quote a file."""
    try:
        identities = cfmcp_identity.load_all_identities(write_back=False)
    except Exception:
        return None, "shard_unreadable"
    entry = identities.get(slug) if isinstance(identities, dict) else None
    shard = entry.get("shard") if isinstance(entry, dict) else None
    if not isinstance(shard, str) or not shard:
        return None, "unclaimed"
    return shard, None


# --- the meter ----------------------------------------------------------------------------------------------------

def ledger_path(slug: str) -> str:
    """~/.coreforged/cfmcp_meter_<slug>.json, worked out each time, as the home folder is read when it is used."""
    return cfmcp_docked._path(f"cfmcp_meter_{_checked(slug)}.json")


def check(slug: str, terms: Terms | None, raw) -> Decision:
    """Whether the case would pass: a known case always does, and a new one when the allowance has room. It reads the
    ledger without its lock, as every write lands in one replace, and writes nothing."""
    slug = _checked(slug)
    if _terms(terms) is None:
        return _UNMETERED
    key = case_key(terms.kind, raw)
    shard, problem = _shard(slug)
    if problem:
        return Decision(False, problem)
    return _read_decision(slug, _fingerprint(shard, slug), _case_id(shard, slug, terms.kind, key), terms)


def record(slug: str, terms: Terms | None, raw) -> Decision:
    """Check the case and, when it is new and fits, record it, in one step under the ledger's lock, so two records at
    once never both take the last place. A known case always passes and is never counted twice. A new case past the
    allowance is refused and not written. When the lock can't be had or the ledger can't be written, a known case
    still passes and a new one that would fit is refused ("busy", "unwritable"), as it couldn't be counted."""
    slug = _checked(slug)
    if _terms(terms) is None:
        return _UNMETERED
    key = case_key(terms.kind, raw)
    shard, problem = _shard(slug)
    if problem:
        return Decision(False, problem)
    fingerprint, case = _fingerprint(shard, slug), _case_id(shard, slug, terms.kind, key)
    path = ledger_path(slug)
    try:
        with _held(path):
            data = _load_or_set_aside(path, slug)
            license_ = _license(data, fingerprint)
            decision = _decide(license_, case, terms)
            if decision.reason != "fits":
                if decision.reason == "over_allowance":
                    log.info("the %s meter refused a new case, %s: %d of %d (%s)", slug, case[:_SHORT],
                             decision.count, decision.allowance, decision.source)
                return decision
            license_["cases"][case] = {"first_seen": _stamp(_now()), "synced": False}
            try:
                _write(path, data)
            except OSError:
                log.warning("the %s meter could not write its ledger, so a new case waits", slug)
                return dataclasses.replace(decision, allowed=False, reason="unwritable")
    except cfmcp_docked.DockedListRefused:
        return _held_up(slug, fingerprint, case, terms, "busy")
    except OSError:
        return _held_up(slug, fingerprint, case, terms, "unwritable")
    count, allowance, source = _measure(license_, terms)
    log.info("the %s meter recorded case %s: %d of %d (%s)", slug, case[:_SHORT], count, allowance, source)
    return Decision(True, "recorded", case, True, count, allowance, source)


def note_coreforged(slug: str, *, count: int, allowance: int, at: datetime.datetime | None = None,
                    synced: Iterable[str] = ()) -> Answer:
    """Keep CoreForged's answer for the product's license: its count, its allowance and when, now unless ``at`` (an
    aware time) is given. From then on CoreForged's allowance rules, and the count is the larger of the ledger's and
    CoreForged's. The cases in ``synced``, the ones CoreForged has acknowledged, are marked synced, and an id the
    ledger doesn't hold is skipped. S-17's client calls this; nothing here talks to CoreForged. Raises MeterError for a
    bad slug or answer, without a shard, or when the ledger is held ("busy") or can't be written ("unwritable")."""
    slug = _checked(slug)
    if not (_whole(count) and count >= 0 and _whole(allowance) and allowance >= 0):
        raise MeterError("bad_answer", "CoreForged's count and allowance are whole numbers, 0 or more")
    at = _now() if at is None else at
    if not isinstance(at, datetime.datetime) or at.utcoffset() is None:
        raise MeterError("bad_answer", "the time of CoreForged's answer carries its time zone")
    stamp = _stamp(at)
    acknowledged = {case for case in (synced or ()) if isinstance(case, str)}
    shard, problem = _shard(slug)
    if problem:
        raise MeterError(problem, "the product has no shard here, so there is no license to note an answer for")
    fingerprint, path = _fingerprint(shard, slug), ledger_path(slug)
    try:
        with _held(path):
            data = _load_or_set_aside(path, slug)
            license_ = _license(data, fingerprint)
            license_["coreforged"] = {"count": count, "allowance": allowance, "at": stamp}
            marked = 0
            for case, entry in license_["cases"].items():
                if case in acknowledged and not entry["synced"]:
                    entry["synced"] = True
                    marked += 1
            _write(path, data)
    except cfmcp_docked.DockedListRefused:
        raise MeterError("busy", "another program held the meter's ledger") from None
    except OSError:
        raise MeterError("unwritable", "the meter's ledger could not be written") from None
    log.info("the %s meter noted CoreForged's answer: %d of %d at %s, %d case(s) now synced", slug, count, allowance,
             stamp, marked)
    return Answer(count, allowance, stamp, marked)


def unsynced_cases(slug: str) -> list[str]:
    """The ids of the license's cases CoreForged doesn't have yet, in the order they were first seen, for S-17 and S-18
    to send. Raises MeterError for a bad slug or without a shard."""
    slug = _checked(slug)
    shard, problem = _shard(slug)
    if problem:
        raise MeterError(problem, "the product has no shard here, so it has no cases")
    data, _problem = _load(ledger_path(slug), slug)
    license_ = data["licenses"].get(_fingerprint(shard, slug)) if data else None
    return [case for case, entry in license_["cases"].items() if not entry["synced"]] if license_ else []


def status(slug: str, terms: Terms | None) -> Status:
    """Where the product's license stands (Status), read without the lock and writing nothing."""
    slug = _checked(slug)
    if _terms(terms) is None:
        return Status(metered=False, claimed=False)
    shard, problem = _shard(slug)
    if problem:
        return Status(metered=True, claimed=False, problem=problem)
    data, problem = _load(ledger_path(slug), slug)
    license_ = data["licenses"].get(_fingerprint(shard, slug)) if data else None
    count, allowance, source = _measure(license_, terms)
    cases = license_["cases"] if license_ else {}
    answer = license_.get("coreforged") if license_ else None
    return Status(True, True, count, allowance, source, len(cases), answer["count"] if answer else None,
                  answer["at"] if answer else None, sum(1 for entry in cases.values() if not entry["synced"]), problem)


# --- deciding -----------------------------------------------------------------------------------------------------

def _decide(license_: dict | None, case: str, terms: Terms) -> Decision:
    count, allowance, source = _measure(license_, terms)
    if license_ is not None and case in license_["cases"]:
        return Decision(True, "known", case, False, count, allowance, source)
    if count < allowance:
        return Decision(True, "fits", case, False, count, allowance, source)
    return Decision(False, "over_allowance", case, False, count, allowance, source)


def _measure(license_: dict | None, terms: Terms) -> tuple[int, int, str]:
    """The count used, the allowance, and where the allowance came from: the manifest's until CoreForged has answered,
    then CoreForged's, with the count the larger of the ledger's and CoreForged's (AC5). S-18 sends unsynced cases
    before it reads the count; this only keeps their flag."""
    local = len(license_["cases"]) if license_ else 0
    answer = license_.get("coreforged") if license_ else None
    if answer is None:
        return local, terms.included, "manifest"
    return max(local, answer["count"]), answer["allowance"], "coreforged"


def _read_decision(slug: str, fingerprint: str, case: str, terms: Terms) -> Decision:
    """The decision on the ledger as it is on disk, read without the lock. One that can't be read counts as empty."""
    data, _problem = _load(ledger_path(slug), slug)
    return _decide(data["licenses"].get(fingerprint) if data else None, case, terms)


def _held_up(slug: str, fingerprint: str, case: str, terms: Terms, why: str) -> Decision:
    """record's answer when the ledger couldn't be locked or written: a known case passes, and a new one past the
    allowance is refused as ever, both read without the lock. A new one that would fit waits, as ``why``."""
    decision = _read_decision(slug, fingerprint, case, terms)
    if decision.reason in ("known", "over_allowance"):
        return decision
    log.warning("the %s meter's ledger %s, so a new case waits", slug,
                "was held by another program" if why == "busy" else "could not be locked or written")
    return dataclasses.replace(decision, allowed=False, reason=why)


# --- the ledger ---------------------------------------------------------------------------------------------------

def _checked(slug) -> str:
    """``slug`` when it is safe in a file name: lowercase letters, digits and inner hyphens, 64 at most."""
    if not isinstance(slug, str) or not _SLUG.fullmatch(slug):
        raise MeterError("bad_slug", "a product's slug is lowercase letters, digits and inner hyphens, 64 at most")
    return slug


def _terms(terms) -> Terms | None:
    if terms is not None and not isinstance(terms, Terms):
        raise MeterError("bad_terms", "a product's meter terms come from read_terms")
    return terms


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _stamp(moment: datetime.datetime) -> str:
    return moment.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _fresh(slug: str) -> dict:
    return {"version": VERSION, "product": slug, "licenses": {}}


def _license(data: dict, fingerprint: str) -> dict:
    return data["licenses"].setdefault(fingerprint, {"cases": {}, "coreforged": None})


@contextlib.contextmanager
def _held(path: str):
    """The OS lock on the .lock file beside the ledger, cfmcp_docked's, which holds across processes and threads, with
    the folder made first. Raises cfmcp_docked.DockedListRefused when another holder keeps it past the wait, and
    OSError when the folder or the lock file can't be made. Don't nest it."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with cfmcp_docked._lock_beside(path):
        yield


def _load(path: str, slug: str) -> tuple[dict | None, str | None]:
    """The ledger at ``path`` and None when it is one this gateway wrote for ``slug``; None and None when there is
    none; None and why it can't be used otherwise. It opens without waiting, so a pipe in its place holds nothing up."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None, None
    except OSError:
        return None, "unopenable"
    try:
        with open(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None, "not_a_file"
            raw = f.read(MAX_BYTES + 1)
    except OSError:
        return None, "unopenable"
    if len(raw) > MAX_BYTES:
        return None, "too_big"
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):  # not JSON, or bytes that aren't text in any encoding JSON allows
        return None, "not_json"
    problem = _shape(data, slug)
    return (None, problem) if problem else (data, None)


def _shape(data, slug: str) -> str | None:
    """Why ``data`` isn't a ledger this gateway wrote for ``slug``, or None when it is one."""
    if not isinstance(data, dict):
        return "not_a_ledger"
    version = data.get("version")
    if not _whole(version):
        return "not_version"
    if version > VERSION:
        return "newer"
    if version != VERSION:
        return "not_version"
    if data.get("product") != slug:
        return "other_product"
    licenses = data.get("licenses")
    if not isinstance(licenses, dict):
        return "not_a_ledger"
    for fingerprint, license_ in licenses.items():
        if not (_FINGERPRINT.fullmatch(fingerprint) and isinstance(license_, dict)
                and isinstance(license_.get("cases"), dict) and _an_answer(license_.get("coreforged"))):
            return "not_a_ledger"
        for case, entry in license_["cases"].items():
            if not (_CASE_ID.fullmatch(case) and isinstance(entry, dict) and isinstance(entry.get("first_seen"), str)
                    and isinstance(entry.get("synced"), bool)):
                return "not_a_ledger"
    return None


def _an_answer(answer) -> bool:
    """None, as CoreForged hasn't answered, or an answer as note_coreforged keeps it."""
    return answer is None or (isinstance(answer, dict) and _whole(answer.get("count")) and answer["count"] >= 0
                              and _whole(answer.get("allowance")) and answer["allowance"] >= 0
                              and isinstance(answer.get("at"), str))


def _load_or_set_aside(path: str, slug: str) -> dict:
    """The ledger for a writer, under the lock: the one on disk, or a fresh one when there is none or it can't be read.
    One that can't be read is set aside first, under a new name beside it, with one line logged: a damaged file never
    crashes the meter and never locks the buyer out."""
    data, problem = _load(path, slug)
    if problem:
        _set_aside(path, slug, problem)
    return data if data is not None else _fresh(slug)


def _set_aside(path: str, slug: str, problem: str) -> None:
    aside = f"{path}.unreadable-{_now().strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"
    try:
        cfmcp_docked._replace(path, aside)
    except OSError:
        log.warning("the %s meter's ledger could not be read (%s) or set aside, so a fresh one replaces it", slug,
                    problem)
        return
    log.warning("the %s meter's ledger could not be read (%s), so it was set aside as %s and a fresh one begins", slug,
                problem, os.path.basename(aside))


def _write(path: str, data: dict) -> None:
    """The ledger through a temporary file of its own in the same folder and one replace (cfmcp_docked's, which retries
    briefly on Windows), so a failure leaves the earlier file as it was and no temporary file behind. mkstemp makes the
    file 0o600 on POSIX and the replace keeps that mode; on Windows the profile folder's access list applies."""
    fd, temporary = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps(data, indent=1).encode("ascii"))
            f.flush()
            os.fsync(f.fileno())
        cfmcp_docked._replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporary)
        raise
