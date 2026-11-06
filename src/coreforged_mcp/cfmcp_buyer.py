"""The buyer's own facts: one store on the buyer's computer that every product they own reads (HUMANGATE-279 S-06).

His D5 (2026-11-03): "One shared buyer file", structured to grow. It holds what a product learned from the buyer, so
a later product, or a bundle, reads it instead of asking again: discovery's answers first, and later a business plan,
patents or a logo brief, each a document of its own.

Where it lives, on the buyer's computer only (his D2), in ~/.coreforged/buyer/ (the folder 0o700, its files 0o600
where the platform allows):
- ``manifest.json``: {"version": 1, "documents": {<name>: {"file": "<name>.json", "added_by": <product>, "at": <utc>}}}
- ``<name>.json``: {"version": 1, "facts": {<key>: {"value": ..., "source": ..., "product": ..., "at": <utc>}}}

A product or bundle adds a document by recording into a new name: the manifest lists it, and nothing else changes, so
the shape never needs a migration. Each fact keeps where it came from (elicit, page or tty for the buyer's own answer,
discover for a product's own record), as gate verdicts do, and a reader may ask for it (``with_source``).

It fails safe, not stale (CipherWard, round 2b): a document is read and rewritten from itself alone, never from a
backup, so one that won't parse counts as unknown and the buyer is asked again. Writes are atomic, so a backup buys
nothing. Only the manifest, which holds no facts, may heal from its own backup.

What it never holds or does:
- No person's name (D4: roles only). Names, for a buyer who wants them kept, are Pinax's, later.
- Nothing from it is logged, put in a URL, sent to CoreForged or analytics, or returned in a reply to the AI: this
  module logs nothing, and no tool returns a fact. A product reads a fact to decide its own way, never to quote it.

Who reads it: ``facts_for`` is the one function a product reads through. It answers a product the buyer owns and
refuses any other caller (None). While a gateway serves in this process, a product the buyer owns is one the gateway
docked: a product's dock passes its licence check (load_gateway's check_plugin_license) or its claim (_dock_gate).
Outside a serving gateway, in the buyer's own terminal command or a product's code run for one call, a product
named in this module's list is served, since nothing else runs there. How far that holds: every plugin a gateway
docks runs in the gateway's own Python process, so a plugin that means to can open these files itself, or name
another product when it calls. This check keeps a product the buyer doesn't own from being served the buyer's facts
through the gateway; it doesn't fence a plugin that sets out to read around it. An at-rest key wouldn't fence it
either, because the key would sit in the same process. A product in a process of its own, which the gateway reaches
as a proxied plugin with its own principal, is what would close it. His KILL line (2026-11-03): if a third-party
plugin is ever allowed to dock, each product runs in its own program before it ships.
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
import time

from coreforged_mcp.cfmcp_gate import journey_lock, update_journey

# The gateway sets this as it starts serving (cfmcp_cli and cfmcp_gateway, before gateway.run()). load_gateway() alone
# never does, so a test that builds a gateway is still the buyer's own process here.
GATEWAY_SERVES = False

# The products that read the buyer's facts today. A product joins the list when it reads them; a name not on it is
# never served, and never names a document's owner.
PRODUCTS = ("digital-analytics", "paid-media")

BUYER_SOURCES = ("elicit", "page", "tty")  # the buyer's own channels

_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")  # a document's name: never a path, never a separator
_DEVICES = frozenset({"con", "nul", "aux", "prn"} | {f"com{i}" for i in range(10)} | {f"lpt{i}" for i in range(10)})
_cache: dict[str, tuple[int, int, dict]] = {}


def buyer_dir() -> str:
    """The store's folder, in the home of whoever runs this, read at each call."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", "buyer")


def _document_path(name: str) -> str:
    if (not isinstance(name, str) or not _NAME.fullmatch(name) or name == "manifest"
            or name.split(".")[0].casefold() in _DEVICES):
        raise ValueError("a document's name is lowercase letters, digits and hyphens, and not the manifest's or a "
                         "device's")
    return os.path.join(buyer_dir(), f"{name}.json")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _private(path: str, mode: int) -> None:
    """Make the folder or a file private to the buyer's account, where the platform allows it."""
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _read_strict(path: str) -> dict:
    """A document as it is on disk, or {} for one missing or unreadable: never its backup (fails safe, not stale)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _load(name: str) -> dict:
    """A document, read from itself alone. Writes are atomic, so a read needs no lock."""
    path = _document_path(name)
    try:
        stat = os.stat(path)
    except OSError:
        return {}
    cached = _cache.get(path)
    if cached and cached[:2] == (stat.st_mtime_ns, stat.st_size):
        return cached[2]
    data = _read_strict(path)
    _cache[path] = (stat.st_mtime_ns, stat.st_size, data)
    return data


def _write_document(path: str, data: dict) -> None:
    """Write a document atomically, private to the buyer's account, with no backup beside it."""
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(40):  # Windows refuses a replace while another reader has the file open
        try:
            os.replace(tmp, path)
            break
        except PermissionError:
            if attempt == 39:
                os.remove(tmp)
                raise
            time.sleep(0.05)
    _private(path, 0o600)


