"""The buyer's approval of the variables a proxied plugin's manifest names to pass through ("env_passthrough").

The buyer gives it once, in their own terminal, before the gateway starts: `coreforged-mcp passthrough approve <plugin>`
shows the names and records their yes for that exact list, and `coreforged-mcp passthrough revoke <plugin>` takes it
back. Only that command writes an approval, and only after a real terminal's yes. The gateway's startup dock reads it:
a name passes only if the manifest lists it, the approval holds it, it is set, and it is past the gateway's own
variables' groups (a caller name, a secret or the gateway's routing never passes, and any other COREFORGED_ or KEYRING_
name stays denied until it is sorted: cfmcp_gateway._passthrough_denied), the name check and the cap
(cfmcp_gateway._passthrough_names).

The record is ~/.coreforged/passthrough_approvals.json, signed as the standing yes is: each write is recorded in the
KeyRing's control-file signatures (cfkr_control_signing, with its control-signing key), and each read checks the bytes
it parses against them. A record that is unsigned, edited, restored from an older copy, or that can't be checked,
passes nothing. Approve and revoke hold the record's lock from the read to the signed write, so neither undoes the
other. The record is written owner-only, never in a package or plugin folder.
"""

import contextlib
import datetime
import hmac
import json
import math
import os
import re

RECORD_NAME = "passthrough_approvals.json"
IDENTITY = RECORD_NAME  # the record's name among the KeyRing's signed control files
VERSION = 1


class NotSigned(OSError):
    """The approval can't be signed, so nothing was written."""


class RecordChangedWhileWritten(NotSigned):
    """The record changed on disk while it was being written: what was written is signed, so no record signed before
    counts, and the record on disk, which isn't it, passes nothing."""


class NotTheBuyer(OSError):
    """The change isn't the buyer's own, at a real terminal: a product's code or the AI's side asked. Nothing was
    written."""


def record_path() -> str:
    """Where the approvals are kept, worked out when called: the user's own CoreForged folder."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", RECORD_NAME)


def _signing():
    """The KeyRing's control-file signing, as the standing yes loads it, or None when it can't be loaded."""
    from coreforged_mcp import cfmcp_docked
    return cfmcp_docked._signing()


def keep_on_resign() -> None:
    """Name the record to the KeyRing's signing, so a re-sign (sign-control) keeps its signature while the record's
    bytes still verify against it, and never signs it as it stands (cfkr_control_signing.keep_on_resign)."""
    signing = _signing()
    if signing is not None:
        signing.keep_on_resign(IDENTITY, record_path)


def _verified(data: bytes) -> bool:
    """Whether ``data`` is the record exactly as the approve or revoke command last signed it. The read never registers
    the record with the signing, so a first run can't adopt a record nobody signed; no key or no signatures, nothing
    verifies."""
    signing = _signing()
    if signing is None:
        return False
    try:
        key, registry = signing.signing_key(create=False), signing._load_registry()
        want = registry["sigs"].get(IDENTITY) if key is not None and registry is not None else None
        return want is not None and hmac.compare_digest(str(want), signing._hmac(key, data))
    except Exception:
        return False


def _empty() -> dict:
    return {"version": VERSION, "approvals": {}}


def _read() -> dict:
    """The record as it was last signed, or an empty one when it is missing, unsigned, edited or unreadable."""
    try:
        with open(record_path(), "rb") as f:
            data = f.read()
    except OSError:
        return _empty()
    if not _verified(data):
        return _empty()
    try:
        doc = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return _empty()
    if not isinstance(doc, dict) or not isinstance(doc.get("approvals"), dict):
        return _empty()
    return doc


def _signed_on_disk() -> bool:
    """Does the record on disk verify, as the one its writer last signed?"""
    try:
        with open(record_path(), "rb") as f:
            return _verified(f.read())
    except OSError:
        return False


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def approval(plugin: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The names the buyer approved for ``plugin``, and those of them the question warned look like keys or passwords;
    ((), ()) when there is no signed approval for it."""
    entry = _read()["approvals"].get(plugin)
    if not isinstance(entry, dict) or not _strings(entry.get("names")) or not _strings(entry.get("keys", [])):
        return (), ()
    return tuple(entry["names"]), tuple(entry.get("keys", []))


def held_back(name: str, keys) -> bool:
    """Whether an approved name is held back at startup: its value now looks like a key or a password, though the yes
    didn't warn of one (``keys``), because the value wasn't set there or didn't look like a key then."""
    return name not in keys and value_looks_like_a_key(os.environ.get(name))


def approved_for(plugin: str) -> tuple[str, ...]:
    """The approved names for ``plugin`` that may pass now: those the buyer approved, less any held back (held_back);
    () when there is no signed approval."""
    names, keys = approval(plugin)
    return tuple(name for name in names if not held_back(name, keys))


def _the_buyers_own():
    """The KeyRing's signing, once it is sure the change is the buyer's own: refuses, writing nothing, when a product's
    own code is calling or no person is at a real terminal (NotTheBuyer), and when the KeyRing's signing isn't set up
    (NotSigned). It never makes the signing key itself, which would leave the KeyRing's first run unable to sign its
    own files."""
    from coreforged_mcp import cfmcp_terminal
    from coreforged_mcp.cfmcp_docked import _a_products_own_call
    if _a_products_own_call() or not cfmcp_terminal._at_a_terminal():
        raise NotTheBuyer("only the buyer, at a real terminal, can change an approval")
    signing = _signing()
    try:
        ready = signing is not None and signing.signing_key(create=False) is not None \
            and signing._load_registry() is not None
    except Exception:
        ready = False
    if not ready:
        raise NotSigned("the KeyRing's signing isn't set up yet: start the gateway once, then run this again")
    return signing


def _write(doc: dict) -> None:
    """Write the record whole, in one replace, then sign it, but only for the buyer at a real terminal with the
    KeyRing's signing set up (_the_buyers_own), so no path writes a signed approval without them. The temp file is
    created for its owner alone (O_EXCL, 0o600), made the user's alone on Windows too (cfkr_crypto._restrict_or_raise),
    flushed, then moved into place. The record is registered with the signing only now, after the write, so what it
    signs is this write. Any failure leaves the old record as it was and raises."""
    from coreforged_mcp.plugins.keyring import cfkr_crypto
    signing = _the_buyers_own()
    path = record_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = json.dumps(doc, indent=2).encode("utf-8")  # the bytes written, and the only bytes signed
    tmp = f"{path}.{os.urandom(4).hex()}.new"
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        cfkr_crypto._restrict_or_raise(tmp)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    signing.register_target(IDENTITY, record_path, adopt=False)  # only this writer signs it
    try:  # only while the record on disk still holds what was written
        signing.record_write(path, data)
    except signing.ControlFileRefused:  # swapped in after the replace: nothing signed, so nothing in it counts
        raise RecordChangedWhileWritten("the approvals record changed on disk while it was being written, so it "
                                        "wasn't signed, and no "
                        "plugin's approval counts until you approve each one again") from None


@contextlib.contextmanager
def _changing():
    """Hold the record's lock (cfkr_crypto.store_lock, as the KeyRing's records are held) from the read to the signed
    write. Refuses first, writing nothing, as _the_buyers_own does, so a revoke with nothing to take back refuses
    too."""
    from coreforged_mcp.plugins.keyring import cfkr_crypto
    _the_buyers_own()
    with cfkr_crypto.store_lock(record_path()):
        yield


def approve(plugin: str, names, keys=()) -> None:
    """Record the buyer's yes for ``plugin`` and exactly ``names``, with ``keys``, those of them the question warned look
    like keys or passwords, and sign it. Only the terminal command calls this, after the yes. Raises OSError (NotSigned
    when the signing isn't set up) and writes nothing if it can't."""
    names = list(names)
    with _changing():
        doc = _read()
        doc["version"] = VERSION
        doc["approvals"][plugin] = {"names": names, "keys": [name for name in keys if name in names],
                                    "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        _write(doc)


def revoke(plugin: str) -> bool:
    """Take back the approval for ``plugin``. Returns whether there was a signed one."""
    with _changing():
        doc = _read()
        if plugin not in doc["approvals"]:
            if not _signed_on_disk():  # missing or unsigned: an empty record, signed, so one signed before can't return
                _write(_empty())
            return False
        del doc["approvals"][plugin]
        _write(doc)
        return True


# A value looks like a key or a password when it has one of the key shapes the boundary cuts, is a URL that carries a
# user and a password, or holds a long run of characters that looks random.
_URL_WITH_A_PASSWORD = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@")
_RUN = re.compile(r"[A-Za-z0-9+/=_-]{20,}")
_JOINS = re.compile(r"[+/=_-]+")


def _entropy(text: str) -> float:
    return -sum(n / len(text) * math.log2(n / len(text)) for n in (text.count(c) for c in set(text)))


def _looks_random(value: str) -> bool:
    """Whether ``value`` holds a run of 20 or more key characters whose parts that mix letters and digits come to 16
    or more characters, at 3.5 or more bits a character. Words joined by dashes, paths and plain web addresses don't."""
    for run in _RUN.findall(value):
        mixed = "".join(part for part in _JOINS.split(run)
                        if any(c.isdigit() for c in part) and any(c.isalpha() for c in part))
        if len(mixed) >= 16 and _entropy(mixed) >= 3.5:
            return True
    return False


def value_looks_like_a_key(value) -> bool:
    """Whether ``value``, a variable's value where it is known, looks like a key or a password."""
    if not isinstance(value, str) or not value:
        return False
    from coreforged_mcp.cfmcp_errors import _HEADER_SHAPE, _KEY_SHAPES
    # The header shape reads "Name: value" lines in output; on a bare value it takes a URL's scheme for a name.
    return (any(shape.search(value) for shape in _KEY_SHAPES if shape is not _HEADER_SHAPE)
            or bool(_URL_WITH_A_PASSWORD.search(value)) or _looks_random(value))
