"""The license meter: one mechanism every paid product counts its cases through.

A product's plugin.json says what a case is and how many come with a license, in a "meter" block such as
``"meter": {"case": "website", "included": 5}``. The kinds are "website", a site's host name (DAM and EOM), and
"ad_account", a Google Ads customer id (Paid Media). A product without the block isn't metered: the KeyRing is free.
A block this gateway can't read is refused, and never taken for no block.

A case is known by its id, an HMAC-SHA256 keyed with the product's identity shard over a version label, the product's
slug, the kind and the case's key. One site has one id on every machine its license runs on, and another id under any
other license or product. A website is read the way a browser reads it, and an address a browser could read another
way is refused rather than guessed. localhost, names under .localhost, and the loopback and unspecified addresses are
not cases: they pass for every product without being counted or recorded. Every other address is a case.

The ledger, ~/.coreforged/cfmcp_meter_<slug>.json, holds ids and never a case. It keeps each license's cases under a
fingerprint of its shard, never the shard, so a claim with another shard counts on its own. Each case keeps when it
was first seen and whether CoreForged has it yet ("synced"), and each license keeps CoreForged's newest answer; one
dated more than five minutes ahead of this machine's clock gives way to the next. Every write holds the OS lock
beside the ledger, goes through one fixed temporary name and lands in one replace; the same content is then kept
beside it as its last good copy, <ledger>.bak. When the copy can't be written, the ledger is put back as it was and
the new case refused, so the copy never leads the ledger and never silently trails it. A ledger that can't be opened
just now refuses a new case as "busy" and is left alone. One that reads but doesn't parse is set aside under a new
name and its last good copy restored. If it can't be set aside, nothing is changed and the new case is refused.

The allowance is the manifest's "included" until CoreForged has answered, then CoreForged's, and the count is the
larger of the ledger's cases and CoreForged's count. A known case always passes, even over the allowance: only a new
case past it is refused, and that case isn't written.

Nothing here talks to CoreForged: the check-in client calls note_coreforged with its answer. Nothing logged, and no error,
carries a case, a shard or an email. A case id may appear in a log line, shortened.
"""
import contextlib
import contextvars
import dataclasses
import datetime
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import ssl
import stat
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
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
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):")
_PORT_NEXT = re.compile(r"[0-9]+(?:[/?#]|\Z)")
_SPECIAL_SCHEMES = frozenset({"http", "https", "ws", "wss", "ftp", "file"})  # a browser reads these without //
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_AD_ACCOUNT = re.compile(r"[0-9]{10}")
_CASE_ID = re.compile(r"[0-9a-f]{64}")
_FINGERPRINT = re.compile(r"[0-9a-f]{32}")
_UNOPENABLE = "unopenable"  # the one read problem that may clear by itself: the file is there but can't be opened now
_SKEW = datetime.timedelta(minutes=5)  # how far ahead of this machine's clock a kept answer may be dated and still rank
_HELD_UP = {"busy": "was held by another program or couldn't be opened just now",
            "unwritable": "could not be locked, set aside or written"}


class MeterError(ValueError):
    """A call the meter can't answer. ``code`` names what was wrong: bad_slug, bad_manifest, bad_meter_block,
    unknown_kind, bad_included, bad_terms, empty_case, bad_host, bad_ad_account, unclaimed, shard_unreadable,
    bad_answer, busy or unwritable. Neither the message nor the args carry the case, a shard or an email, and a
    MeterError about a case never chains the parser's own error."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


class _Refused(Exception):
    """A case the parser refused. It becomes a MeterError outside any handler, so nothing chains to it."""

    def __init__(self, code: str, detail: str):
        super().__init__(code)
        self.code, self.detail = code, detail


class _Busy(Exception):
    """The ledger, or its last good copy, is there but can't be opened just now. Nothing was changed."""


class _Unwritable(Exception):
    """A damaged ledger, or a damaged copy, couldn't be set aside. Nothing was written over it."""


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
    - "local": localhost by any name. It passes for every product and is neither counted nor recorded.
    - "unclaimed" or "shard_unreadable": the product has no shard here, so it has no allowance.
    - "busy": a new case that would fit, while another program holds the ledger or it can't be opened just now. Try
      again; a known case still passes.
    - "unwritable" (record only): a new case that would fit, but the ledger couldn't be locked, set aside or written.
      A known case still passes.
    - "unmetered": the product has no meter block, so every case passes.

    ``count`` is the count the decision used, after this call: the larger of the ledger's and CoreForged's.
    ``allowance`` is the allowance, and ``source`` where it came from: "manifest" until CoreForged has answered, then
    "coreforged". Both are None without a shard or a meter, and for a local case."""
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
    ledger itself couldn't be used ("unopenable" while it can't be opened just now). The counts then come from its last
    good copy, or are empty without one."""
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
    """CoreForged's answer as the ledger keeps it (``at`` in UTC, to the second), how many cases this call marked
    synced, and ``stale``: True when the answer given was older than the one kept, which then stays. A kept answer
    dated more than five minutes ahead of this machine's clock never makes a later one stale."""
    count: int
    allowance: int
    at: str
    marked: int = 0
    stale: bool = False

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


_UNMETERED = Decision(True, "unmetered")
_LOCAL = Decision(True, "local")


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


def terms_in(plugin_dir: str) -> Terms | None:
    """read_terms over the plugin.json in ``plugin_dir``, a product's folder. Raises MeterError when the file can't be
    read as a JSON object, as for a block this gateway can't read, so a product whose terms can't be read is never
    taken for one that isn't metered. The file's own error is never repeated, as it can quote a path."""
    try:
        with open(os.path.join(plugin_dir, "plugin.json"), encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, ValueError, TypeError):
        raise MeterError("bad_manifest", "a product's plugin.json couldn't be read") from None
    return read_terms(manifest)


def slug_for(plugin: str) -> str | None:
    """The slug ``plugin``'s cases are metered under, as admit takes it: of the slugs its product sells under, in the
    product table's order, the first one claimed on this computer with a shard. That is how the gateway pairs shards
    with slugs (records_of over cfmcp_identity's records, read with nothing written back). With none claimed it is the
    first slug, which admit answers "unclaimed" for, or "shard_unreadable" when the records can't be read just now.
    None for a plugin that isn't a product. It is never a name a buyer types."""
    from coreforged_mcp.cfmcp_guidebook_decode import records_of
    from coreforged_mcp.cfmcp_product_install import slugs_for
    slugs = slugs_for(plugin)
    if not slugs:
        return None
    try:
        identities = cfmcp_identity.load_all_identities(write_back=False)
        claimed = {slug for _shard, slug in records_of(identities)} if isinstance(identities, dict) else set()
    except Exception:
        return slugs[0]
    return next((slug for slug in slugs if slug in claimed), slugs[0])


# --- case keys ----------------------------------------------------------------------------------------------------

def case_key(kind: str, raw) -> str:
    """A raw case's key, by kind: a website's host name, or an ad account's customer id. Raises MeterError for an
    unknown kind, or for a case that isn't one of its kind."""
    normalise = _NORMALISERS.get(kind) if isinstance(kind, str) else None
    if normalise is None:
        raise MeterError("unknown_kind", "a case is one of " + ", ".join(KINDS))
    return normalise(raw)


def _website_key(raw) -> str:
    """A website's key, its host name, read as a browser reads it. A bare domain (with a port or a path, or neither)
    or a URL whose scheme is followed by // is taken. The scheme, port, path, query and one trailing dot are dropped,
    the name is lowercased and IDNA-encoded, and one leading "www." is folded when a domain stays behind it. A
    subdomain is a case of its own. An IPv4 address in any form a browser reads (127.1, 2130706433, 0x7f.0.0.1, octal
    parts) keys as its dotted form, an IPv6 address as its compressed form, and an IPv4-mapped one as the IPv4 address.

    Refused, never guessed: a backslash anywhere, user info, a scheme not followed by //, an IPv6 zone id, and a host
    that ends in a number but isn't an IPv4 address. The www. and subdomain rules are open to correction, and changing
    either changes the ids of the sites it touches."""
    try:
        return _host_key(raw)
    except _Refused as refused:
        code, detail = refused.code, refused.detail
    except Exception:  # a parser's own error can quote the address, so it is replaced, and never chained
        code, detail = "bad_host", "the address could not be read as a domain or a URL"
    raise MeterError(code, detail)


def _host_key(raw) -> str:
    if not isinstance(raw, str):
        raise _Refused("bad_host", "a website is given as text")
    text = raw.strip()
    if not text:
        raise _Refused("empty_case", "a website is a domain or a URL")
    if any(ch.isspace() or ch == "\\" or unicodedata.category(ch).startswith("C") for ch in text):
        raise _Refused("bad_host", "a website's address holds no spaces, backslashes or control characters")
    scheme = _SCHEME.match(text)
    if scheme and text.startswith("//", scheme.end()):
        url = text
    elif scheme and (scheme.group(1).lower() in _SPECIAL_SCHEMES or not _PORT_NEXT.match(text, scheme.end())):
        raise _Refused("bad_host", "a URL's scheme is followed by //")
    else:
        url = "//" + text  # a bare domain, with a port or a path or neither
    parts = urllib.parse.urlsplit(url)
    if "@" in parts.netloc:
        raise _Refused("bad_host", "a website's address carries no user name or password")
    host = parts.hostname or ""
    parts.port  # a port that isn't a number means the address isn't one
    return _address_key(host) if "[" in parts.netloc else _name_key(host)


def _address_key(host: str) -> str:
    """A host in brackets: an IPv6 address with no zone id, keyed in its compressed form, or as the IPv4 address it
    maps when it is one (::ffff:a.b.c.d)."""
    if "%" in host:
        raise _Refused("bad_host", "an IPv6 address carries no zone id")
    address = ipaddress.IPv6Address(host)
    mapped = address.ipv4_mapped
    return str(mapped) if mapped is not None else address.compressed


def _name_key(host: str) -> str:
    if host.endswith("."):
        host = host[:-1]
    if not host or host.endswith("."):
        raise _Refused("bad_host", "the address names no host")
    host = host.encode("idna").decode("ascii")
    if _ends_in_a_number(host):
        address = _ipv4(host)
        if address is None:
            raise _Refused("bad_host", "a host that ends in a number is an IPv4 address")
        return address
    labels = host.split(".")
    if len(host) > 253 or not all(_HOST_LABEL.fullmatch(label) for label in labels):
        raise _Refused("bad_host", "a host name is labels of letters, digits and inner hyphens")
    if labels[0] == "www" and len(labels) > 2:
        return host[len("www."):]
    return host


def _ends_in_a_number(host: str) -> bool:
    """Whether a browser reads the host as an IPv4 address: its last label is all digits, or a hex number (0x...)."""
    last = host.rsplit(".", 1)[-1]
    return bool(last) and ((last.isascii() and last.isdigit()) or _ipv4_number(last) is not None)


def _ipv4_number(part: str) -> int | None:
    """One part of an IPv4 address as a browser reads it: hex after 0x, octal after a leading 0, decimal otherwise.
    None when it isn't one."""
    if not part:
        return None
    radix = 10
    if part[:2] in ("0x", "0X"):
        part, radix = part[2:], 16
    elif len(part) > 1 and part[0] == "0":
        part, radix = part[1:], 8
    if not part:
        return 0
    if any(ch not in "0123456789abcdef"[:radix] for ch in part.lower()):
        return None
    return int(part, radix)


def _ipv4(host: str) -> str | None:
    """The host as a browser reads an IPv4 address of one to four parts, in dotted form, or None when it can't be one.
    Every part but the last is a byte, and the last fills the bytes that remain."""
    parts = host.split(".")
    if len(parts) > 4:
        return None
    numbers = [_ipv4_number(part) for part in parts]
    if None in numbers or any(n > 255 for n in numbers[:-1]) or numbers[-1] >= 256 ** (5 - len(numbers)):
        return None
    value = numbers[-1] + sum(n * 256 ** (3 - place) for place, n in enumerate(numbers[:-1]))
    return str(ipaddress.IPv4Address(value))


def _ad_account_key(raw) -> str:
    """An ad account's key, its Google Ads customer id: exactly 10 digits once hyphens and spaces are gone."""
    text = raw.strip().replace("-", "").replace(" ", "") if isinstance(raw, str) else ""
    if not _AD_ACCOUNT.fullmatch(text):
        raise MeterError("bad_ad_account", "a Google Ads customer id is 10 digits, written as 3, 3 and 4")
    return text


_NORMALISERS = {"website": _website_key, "ad_account": _ad_account_key}


def is_local(kind: str, raw) -> bool:
    """Whether ``raw`` is a case admit passes uncounted as local (_is_local), by its key. Raises MeterError as
    case_key does."""
    return _is_local(kind, case_key(kind, raw))


# --- a product's pass: its own admitted call, on its way to the KeyRing ------------------------------------------

@dataclasses.dataclass(frozen=True)
class Pass:
    """A product's word, inside this process, that the KeyRing request now being made is its own and was admitted:
    the product's plugin, the KeyRing service and the endpoint, as the product sends them. It lives in a context
    variable, so no tool's argument can carry one, and a call an agent makes to the KeyRing's tool has none."""
    plugin: str
    service: str
    endpoint: str


_PASS: contextvars.ContextVar = contextvars.ContextVar("coreforged_meter_pass", default=None)


@contextlib.contextmanager
def passing(plugin: str, service: str, endpoint: str):
    """Make the KeyRing request inside this block under ``plugin``'s pass for that one service and endpoint."""
    token = _PASS.set(Pass(plugin, service, endpoint))
    try:
        yield
    finally:
        _PASS.reset(token)


def current_pass() -> Pass | None:
    """The pass of the request now being made in this context, or None."""
    return _PASS.get()


def _is_local(kind: str, key: str) -> bool:
    """Whether a website's key is localhost by any name: localhost, a name under .localhost, a loopback address
    (127.0.0.0/8 or ::1, an IPv4-mapped one keying as IPv4) or an unspecified one (0.0.0.0 or ::). Those pass for every
    product without being counted. Every other address, a LAN address included, is a case."""
    if kind != "website":
        return False
    if key == "localhost" or key.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(key)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


# --- case ids -----------------------------------------------------------------------------------------------------

def case_id(slug: str, kind: str, raw) -> str:
    """The case's id under the product's license: 64 hex characters that never hold the case. Raises MeterError for a
    bad slug, kind or case, and without a shard ("unclaimed", "shard_unreadable")."""
    slug = _checked(slug)
    key = case_key(kind, raw)
    shard, problem = _shard(slug)
    if problem:
        raise MeterError(problem, "the product has no Activation code here, so it has no allowance")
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
    """Whether the case would pass: a known case always does, a local one always does, and a new one when the
    allowance has room. It reads the ledger without its lock, as every write lands in one replace, and writes nothing.
    While the ledger can't be opened just now, its last good copy answers, and a new case that would fit is "busy"."""
    slug = _checked(slug)
    if _terms(terms) is None:
        return _UNMETERED
    key = case_key(terms.kind, raw)
    shard, problem = _shard(slug)
    if problem:
        return Decision(False, problem)
    if _is_local(terms.kind, key):
        return _LOCAL
    return _read_decision(slug, _fingerprint(shard, slug), _case_id(shard, slug, terms.kind, key), terms)


def record(slug: str, terms: Terms | None, raw) -> Decision:
    """Check the case and, when it is new and fits, record it, in one step under the ledger's lock, so two records at
    once never both take the last place. A known case always passes and is never counted twice; a local one passes and
    is never recorded. A new case past the allowance is refused and not written. When the lock can't be had, the ledger
    can't be opened just now ("busy"), or it can't be set aside or written ("unwritable"), a known case still passes
    and a new one that would fit is refused, as it couldn't be counted."""
    slug = _checked(slug)
    if _terms(terms) is None:
        return _UNMETERED
    key = case_key(terms.kind, raw)
    shard, problem = _shard(slug)
    if problem:
        return Decision(False, problem)
    if _is_local(terms.kind, key):
        return _LOCAL
    fingerprint, case = _fingerprint(shard, slug), _case_id(shard, slug, terms.kind, key)
    path = ledger_path(slug)
    try:
        with _held(path):
            data, restored = _load_for_write(path, slug)
            license_ = _license(data, fingerprint)
            decision = _decide(license_, case, terms)
            if decision.reason == "over_allowance":
                log.info("the %s meter refused a new case, %s: %d of %d (%s)", slug, case[:_SHORT],
                         decision.count, decision.allowance, decision.source)
            if decision.reason == "fits":
                license_["cases"][case] = {"first_seen": _stamp(_now()), "synced": False}
            elif not restored:
                return decision
            try:
                _write(path, data)
            except OSError:
                if decision.reason != "fits":
                    return decision  # a restore that couldn't be written: readers still find the last good copy
                log.warning("the %s meter could not write its ledger or its last good copy, so a new case waits", slug)
                return dataclasses.replace(decision, allowed=False, reason="unwritable")
            if decision.reason != "fits":
                return decision
    except (_Busy, cfmcp_docked.DockedListRefused):
        return _held_up(slug, fingerprint, case, terms, "busy")
    except (_Unwritable, OSError):
        return _held_up(slug, fingerprint, case, terms, "unwritable")
    count, allowance, source = _measure(license_, terms)
    log.info("the %s meter recorded case %s: %d of %d (%s)", slug, case[:_SHORT], count, allowance, source)
    return Decision(True, "recorded", case, True, count, allowance, source)


def note_coreforged(slug: str, *, count: int, allowance: int, at: datetime.datetime | None = None,
                    synced: Iterable[str] = ()) -> Answer:
    """Keep CoreForged's answer for the product's license: its count, its allowance and when, now unless ``at`` (an
    aware time) is given. The newest answer is kept, by its time: an older one never replaces it (the result is then
    the kept answer, marked stale). A kept answer dated more than _SKEW ahead of this machine's clock, as a clock that
    ran fast or a hand edit would date it, gives way to any later answer, and no answer is refused for its date. An
    answer CoreForged ordered by its seq, as admit's check-in keeps one, is never replaced here, so its acknowledged
    ids still rule what is known; the call then only marks synced ids, and comes back stale. From then on CoreForged's allowance rules, and the count is the larger of the
    ledger's and CoreForged's. The cases in ``synced``, the ones CoreForged has acknowledged, are marked synced, from
    an older answer too, and an id the ledger doesn't hold is skipped. the check-in client calls this; nothing here talks to
    CoreForged. Raises MeterError for a bad slug or answer, without a shard, or when the ledger is held or can't be
    opened just now ("busy") or can't be set aside or written ("unwritable")."""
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
        raise MeterError(problem, "the product has no Activation code here, so there is no license to note an answer for")
    fingerprint, path = _fingerprint(shard, slug), ledger_path(slug)
    try:
        with _held(path):
            data, restored = _load_for_write(path, slug)
            license_ = _license(data, fingerprint)
            kept = license_.get("coreforged")
            # An answer CoreForged ordered by its seq (the check-in) outranks any answer noted here without one.
            stale = kept is not None and (_whole(kept.get("seq")) or _outranks(kept["at"], stamp))
            if not stale:
                license_["coreforged"] = {"count": count, "allowance": allowance, "at": stamp}
            marked = 0
            for case, entry in license_["cases"].items():
                if case in acknowledged and not entry["synced"]:
                    entry["synced"] = True
                    marked += 1
            if restored or marked or not stale:
                _write(path, data)
            answer = dict(license_["coreforged"])
    except (_Busy, cfmcp_docked.DockedListRefused):
        raise MeterError("busy", "the meter's ledger is held or can't be opened just now; try again") from None
    except (_Unwritable, OSError):
        raise MeterError("unwritable", "the meter's ledger could not be set aside or written") from None
    log.info("the %s meter noted CoreForged's answer: %d of %d at %s, %d case(s) now synced%s", slug, count,
             allowance, stamp, marked, "; a newer answer is kept" if stale else "")
    return Answer(answer["count"], answer["allowance"], answer["at"], marked, stale)