def _docked(product: str) -> bool:
    gateway = sys.modules.get("coreforged_mcp.cfmcp_gateway")
    status = getattr(gateway, "_plugin_status", None)
    entry = status.get(product) if isinstance(status, dict) else None
    return isinstance(entry, dict) and entry.get("status") == "docked"


def owned(product: str) -> bool:
    """Whether ``product`` is one the buyer owns, as far as this process can tell (the module docstring says how far)."""
    if product not in PRODUCTS:
        return False
    return _docked(product) if GATEWAY_SERVES else True


def facts_for(product: str, document: str, *, with_source: bool = False, with_time: bool = False) -> dict | None:
    """The one way a product reads the buyer's facts: {key: value} from ``document`` for a product the buyer owns, or,
    with ``with_source``, {key: {"value", "source"}}, so a reader can honour only the buyer's own answer. None for any
    other caller. A document not written yet, or one that won't parse, is {}."""
    if not owned(product):
        return None
    facts = _load(document).get("facts")
    if not isinstance(facts, dict):
        return {}
    if with_source or with_time:  # with_time adds when each fact was recorded (S-07 rounds 6 and 6b)
        return {key: {"value": fact.get("value"), **({"source": fact.get("source")} if with_source else {}),
                      **({"at": fact.get("at")} if with_time else {})}
                for key, fact in facts.items() if isinstance(fact, dict)}
    return {key: fact.get("value") for key, fact in facts.items() if isinstance(fact, dict)}


def record(document: str, key: str, value, *, source: str | None, product: str) -> None:
    """Record one fact in ``document``: the buyer's own answer through their channel, or a product's own record. The
    manifest lists the document from its first fact on. ``product`` names the product whose question it answered, and
    must be on the list. The document is locked, read from itself alone and written atomically (a corrupt one starts
    fresh rather than from its backup); the manifest heals from its own backup, as journeys do."""
    path = _document_path(document)
    if product not in PRODUCTS:
        raise ValueError("only a product on the list records a buyer's fact")
    if not isinstance(key, str) or not key:
        raise ValueError("a fact needs a key")
    folder = buyer_dir()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    _private(folder, 0o700)
    at = _now()
    with journey_lock(path):
        for leftover in glob.glob(glob.escape(path) + ".*.tmp"):  # a crashed write's; none is live under the lock
            try:
                os.remove(leftover)
            except OSError:
                pass
        state = _read_strict(path)
        facts = state.get("facts") if isinstance(state.get("facts"), dict) else {}
        facts[key] = {"value": value, "source": source, "product": product, "at": at}
        _write_document(path, {**state, "version": state.get("version", 1), "facts": facts})

    def _listed(manifest: dict) -> dict:
        documents = manifest.get("documents") if isinstance(manifest.get("documents"), dict) else {}
        documents.setdefault(document, {"file": f"{document}.json", "added_by": product, "at": at})
        return {**manifest, "version": manifest.get("version", 1), "documents": documents}

    manifest_path = os.path.join(folder, "manifest.json")
    update_journey(manifest_path, _listed)
    _private(manifest_path, 0o600)


def under_coreforged(path: str) -> bool:
    """Whether ``path``, once resolved (its "..", its links and its case), lies inside ~/.coreforged, where the
    buyer's own files are kept: this store and the products' journeys. A path that won't resolve counts as inside."""
    root = os.path.join(os.path.expanduser("~"), ".coreforged")
    try:
        resolved = os.path.realpath(os.path.abspath(os.path.expanduser(path)))
        real_root = os.path.realpath(root)
    except (OSError, ValueError, TypeError):
        return True
    folded, top = resolved.casefold(), real_root.rstrip("\\/").casefold()
    if folded == top or folded.startswith(top + os.sep) or folded.startswith(top + "/"):
        return True
    if not os.path.exists(real_root):
        return False
    current = resolved
    while True:  # a case-blind file system or a link the names don't show: compare the folders themselves
        try:
            if os.path.exists(current) and os.path.samefile(current, real_root):
                return True
        except OSError:
            pass
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent
