"""The buyer's approval of the variables a proxied plugin's manifest names to pass through ("env_passthrough").

The buyer gives it once, in their own terminal, before the gateway starts: `coreforged-mcp passthrough approve <plugin>`
shows the names and records their yes for that exact list, and `coreforged-mcp passthrough revoke <plugin>` takes it
back. Only that command writes an approval, and only after a real terminal's yes; no tool, no menu and no environment
variable can write or widen one. The gateway's startup dock reads it: a name passes only if the manifest lists it, the
approval holds it, it is set, and it is past the deny list, the name check and the cap (cfmcp_gateway._passthrough_names).

The record is ~/.coreforged/passthrough_approvals.json, written owner-only: a new file created with O_EXCL at 0o600,
flushed and moved into place. It is never written in a package or plugin folder.
"""

import contextlib
import datetime
import json
import math
import os
import re

RECORD_NAME = "passthrough_approvals.json"
VERSION = 1


def record_path() -> str:
    """Where the approvals are kept, worked out when called: the user's own CoreForged folder."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", RECORD_NAME)


def _read() -> dict:
    try:
        with open(record_path(), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {"version": VERSION, "approvals": {}}
    if not isinstance(doc, dict) or not isinstance(doc.get("approvals"), dict):
        return {"version": VERSION, "approvals": {}}
    return doc


def approved_for(plugin: str) -> tuple[str, ...]:
    """The names the buyer approved for ``plugin``, as they approved them; () when there is no approval, or the record
    can't be read. Nothing but the record decides it."""
    entry = _read()["approvals"].get(plugin)
    names = entry.get("names") if isinstance(entry, dict) else None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        return ()
    return tuple(names)


def _write(doc: dict) -> None:
    """Write the record whole, in one replace: a new temp file created for its owner alone (O_EXCL, 0o600), made the
    user's alone on Windows too (cfkr_crypto._restrict_or_raise, as the KeyRing's master key is), flushed, then moved
    into place. Any failure leaves the old record as it was and raises."""
    from coreforged_mcp.plugins.keyring import cfkr_crypto
    path = record_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.urandom(4).hex()}.new"
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        cfkr_crypto._restrict_or_raise(tmp)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def approve(plugin: str, names) -> None:
    """Record the buyer's yes for ``plugin`` and exactly ``names``. Only the terminal command calls this, after the yes."""
    doc = _read()
    doc["version"] = VERSION
    doc["approvals"][plugin] = {"names": list(names), "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    _write(doc)


def revoke(plugin: str) -> bool:
    """Take back the approval for ``plugin``. Returns whether there was one."""
    doc = _read()
    if plugin not in doc["approvals"]:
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
    from coreforged_mcp.cfmcp_errors import _KEY_SHAPES
    return (any(shape.search(value) for shape in _KEY_SHAPES) or bool(_URL_WITH_A_PASSWORD.search(value))
            or _looks_random(value))