def unsynced_cases(slug: str) -> list[str]:
    """The ids of the license's cases CoreForged doesn't have yet, in the order they were first seen, for the check-in
    to send. While the ledger itself can't be used, its last good copy answers. Raises MeterError for a bad slug or
    without a shard."""
    slug = _checked(slug)
    shard, problem = _shard(slug)
    if problem:
        raise MeterError(problem, "the product has no Activation code here, so it has no cases")
    data, _problem = _view(slug)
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
    data, problem = _view(slug)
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
    then CoreForged's, with the count the larger of the ledger's and CoreForged's. The check-in sends unsynced cases
    before it reads the count; this only keeps their flag."""
    local = len(license_["cases"]) if license_ else 0
    answer = license_.get("coreforged") if license_ else None
    if answer is None:
        return local, terms.included, "manifest"
    return max(local, answer["count"]), answer["allowance"], "coreforged"


def _read_decision(slug: str, fingerprint: str, case: str, terms: Terms) -> Decision:
    """The decision on the ledger as a reader finds it (_view), without the lock. While the ledger can't be opened just
    now, a new case that would fit is "busy"."""
    data, problem = _view(slug)
    decision = _decide(data["licenses"].get(fingerprint) if data else None, case, terms)
    if problem == _UNOPENABLE and decision.reason == "fits":
        return dataclasses.replace(decision, allowed=False, reason="busy")
    return decision


def _held_up(slug: str, fingerprint: str, case: str, terms: Terms, why: str) -> Decision:
    """record's answer when the ledger couldn't be locked, opened, set aside or written: a known case passes, a new one
    past the allowance is refused as ever, and a new one that would fit waits, as ``why``. Read without the lock."""
    decision = _read_decision(slug, fingerprint, case, terms)
    if decision.reason != "fits":
        return decision
    log.warning("the %s meter's ledger %s, so a new case waits", slug, _HELD_UP[why])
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


def _outranks(kept: str, stamp: str) -> bool:
    """Whether the kept answer, dated ``kept``, outranks a new one dated ``stamp``: it does when it is the newer of the
    two, unless it is dated more than _SKEW ahead of this machine's clock, as a clock that ran fast or a hand edit
    would date it. That one gives way to any later answer, whatever its date. A kept date that can't be read gives
    way too."""
    try:
        kept_at = datetime.datetime.fromisoformat(kept)
        if kept_at.utcoffset() is None or kept_at > _now() + _SKEW:
            return False
        return datetime.datetime.fromisoformat(stamp) < kept_at
    except (TypeError, ValueError):
        return False


def _fresh(slug: str) -> dict:
    return {"version": VERSION, "product": slug, "licenses": {}}


def _license(data: dict, fingerprint: str) -> dict:
    return data["licenses"].setdefault(fingerprint, {"cases": {}, "coreforged": None})


def _backup(path: str) -> str:
    """The ledger's last good copy, written after the ledger at every write."""
    return path + ".bak"


