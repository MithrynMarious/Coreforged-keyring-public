"""The buyer's own facts: one store on the buyer's computer that every product they own reads (HUMANGATE-279 S-06).

His D5 (2026-11-03): "One shared buyer file", structured to grow. It holds what a product learned from the buyer, so
a later product, or a bundle, reads it instead of asking again: discovery's answers first, and later a business plan,
patents or a logo brief, each a document of its own.

Where it lives, on the buyer's computer only (his D2), in ~/.coreforged/buyer/:
- ``manifest.json``: {"version": 1, "documents": {<name>: {"file": "<name>.json", "added_by": <product>, "at": <utc>}}}
- ``<name>.json``: {"version": 1, "facts": {<key>: {"value": ..., "source": ..., "product": ..., "at": <utc>}}}

A product or bundle adds a document by recording into a new name: the manifest lists it, and nothing else changes, so
the shape never needs a migration. Each fact keeps where it came from (elicit, page or tty for the buyer's own answer,
discover for a product's own record, journey for one carried over from an old journey), as gate verdicts do.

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
as a proxied plugin with its own principal, is what would close it.
"""
from __future__ import annotations

import os
import re
import sys
import time

from coreforged_mcp.cfmcp_gate import read_journey_unlocked, update_journey

# The gateway sets this as it starts serving (cfmcp_cli and cfmcp_gateway, before gateway.run()). load_gateway() alone
# never does, so a test that builds a gateway is still the buyer's own process here.
GATEWAY_SERVES = False

# The products that read the buyer's facts today. A product joins the list when it reads them; a name not on it is
# never served, and never names a document's owner.
PRODUCTS = ("digital-analytics", "paid-media")

_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")  # a document's name: never a path, never a separator
_cache: dict[str, tuple[int, int, dict]] = {}


def buyer_dir() -> str:
    """The store's folder, in the home of whoever runs this, read at each call."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", "buyer")


def _document_path(name: str) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name) or name == "manifest":
        raise ValueError("a document's name is lowercase letters, digits and hyphens, and not the manifest's")
    return os.path.join(buyer_dir(), f"{name}.json")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _load(name: str) -> dict:
    """A document as it is on disk, or {} for one not written yet. Writes are atomic, so a read needs no lock."""
    path = _document_path(name)
    try:
        stat = os.stat(path)
    except OSError:
        return {}
    cached = _cache.get(path)
    if cached and cached[:2] == (stat.st_mtime_ns, stat.st_size):
        return cached[2]
    data = read_journey_unlocked(path)
    data = data if isinstance(data, dict) else {}
    _cache[path] = (stat.st_mtime_ns, stat.st_size, data)
    return data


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


def facts_for(product: str, document: str) -> dict | None:
    """The one way a product reads the buyer's facts: {key: value} from ``document`` for a product the buyer owns, None
    for any other caller. A document not written yet is {}."""
    if not owned(product):
        return None
    facts = _load(document).get("facts")
    if not isinstance(facts, dict):
        return {}
    return {key: fact.get("value") for key, fact in facts.items() if isinstance(fact, dict)}


def record(document: str, key: str, value, *, source: str | None, product: str) -> None:
    """Record one fact in ``document``: the buyer's own answer through their channel, a product's own record, or one
    carried over from an old journey. The manifest lists the document from its first fact on. ``product`` names the
    product whose question it answered, and must be on the list. Writes are locked and atomic, as journeys' are."""
    path = _document_path(document)
    if product not in PRODUCTS:
        raise ValueError("only a product on the list records a buyer's fact")
    if not isinstance(key, str) or not key:
        raise ValueError("a fact needs a key")
    os.makedirs(buyer_dir(), exist_ok=True)
    at = _now()

    def _fact(state: dict) -> dict:
        facts = state.get("facts") if isinstance(state.get("facts"), dict) else {}
        facts[key] = {"value": value, "source": source, "product": product, "at": at}
        return {**state, "version": state.get("version", 1), "facts": facts}

    def _listed(manifest: dict) -> dict:
        documents = manifest.get("documents") if isinstance(manifest.get("documents"), dict) else {}
        documents.setdefault(document, {"file": f"{document}.json", "added_by": product, "at": at})
        return {**manifest, "version": manifest.get("version", 1), "documents": documents}

    update_journey(path, _fact)
    update_journey(os.path.join(buyer_dir(), "manifest.json"), _listed)