@contextlib.contextmanager
def _held(path: str):
    """The OS lock on the .lock file beside the ledger, cfmcp_docked's, which holds across processes and threads, with
    the folder made first. Raises cfmcp_docked.DockedListRefused when another holder keeps it past the wait, and
    OSError when the folder or the lock file can't be made. Don't nest it."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with cfmcp_docked._lock_beside(path):
        yield


def _load(path: str, slug: str) -> tuple[dict | None, str | None]:
    """The file at ``path`` and None when it is a ledger this gateway wrote for ``slug``; None and None when there is
    none; None and why it can't be used otherwise. "unopenable" means it is there but can't be opened or read just now,
    which may clear by itself; every other reason means it read but isn't a ledger. It opens without waiting, so a
    pipe in its place holds nothing up."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None, "not_a_file"
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
        with open(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None, "not_a_file"
            raw = f.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return None, None
    except OSError:
        return None, _UNOPENABLE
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


def _view(slug: str) -> tuple[dict | None, str | None]:
    """The ledger as a reader finds it, without the lock: the ledger when it reads, else its last good copy, with why
    the ledger itself couldn't be used. (None, None) when there is neither."""
    path = ledger_path(slug)
    data, problem = _load(path, slug)
    if data is not None:
        return data, None
    backup, _backup_problem = _load(_backup(path), slug)
    return backup, problem


def _load_for_write(path: str, slug: str) -> tuple[dict, bool]:
    """The ledger for a writer, under the lock, and whether it came from the last good copy, which the writer then
    writes back. Raises _Busy while the ledger or its copy can't be opened just now, and _Unwritable when a damaged one
    can't be set aside; either way nothing was changed. A damaged ledger is set aside and its last good copy restored,
    or a fresh ledger begins without one. A damaged copy is set aside before the ledger, and neither a fresh ledger nor
    a restored one is ever written over a damaged file that wasn't set aside first. (A good ledger's next write does
    replace a damaged copy: the ledger is the record, and the copy only follows it.)"""
    data, problem = _load(path, slug)
    if data is not None:
        return data, False
    if problem == _UNOPENABLE:
        raise _Busy()
    backup_path = _backup(path)
    backup, backup_problem = _load(backup_path, slug)
    if backup_problem == _UNOPENABLE:
        raise _Busy()
    if backup_problem is not None:
        aside = _set_aside(backup_path, slug, backup_problem)
        log.warning("the %s meter's last good copy could not be read (%s), so it was set aside as %s", slug,
                    backup_problem, aside)
    if problem is not None:
        aside = _set_aside(path, slug, problem)
        log.warning("the %s meter's ledger could not be read (%s), so it was set aside as %s and %s", slug, problem,
                    aside, "its last good copy is restored" if backup is not None else "a fresh one begins")
    elif backup is not None:
        log.warning("the %s meter's ledger was missing, so its last good copy is restored", slug)
    return (backup, True) if backup is not None else (_fresh(slug), False)


def _set_aside(path: str, slug: str, problem: str) -> str:
    """Move the damaged file at ``path`` aside under a new name beside it, and give that name. Raises _Unwritable when
    it can't be moved, and then nothing is written over it."""
    aside = f"{path}.unreadable-{_now().strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(3)}"
    try:
        cfmcp_docked._replace(path, aside)
    except OSError:
        log.warning("the %s meter's %s could not be read (%s) or set aside, so nothing was changed", slug,
                    "last good copy" if path.endswith(".bak") else "ledger", problem)
        raise _Unwritable() from None
    return os.path.basename(aside)


def _write(path: str, data: dict) -> None:
    """The ledger, then its last good copy, each through the fixed temporary file beside the ledger (<ledger>.tmp) and
    one replace, under the ledger's lock. Both are written, or the ledger is put back as it was (removed again, when
    there was none) and OSError raised. So the copy never leads the ledger, and while the copy can't be kept nothing
    new is recorded. Only when the ledger can't be put back either does it keep the change, with its copy a write
    behind; that is logged, and nothing is raised, since the ledger holds the change."""
    content = json.dumps(data, indent=1).encode("ascii")
    temporary = path + ".tmp"
    previous = _raw(path)
    _put(path, content, temporary)
    try:
        _put(_backup(path), content, temporary)
    except OSError as failure:
        try:
            if previous is None:
                os.remove(path)
            else:
                _put(path, previous, temporary)
        except OSError:
            log.warning("the %s meter could not write its last good copy or put its ledger back, so the ledger keeps "
                        "the change and its copy is a write behind", data.get("product"))
            return
        raise failure


def _raw(path: str) -> bytes | None:
    """The ledger's bytes as they are on disk now, or None when there is no ledger. A writer reads them under the lock,
    after any set-aside, to put the ledger back if its copy can't be written."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _put(target: str, content: bytes, temporary: str) -> None:
    """``content`` in ``target`` through ``temporary`` and one replace (cfmcp_docked's, which retries briefly on
    Windows). The temporary file is made new (O_EXCL) under that one fixed name, never retried under another, so a
    folder that refuses new files refuses at once. It is 0o600 on POSIX, and the replace keeps that; on Windows the
    profile folder's access list applies. A failure leaves ``target`` as it was and no temporary file behind."""
    with contextlib.suppress(FileNotFoundError):
        os.remove(temporary)  # one a crash left; under the lock nothing else writes it
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with open(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        cfmcp_docked._replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporary)
        raise


def unsynced_with_first_seen(slug: str) -> list[dict]:
    """The same cases as unsynced_cases, in the same order, each as its id and first_seen, the way the check-in
    takes them. Raises MeterError for a bad slug or without a shard."""
    slug = _checked(slug)
    shard, problem = _shard(slug)
    if problem:
        raise MeterError(problem, "the product has no Activation code here, so it has no cases")
    data, _problem = _view(slug)
    license_ = data["licenses"].get(_fingerprint(shard, slug)) if data else None
    return ([{"id": case, "first_seen": entry["first_seen"]} for case, entry in license_["cases"].items()
             if not entry["synced"]] if license_ else [])


# --- the mid-stream check: admit, and the check-in it makes -----------------------------------------------

SUPPORT = "support@coreforged.com"  # the gateway's support contact, as its welcome page gives it
EXTENSION_LINK = ""  # where an extension is bought; empty until extensions are on sale, so stops send to support
CHECK_IN = "license-check-in"  # the check-in endpoint, on the Supabase functions base the gateway calls verify-shard on
TIMEOUT = 5.0  # seconds a check-in may take in all, so a slow CoreForged never holds a product up
BATCH = 50  # cases per check-in, as many as the endpoint takes
DUE = datetime.timedelta(days=30)  # a check-in falls due this long after CoreForged last answered
GRACE = datetime.timedelta(days=14)  # and new cases keep starting offline for this long after that
RETRY = 600.0  # seconds between this process's tries of a due check-in for a known case
_MAX_ANSWER = 256 * 1024  # an answer larger than this isn't one the endpoint gives
_ASKS = ("known", "recorded", "over_allowance")
_NOUNS = {"website": ("website", "websites"), "ad_account": ("Google Ads account", "Google Ads accounts")}

# Every sentence the meter says to a buyer, word for word: {one} and {many} are the product's kind of case.
STOPS = {
    "over_allowance": ("This license's {many} are all in use, so this new {one} can't start. The {many} already set "
                       "up keep working. To add more, for you or your team, write to {support}."),
    "over_allowance_extension": ("This license's {many} are all in use, so this new {one} can't start. The {many} "
                                 "already set up keep working. To add more, buy an extension at {link}. For a team "
                                 "that needs more than that, write to {support}."),
    "stopped_at_sync": ("Some {many} set up while this computer was offline went past what this license holds, so "
                        "they stopped when it checked in."),
    "try_again": "This computer's record of the license is busy or couldn't be saved just now. Try again in a moment.",
    "overdue": ("This computer hasn't checked in with CoreForged for more than {days} days, so a new {one} can't "
                "start until it does. Connect to the internet once and try again. The {many} already set up keep "
                "working."),
    "licence_refused": "CoreForged doesn't recognize this license, so a new {one} can't start. Write to {support}.",
    "unclaimed": ("This product isn't claimed on this computer, so a new {one} can't start. Claim it with your "
                  "license's Activation code first."),
    "shard_unreadable": ("This computer can't read the license's Activation code just now, so a new {one} can't start. The "
                         "license is still claimed here. If this keeps happening, update CoreforgedMCP or write to "
                         "{support}."),
}

_TRIED: dict[str, float] = {}  # slug: when this process last tried a due check-in for a known case (monotonic)


@dataclasses.dataclass(frozen=True)
class Admission:
    """Whether work on a case may begin, and why (admit). ``reason`` is one of:

    - "known": CoreForged holds the case by its last answer or, before CoreForged has answered, this computer recorded
      it. It passes, whatever the count. When CoreForged can't be asked, a case recorded here since its last answer,
      and not refused by it, passes too.
    - "local": localhost by any name. It passes uncounted.
    - "unmetered": the product has no meter block, or CoreForged says it isn't metered.
    - "recorded": a new case within the allowance, recorded by CoreForged (``source`` "coreforged") or, when
      CoreForged couldn't be asked, by this computer's ledger (``source`` "local"), to sync later.
    - "over_allowance": a new case past the allowance (stop "over_allowance").
    - "overdue": a new case after more than DUE plus GRACE with no check-in, when none succeeds now (stop "overdue").
    - "licence_refused": CoreForged doesn't recognise the licence (its 404; stop "licence_refused"). The refusal is
      kept on the license, so new cases stop so until a check-in gets a 200, whatever later check-ins come to.
    - "busy" or "unwritable": this computer's ledger couldn't be read or written (stop "try_again"), including when
      CoreForged let a new case start but the ledger couldn't record it: every case that starts is in the ledger, and
      the next try gets CoreForged's "known".
    - "unclaimed": the product has no shard here (stop "unclaimed").
    - "shard_unreadable": the shard can't be read just now, though the product is claimed (stop "shard_unreadable").

    ``message`` is the stop's words (stop_words). ``stopped`` names the cases CoreForged refused at this sync, past
    twice the allowance, which halt like a new case past it, and ``notice`` is their words. ``checked_in`` says
    whether CoreForged answered this call."""
    allowed: bool
    reason: str
    case_id: str | None = None
    source: str | None = None
    count: int | None = None
    allowance: int | None = None
    stop: str | None = None
    message: str | None = None
    stopped: tuple[str, ...] = ()
    notice: str | None = None
    checked_in: bool = False

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass(frozen=True)
class _Outcome:
    """What a check-in came to: CoreForged's last answer, or why there is none ("refused" for its 404, or a code for
    an answer it couldn't give), whether any answer was noted, the ids it refused, and why the answer to the ask
    couldn't be noted ("busy" or "unwritable"), when it couldn't."""
    answer: dict | None = None
    failure: str | None = None
    noted: bool = False
    stopped: tuple[str, ...] = ()
    unnoted: str | None = None


def stop_words(stop: str, kind: str) -> str:
    """A stop's words for the buyer (STOPS), for a product that meters ``kind``. The past-the-allowance stop offers the
    extension once EXTENSION_LINK is set, and sends the buyer to support until then."""
    if stop == "over_allowance" and EXTENSION_LINK:
        stop = "over_allowance_extension"
    one, many = _NOUNS[kind]
    return STOPS[stop].format(one=one, many=many, support=SUPPORT, link=EXTENSION_LINK, days=(DUE + GRACE).days)


def admit(slug: str, terms: Terms | None, raw, *, transport=None) -> Admission:
    """Whether work on the case may begin: the step every product calls first. A known case passes whatever the
    count, and so does localhost. A new case asks CoreForged first, in one check-in that carries the unsynced cases,
    and CoreForged's answer rules, so an extension bought a minute earlier counts at once. When CoreForged can't be
    reached, answers 503 or 429, or gives an answer this meter can't read, this computer's ledger decides within the
    allowance and the case syncs later, unless more than DUE plus GRACE have passed with no check-in. A check-in due
    after DUE is tried at the next call, even for a known case; nothing runs in the background. ``transport`` is
    ``(url, body, timeout) -> (status, body)``, the gateway's HTTP POST by default. Raises MeterError for a bad slug,
    terms or case, as record does."""
    slug = _checked(slug)
    if _terms(terms) is None:
        return Admission(True, "unmetered")
    key = case_key(terms.kind, raw)
    shard, problem = _shard(slug)
    if problem:
        return _stopped(terms, "shard_unreadable" if problem == "shard_unreadable" else "unclaimed", problem)
    if _is_local(terms.kind, key):
        return Admission(True, "local")
    send = transport or _transport
    fingerprint, case = _fingerprint(shard, slug), _case_id(shard, slug, terms.kind, key)
    license_ = _license_view(slug, fingerprint)
    if _known(license_, case):
        age = _since_check_in(license_)
        if age is not None and age >= DUE and _may_try(slug):
            _sync(slug, shard, fingerprint, None, send)  # a failure leaves the known case passing
        count, allowance, _source = _measure(license_, terms)
        return Admission(True, "known", case, "coreforged" if _acknowledged(license_) is not None else "local",
                         count, allowance)
    outcome = _sync(slug, shard, fingerprint, case, send)
    if outcome.answer is not None:
        return _by_coreforged(slug, fingerprint, terms, case, outcome)
    if outcome.failure == "refused":
        return _stopped(terms, "licence_refused", "licence_refused", case)
    license_ = _license_view(slug, fingerprint)
    if _known_here(license_, case):
        count, allowance, _source = _measure(license_, terms)
        return Admission(True, "known", case, "local", count, allowance)
    if license_ is not None and license_.get("licence_refused") is True:  # CoreForged's 404, until a 200
        return _stopped(terms, "licence_refused", "licence_refused", case)
    age = _since_check_in(license_)
    if age is not None and age > DUE + GRACE:
        return _stopped(terms, "overdue", "overdue", case)
    decision = _admit_locally(slug, terms, fingerprint, case)
    if decision.reason in ("busy", "unwritable"):
        return _stopped(terms, "try_again", decision.reason, case)
    if not decision.allowed:
        return Admission(False, decision.reason, case, "local", decision.count, decision.allowance, "over_allowance",
                         stop_words("over_allowance", terms.kind))
    return Admission(True, decision.reason, case, "local", decision.count, decision.allowance)


def _stopped(terms: Terms, stop: str, reason: str, case: str | None = None) -> Admission:
    return Admission(False, reason, case, stop=stop, message=stop_words(stop, terms.kind))


def _by_coreforged(slug: str, fingerprint: str, terms: Terms, case: str, outcome: _Outcome) -> Admission:
    """admit's answer from CoreForged's: its ask's result rules, and the cases it refused at the sync are named. A
    case CoreForged lets start that this computer's ledger couldn't record, and doesn't already hold, waits as
    try_again, so it can't stop offline later; the next try gets CoreForged's known, and the ledger records it."""
    answer = outcome.answer
    if not answer["metered"]:
        return Admission(True, "unmetered", case, "coreforged", checked_in=True)
    stopped = outcome.stopped
    notice = stop_words("stopped_at_sync", terms.kind) if stopped else None
    count, allowance = answer["count"], answer["allowance"]
    if answer["ask"] in ("recorded", "known"):
        if outcome.unnoted is not None:
            license_ = _license_view(slug, fingerprint)
            if license_ is None or case not in license_["cases"]:
                return Admission(False, outcome.unnoted, case, "coreforged", count, allowance, "try_again",
                                 stop_words("try_again", terms.kind), stopped, notice, True)
        return Admission(True, answer["ask"], case, "coreforged", count, allowance, stopped=stopped, notice=notice,
                         checked_in=True)
    return Admission(False, "over_allowance", case, "coreforged", count, allowance, "over_allowance",
                     stop_words("over_allowance", terms.kind), stopped, notice, True)


def _license_view(slug: str, fingerprint: str) -> dict | None:
    data, _problem = _view(slug)
    return data["licenses"].get(fingerprint) if data else None


def _acknowledged(license_: dict | None) -> set[str] | None:
    """The ids CoreForged holds by its last answer, or None before it has answered with them."""
    answer = license_.get("coreforged") if license_ else None
    listed = answer.get("acknowledged") if isinstance(answer, dict) else None
    return set(listed) if _ids(listed) else None


def _known(license_: dict | None, case: str) -> bool:
    """Known: held by CoreForged by its last answer, once it has answered with the ids it holds, or, before that,
    recorded on this computer. A local entry CoreForged doesn't hold isn't known, whatever its flags say."""
    if license_ is None:
        return False
    acknowledged = _acknowledged(license_)
    return case in acknowledged if acknowledged is not None else case in license_["cases"]


def _known_here(license_: dict | None, case: str) -> bool:
    """Known when CoreForged can't be asked: as _known, or recorded here since CoreForged's last answer and not
    refused by it, since a case recorded offline keeps working."""
    if _known(license_, case):
        return True
    entry = license_["cases"].get(case) if license_ else None
    return entry is not None and not entry["synced"] and not entry.get("refused")


def _instant(text) -> datetime.datetime | None:
    """``text`` as an aware time, or None when it isn't one."""
    try:
        moment = datetime.datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.utcoffset() is not None else None


def _since_check_in(license_: dict | None) -> datetime.timedelta | None:
    """How long since CoreForged last answered, by its own at, or, before it has, since this computer's first case;
    None with neither."""
    if license_ is None:
        return None
    answer = license_.get("coreforged")
    reference = _instant(answer.get("at")) if isinstance(answer, dict) else None
    if reference is None:
        reference = min((moment for moment in (_instant(entry.get("first_seen")) for entry in license_["cases"].values())
                         if moment is not None), default=None)
    return None if reference is None else _now() - reference


def _may_try(slug: str) -> bool:
    """Whether a due check-in for a known case may be tried now: once per RETRY in this process, so an offline buyer
    isn't held up by a timeout at every call."""
    now, last = time.monotonic(), _TRIED.get(slug)
    if last is not None and now - last < RETRY:
        return False
    _TRIED[slug] = now
    return True


def _ids(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and _CASE_ID.fullmatch(item) for item in value)


def _to_send(license_: dict | None) -> list[dict]:
    """The license's cases CoreForged doesn't have yet, oldest first, without those it refused. Cases first seen in
    the same second keep the order this computer saw them in, the ledger's own order, as the sort is stable."""
    if license_ is None:
        return []
    pending = [(_instant(entry["first_seen"]), case, entry["first_seen"]) for case, entry in license_["cases"].items()
               if not entry["synced"] and not entry.get("refused")]
    pending = sorted((item for item in pending if item[0] is not None), key=lambda item: item[0])
    return [{"id": case, "first_seen": first_seen} for _moment, case, first_seen in pending]


def _sync(slug: str, shard: str, fingerprint: str, ask: str | None, send) -> _Outcome:
    """One check-in: the license's unsynced cases, oldest first, in batches of BATCH, with ``ask`` in the last, all
    within one TIMEOUT. Each answer is noted as it comes; an answer CoreForged couldn't give, or the deadline, ends it
    there. Its 404 is kept on the license until a check-in gets a 200."""
    email = _email()
    if email is None:
        log.info("the %s meter has no email on file to check in with, so this computer's ledger decides", slug)
        return _Outcome(failure="no_email")
    pending = _to_send(_license_view(slug, fingerprint))
    batches = [pending[start:start + BATCH] for start in range(0, len(pending), BATCH)] or [[]]
    url, deadline = _check_in_url(), time.monotonic() + TIMEOUT
    answer, noted, stopped, unnoted = None, False, [], None
    for place, batch in enumerate(batches):
        asking = ask if place == len(batches) - 1 else None
        remaining = deadline - time.monotonic()
        body = json.dumps({"shard": shard, "email": email, "product": slug, "cases": batch, "ask": asking})
        try:
            if remaining <= 0:
                raise TimeoutError("the check-in's time ran out between batches")
            answer, failure = _read_answer(*send(url, body.encode("utf-8"), remaining), asked=asking is not None)
        except TimeoutError:
            answer, failure = None, "timeout"
        except Exception:  # unreachable, reset, or nothing like an answer: CoreForged couldn't give one
            answer, failure = None, "unreachable"
        if answer is None:
            if failure == "refused":
                _mark_refused(slug, fingerprint, True)
            log.info("the %s meter's check-in got no answer it could use (%s)", slug, failure)
            return _Outcome(failure=failure, noted=noted, stopped=tuple(stopped))
        if not answer["metered"]:
            _mark_refused(slug, fingerprint, False)
            return _Outcome(answer, noted=noted, stopped=tuple(stopped))
        problem = _note_answer(slug, fingerprint, answer, asking)
        noted = noted or problem is None
        if asking is not None:
            unnoted = problem
        stopped += [case for case in answer["refused"] if case not in stopped]
    log.info("the %s meter checked in: %d of %d, seq %d", slug, answer["count"], answer["allowance"], answer["seq"])
    return _Outcome(answer, noted=noted, stopped=tuple(stopped), unnoted=unnoted)


def _mark_refused(slug: str, fingerprint: str, refused: bool) -> None:
    """Keep CoreForged's 404 on the license (``refused``), or drop it after a 200, under the ledger's lock. A ledger
    that can't take it is logged; the next check-in tries again."""
    license_ = _license_view(slug, fingerprint)
    if not refused and (license_ is None or license_.get("licence_refused") is not True):
        return  # nothing to drop, so nothing is written
    path = ledger_path(slug)
    try:
        with _held(path):
            data, _restored = _load_for_write(path, slug)
            license_ = _license(data, fingerprint)
            if refused:
                license_["licence_refused"] = True
            else:
                license_.pop("licence_refused", None)
            _write(path, data)
    except (_Busy, _Unwritable, OSError, cfmcp_docked.DockedListRefused):
        log.warning("the %s meter could not keep CoreForged's %s just now", slug, "refusal" if refused else "200")


def _read_answer(status_code, body, asked: bool) -> tuple[dict | None, str | None]:
    """CoreForged's answer as the check-in handler gives it, or None and why not: "refused" for its 404, "http_<status>" for
    any other status but 200 (its 429 and 503 among them), and "garbage" for a 200 this meter can't read."""
    if status_code == 404:
        return None, "refused"
    if status_code != 200:
        return None, (f"http_{status_code}" if _whole(status_code) else "garbage")
    try:
        data = json.loads(body)
    except (TypeError, ValueError, RecursionError):
        return None, "garbage"
    if not isinstance(data, dict) or _instant(data.get("at")) is None:
        return None, "garbage"
    if data.get("metered") is False:  # an unmetered product's answer carries no seq
        return {"metered": False, "at": data["at"]}, None
    count, allowance, seq, ask = (data.get(field) for field in ("count", "allowance", "seq", "ask"))
    acknowledged, refused = data.get("acknowledged"), data.get("refused", [])
    if not (data.get("metered") is True and data.get("kind") in KINDS and _whole(count) and count >= 0
            and _whole(allowance) and allowance >= 0 and _whole(seq) and seq >= 1 and _ids(acknowledged)
            and _ids(refused) and (ask in _ASKS if asked else ask is None or ask in _ASKS)):
        return None, "garbage"
    return {"metered": True, "kind": data["kind"], "count": count, "allowance": allowance, "seq": seq,
            "acknowledged": list(acknowledged), "refused": list(refused), "ask": ask, "at": data["at"]}, None


def _note_answer(slug: str, fingerprint: str, answer: dict, ask: str | None) -> str | None:
    """Keep a check-in's answer, under the ledger's lock. The answer with the higher seq is kept, and with equal seqs
    the kept one stays: CoreForged orders its answers, never this computer's clock, and its at is kept as given. The
    ids an answer acknowledges are marked synced, from any answer; the ids the kept answer refused are marked refused,
    so they aren't sent again; a case it took for ``ask`` is recorded here as synced, first seen at its at; and a
    kept 404 is dropped, as this is a 200. None when the ledger took it, else "busy" or "unwritable"."""
    path = ledger_path(slug)
    try:
        with _held(path):
            data, _restored = _load_for_write(path, slug)
            license_ = _license(data, fingerprint)
            license_.pop("licence_refused", None)
            kept = license_.get("coreforged")
            kept_seq = kept.get("seq") if isinstance(kept, dict) else None
            newest = not _whole(kept_seq) or answer["seq"] > kept_seq
            if newest:
                license_["coreforged"] = {"count": answer["count"], "allowance": answer["allowance"],
                                          "at": answer["at"], "seq": answer["seq"],
                                          "acknowledged": answer["acknowledged"]}
                if answer["refused"]:
                    license_["coreforged"]["refused"] = answer["refused"]
            cases, acknowledged = license_["cases"], set(answer["acknowledged"])
            for case, entry in cases.items():
                if case in acknowledged:
                    entry["synced"] = True
                    entry.pop("refused", None)
                elif newest and case in answer["refused"]:
                    entry["refused"] = True
            if ask is not None and answer["ask"] in ("recorded", "known") and ask not in cases:
                cases[ask] = {"first_seen": _stamp(_instant(answer["at"])), "synced": True}
            _write(path, data)
        return None
    except (_Busy, cfmcp_docked.DockedListRefused):
        problem = "busy"
    except (_Unwritable, OSError):
        problem = "unwritable"
    log.warning("the %s meter could not note CoreForged's answer just now (%s); the next check-in brings it", slug,
                problem)
    return problem


def _admit_locally(slug: str, terms: Terms, fingerprint: str, case: str) -> Decision:
    """This computer's decision on a new case when CoreForged can't be asked, under the ledger's lock, as record makes
    it: recorded, unsynced, when the allowance has room. A case already here that CoreForged doesn't hold, or refused,
    is taken as new: within the allowance it is marked unsynced again, so it syncs as a new case."""
    path = ledger_path(slug)
    try:
        with _held(path):
            data, restored = _load_for_write(path, slug)
            license_ = _license(data, fingerprint)
            count, allowance, source = _measure(license_, terms)
            if _known_here(license_, case):
                decision = Decision(True, "known", case, False, count, allowance, source)
            elif count >= allowance:
                decision = Decision(False, "over_allowance", case, False, count, allowance, source)
            else:
                entry = license_["cases"].get(case)
                if entry is None:
                    license_["cases"][case] = {"first_seen": _stamp(_now()), "synced": False}
                else:
                    entry["synced"] = False
                    entry.pop("refused", None)
                _write(path, data)
                count, allowance, source = _measure(license_, terms)
                log.info("the %s meter recorded case %s offline: %d of %d (%s)", slug, case[:_SHORT], count,
                         allowance, source)
                return Decision(True, "recorded", case, True, count, allowance, source)
            if restored:
                with contextlib.suppress(OSError):
                    _write(path, data)
            return decision
    except (_Busy, cfmcp_docked.DockedListRefused):
        return Decision(False, "busy", case)
    except (_Unwritable, OSError):
        return Decision(False, "unwritable", case)


def _email() -> str | None:
    """The email on file, as the gateway keeps it, or None when there is none or its store can't answer just now."""
    try:
        from coreforged_mcp import cfmcp_email_on_file
        email = cfmcp_email_on_file.load_email()
    except Exception:
        return None
    return email if isinstance(email, str) and email else None


def _check_in_url() -> str:
    """license-check-in, on the Supabase functions base the gateway already calls verify-shard on."""
    return cfmcp_identity.VERIFY_ENDPOINT.rsplit("/", 1)[0] + "/" + CHECK_IN


def _post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
    """POST ``body`` as JSON to ``url`` by the route verify-shard takes, and give the status and the answer's bytes.

    The call goes through urllib's own opener and proxy lookup (urllib.request.getproxies, and proxy_bypass per
    host): the environment's HTTP(S)_PROXY and NO_PROXY and, on Windows, its Internet Settings. A password in a
    proxy's address is sent the way urllib sends it; a proxy that wants one it wasn't given answers 407, which comes
    back as an answer. https keeps the default context, so certificates and hostnames are verified, and crosses a
    proxy by CONNECT.

    The whole call, from the name lookup and the connection through the status line to the answer's last byte, ends
    by ``timeout``. It runs in a worker thread, and at the deadline the caller raises TimeoutError at once and shuts
    every socket the call made, so a trickle ends there and its thread with it, and an answer that comes later reaches
    nobody. Each connection looks its host up before connecting, so a call abandoned while its lookup ran never
    connects. A lookup can't be interrupted, so that thread waits for the resolver and then ends; it is a daemon and
    never holds the process open. An answer larger than _MAX_ANSWER is refused. Raises OSError (TimeoutError among
    them), or urllib's and http.client's own errors, when CoreForged can't be reached or doesn't answer in time."""
    call = _Call(url, body, timeout)
    worker = threading.Thread(target=call.run, name="coreforged-meter-check-in", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        call.abandon()
        raise TimeoutError("the check-in took longer than its timeout")
    if call.error is not None:
        raise call.error
    return call.answer


class _Call:
    """One POST, run by _post's worker thread through urllib's opener, which _post abandons at its deadline."""

    def __init__(self, url: str, body: bytes, timeout: float):
        self.url, self.body, self.timeout = url, body, timeout
        self.answer, self.error = None, None
        self._lock, self._abandoned, self._sockets = threading.Lock(), False, []

    def run(self) -> None:
        try:
            self.answer = self._exchange()
        except BaseException as error:  # handed to _post, which raises it
            self.error = error
        finally:
            with self._lock:
                sockets, self._sockets = self._sockets, []
            for sock in sockets:
                with contextlib.suppress(Exception):
                    sock.close()

    def _exchange(self) -> tuple[int, bytes]:
        request = urllib.request.Request(self.url, data=self.body, method="POST",
                                         headers={"Content-Type": "application/json"})
        # This computer's own loopback is never behind a proxy, which couldn't reach it; every other host takes
        # urllib's proxy lookup, as verify-shard does.
        proxies = {} if _loopback(urllib.parse.urlsplit(self.url).hostname or "") else urllib.request.getproxies()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies), _PlainHandler(self),
                                             _SecureHandler(self))
        try:
            response = opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:  # a status urllib counts as an error is still an answer
            response = error
        with contextlib.closing(response):
            chunks, size = [], 0
            while not self._abandoned:
                chunk = response.read(16 * 1024)
                if not chunk:
                    return response.getcode(), b"".join(chunks)
                size += len(chunk)
                if size > _MAX_ANSWER:
                    raise OSError("the check-in's answer was too large")
                chunks.append(chunk)
        raise TimeoutError("the check-in was abandoned")

    def connection(self, base: type) -> type:
        """``base``, one of http.client's connection classes, making its sockets through this call."""
        call = self

        class Connection(base):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._create_connection = call.connect

        return Connection

    def connect(self, address, timeout=None, source_address=None) -> socket.socket:
        """socket.create_connection for this call's connections, the lookup first: a call abandoned while its lookup
        ran never connects. Each socket and a duplicate of it are kept, so abandon can shut the connection whichever
        object reads it by then, as TLS takes the first over."""
        host, port = address
        found = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        failure = None
        for family, kind, proto, _name, target in found:
            sock = socket.socket(family, kind, proto)
            with self._lock:
                if self._abandoned:
                    sock.close()
                    raise TimeoutError("the check-in was abandoned before it connected")
                self._sockets.append(sock)
            try:
                if isinstance(timeout, (int, float)):
                    sock.settimeout(timeout)
                if source_address:
                    sock.bind(source_address)
                sock.connect(target)
            except OSError as error:
                failure = error
                continue
            spare = sock.dup()
            with self._lock:
                self._sockets.append(spare)
                if self._abandoned:
                    raise TimeoutError("the check-in was abandoned")
            return sock
        raise failure if failure is not None else OSError("the check-in's host has no address")

    def abandon(self) -> None:
        """At the deadline: no more work, and every socket the call made shut, so a read blocked on one ends at once."""
        with self._lock:
            self._abandoned = True
            sockets = list(self._sockets)
        for sock in sockets:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                sock.close()


def _loopback(host: str) -> bool:
    """Whether ``host`` is this computer itself: localhost, or a loopback address."""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _PlainHandler(urllib.request.HTTPHandler):
    """urllib's http handler, its connections made through a _Call."""

    def __init__(self, call: _Call):
        super().__init__()
        self._call = call

    def http_open(self, req):
        return self.do_open(self._call.connection(http.client.HTTPConnection), req)


class _SecureHandler(urllib.request.HTTPSHandler):
    """urllib's https handler, its connections made through a _Call, with the default context: certificates and
    hostnames verified."""

    def __init__(self, call: _Call):
        super().__init__(context=ssl.create_default_context())
        self._call = call

    def https_open(self, req):
        return self.do_open(self._call.connection(http.client.HTTPSConnection), req, context=self._context)


_transport = _post  # admit's default transport; tests give their own, never the network
