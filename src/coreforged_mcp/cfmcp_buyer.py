"""The buyer's own facts: one store on the buyer's computer that every product they own reads.

One shared buyer file, structured to grow. It holds what a product learned from the buyer, so
a later product, or a bundle, reads it instead of asking again: discovery's answers first, then a business plan's, and
later patents or a logo brief, each a document of its own.

The business plan's document is ``business-plan`` (PLAN). Choices stay in the file, words go by
card, and any product the buyer owns may write it. So it holds the plan's five choice answers and nothing else
(PLAN_CHOICES): ``record`` takes there only those keys, each with one of its own choices, and no free text, brand term
or competitor's name can enter it. The plan's words reach the other products by its Brand Card. Five products may read
the document: the business plan, Paid Media, Financial Foundation, Digital Analytics and EOM. None reads it yet, and
each starts to read it when its own part of the feed is built. ``buyer_answer`` is the one shared way to read a single
answer from it.

Where it lives, on the buyer's computer only, in ~/.coreforged/buyer/ (the folder 0o700, its files 0o600
where the platform allows):
- ``manifest.json``: {"version": 1, "documents": {<name>: {"file": "<name>.json", "added_by": <product>, "at": <utc>}}}
- ``<name>.json``: {"version": 1, "facts": {<key>: {"value": ..., "source": ..., "product": ..., "at": <utc>}}}

A product or bundle adds a document by recording into a new name: the manifest lists it, and nothing else changes, so
the shape never needs a migration. Each fact keeps where it came from (elicit, page or tty for the buyer's own answer,
scan for a product's own record: the sources ``record`` takes, RECORD_SOURCES), as gate verdicts do, and a reader may
ask for it (``with_source``).

It fails safe, not stale: a document is read and rewritten from itself alone, never from a
backup, so one that won't parse counts as unknown and the buyer is asked again. Writes are atomic, so a backup buys
nothing. Only the manifest, which holds no facts, may heal from its own backup.

What it never holds or does:
- No person's name (roles only). Names, for a buyer who wants them kept, are Pinax's, later.
- Nothing from it is logged, put in a URL, sent to CoreForged or analytics, or returned in a reply to the AI: this
  module logs nothing, and no tool returns a fact. A product reads a fact to decide its own way, never to quote it.

Who reads it: ``facts_for`` is the one function a product reads through. It answers a product the buyer owns and
refuses any other caller (None). While a gateway serves in this process, a product the buyer owns is a CoreForged kit
the gateway docked (cfmcp_kit_signature's is_kit). Once a release key is pinned (cfmcp_kit_signature's enforcing, as in
every shipped wheel), a kit's dock checks its signature, and it passes its licence check (load_gateway's
check_plugin_license) or its claim (_dock_gate). A development build has no key pinned and docks a kit unchecked, with a
warning, so there a plugin that took a kit's name is still served. A name on this module's list that isn't a kit yet is
never served while a gateway serves, docked or not, because nothing checks a plugin that only takes the name. Today
every name on the list is a kit: each is in the gateway's product table.
Outside a serving gateway, in the buyer's own terminal command or a product's code run for one call, a product
named in this module's list is served, since nothing else runs there. How far that holds: every plugin a gateway
docks runs in the gateway's own Python process, so a plugin that means to can open these files itself, or name
another product when it calls. This check keeps a product the buyer doesn't own from being served the buyer's facts
through the gateway; it doesn't fence a plugin that sets out to read around it. An at-rest key wouldn't fence it
either, because the key would sit in the same process. A product in a process of its own, which the gateway reaches
as a proxied plugin with its own principal, is what would close it. The kill condition: if a third-party
plugin is ever allowed to dock, each product runs in its own program before it ships.

What a product may ask besides an answer: ``marks_for`` says who recorded each key, through which channel and when, and never the
answer, for the same callers as ``facts_for``. cfmcp_on_record builds from it the one reply that tells a product what the buyer
has already said, so that it asks only what is new.
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
import time

from coreforged_mcp.cfmcp_gate import journey_lock, update_journey
from coreforged_mcp.cfmcp_kit_signature import is_kit

# The gateway sets this as it starts serving (cfmcp_cli and cfmcp_gateway, before gateway.run()). load_gateway() alone
# never does, so a test that builds a gateway is still the buyer's own process here.
GATEWAY_SERVES = False

# The products that read or write the buyer's facts. A product joins the list when it reads them; a name not on it is
# never served, and never names a document's owner. EOM, Business Plan and Financial Foundation join to read the
# business plan's document (PLAN, below), which any product on the list may write. While a gateway serves, a name is
# also served only if it is a CoreForged kit (``owned``), which every name on the list is today.
PRODUCTS = ("digital-analytics", "paid-media", "eom", "business-plan", "financial-foundation")

# The business plan's document: its name, and the whole of what may be in it. Every product imports these two, so the
# writer and every reader share one definition. Choices only, never words: brand terms can carry a person's name, and
# this module never hands a fact back to the AI.
PLAN = "business-plan"
PLAN_CHOICES: dict[str, tuple[str, ...]] = {
    "business_goal": ("sale", "lead", "install"),
    "business_type": ("lead_gen", "ecommerce", "app"),
    "entity_formed": ("yes", "no"),
    "financial_statements": ("yes", "no"),
    "seeking_funding": ("yes", "no"),
}

BUYER_SOURCES = ("elicit", "page", "tty", "chat")  # the buyer's own channels; "chat" is their words typed in the AI chat,
# passed on as typed (cfmcp_gate.walk_gate's owner_words). The gateway can't see the chat, so a reader that wants only a
# channel the gateway saw itself can leave it out: facts_for(with_source=True) says which one each fact came through.
# Every source ``record`` takes: the buyer's own channels, and "scan", a product's own record that is not the buyer's
# (DAM's site scan clears what it found, so each asks again). A caller that records with another source adds it here.
RECORD_SOURCES = (*BUYER_SOURCES, "scan")

_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")  # a document's name: never a path, never a separator
_DEVICES = frozenset({"con", "nul", "aux", "prn"} | {f"com{i}" for i in range(10)} | {f"lpt{i}" for i in range(10)})
_cache: dict[str, tuple[int, int, dict]] = {}


def buyer_dir() -> str:
    """The store's folder, in the home of whoever runs this, read at each call."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", "buyer")


def _document_path(name: str) -> str:
    # Exactly str: a subclass can answer == as it likes, while the path below is built from its text.
    if (type(name) is not str or not _NAME.fullmatch(name) or name == "manifest"
            or name.split(".")[0].casefold() in _DEVICES):
        raise ValueError("a document's name is plain text in lowercase letters, digits and hyphens, and not the "
                         "manifest's or a device's")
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
    _cache.pop(path, None)  # a rewrite of the same size, in the same filesystem tick as the file it replaced, must not be read as that file
    _private(path, 0o600)


def _docked(product: str) -> bool:
    gateway = sys.modules.get("coreforged_mcp.cfmcp_gateway")
    status = getattr(gateway, "_plugin_status", None)
    entry = status.get(product) if isinstance(status, dict) else None
    return isinstance(entry, dict) and entry.get("status") == "docked"


def owned(product: str) -> bool:
    """Whether ``product`` is one the buyer owns, as far as this process can tell (the module docstring says how far).
    While a gateway serves, that is a CoreForged kit on the list that the gateway docked: a name that is only on the
    list, such as a plugin that took the name of a product that isn't a kit yet, is not owned. Otherwise any name on
    the list is."""
    if product not in PRODUCTS:
        return False
    return (_docked(product) and is_kit(product)) if GATEWAY_SERVES else True


def _a_plan_choice(key, fact) -> bool:
    """Whether a stored fact is one the business plan's document serves: a key of PLAN_CHOICES whose value is one of
    that key's choices. Anything else in the file, free text written before this check or by hand included, is not."""
    return key in PLAN_CHOICES and isinstance(fact, dict) and fact.get("value") in PLAN_CHOICES[key]


def facts_for(product: str, document: str, *, with_source: bool = False, with_time: bool = False) -> dict | None:
    """The one way a product reads the buyer's facts: {key: value} from ``document`` for a product the buyer owns, or,
    with ``with_source``, {key: {"value", "source"}}, so a reader can honour only the buyer's own answer. None for any
    other caller, and for a document that isn't exactly ``str``. A document not written yet, or one that won't parse,
    is {}. In the business plan's document it serves only the plan's own keys, each with one of its choices; whatever
    else the file holds is left out of the answer and left in the file."""
    if type(document) is not str or not owned(product):
        return None
    facts = _load(document).get("facts")
    if not isinstance(facts, dict):
        return {}
    if document == PLAN:
        facts = {key: fact for key, fact in facts.items() if _a_plan_choice(key, fact)}
    if with_source or with_time:  # with_time adds when each fact was recorded
        return {key: {"value": fact.get("value"), **({"source": fact.get("source")} if with_source else {}),
                      **({"at": fact.get("at")} if with_time else {})}
                for key, fact in facts.items() if isinstance(fact, dict)}
    return {key: fact.get("value") for key, fact in facts.items() if isinstance(fact, dict)}


def fact_stamps(product: str, document: str) -> dict | None:
    """{key: (when it was recorded, how many times it has been recorded)} for each fact in ``document``, for a product the buyer owns, else None. A reader that must tell one
    recording of an answer from another, even when the answer is the same and the second is too (a change and the change back), reads this and not the value."""
    if type(document) is not str or not owned(product):
        return None
    facts = _load(document).get("facts")
    if not isinstance(facts, dict):
        return {}
    return {key: (fact.get("at"), fact.get("rev") if type(fact.get("rev")) is int else 0) for key, fact in facts.items() if isinstance(fact, dict)}


def buyer_answer(product: str, document: str, key: str) -> str | None:
    """The buyer's own answer to one question, or None, and then a reader asks. It reads through ``facts_for``, so only
    a product the buyer owns is served. A fact counts only when its source is one of the buyer's own channels
    (BUYER_SOURCES), never a product's own record such as one the AI typed, and, in the business plan's document, only
    when its value is one of the key's choices (PLAN_CHOICES). A fact not recorded yet, a document that won't parse and
    a value no question offers all come back None, and so does a document or key that isn't exactly ``str``. A reader
    decides with the answer; it never quotes it."""
    if type(document) is not str or type(key) is not str:  # a subclass can answer == as it likes
        return None
    fact = (facts_for(product, document, with_source=True) or {}).get(key)
    if not isinstance(fact, dict) or fact.get("source") not in BUYER_SOURCES:
        return None
    value = fact.get("value")
    if document == PLAN and value not in PLAN_CHOICES.get(key, ()):
        return None
    return value


_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")  # what ``record`` writes as a fact's time (``_now``)


def _answered(document: str, key, fact) -> bool:
    """Whether a stored fact is an answer: a record with a value that is not None and not blank. None is how a product
    clears an answer so that it is asked again (DAM's scan does), and a blank is no answer. In the business plan's
    document it is also one of the key's own choices, as ``facts_for`` serves it."""
    if document == PLAN:
        return _a_plan_choice(key, fact)
    if not isinstance(fact, dict):
        return False
    value = fact.get("value")
    return value is not None and not (isinstance(value, str) and not value.strip())


def marks_for(product: str, document: str) -> dict | None:
    """Who recorded each answer in ``document``, through which channel and when, and never the answer itself:
    {key: {"product", "source", "at"}}. It answers a product the buyer owns and refuses any other caller (None), as
    ``facts_for`` does; a document not written yet, or one that won't parse, is {}. A key holding no answer (cleared,
    blank, or in the business plan's document not one of its choices) is left out. Each mark is one of the store's closed
    names, never the file's own text: the product is on PRODUCTS, the source is None or one of RECORD_SOURCES, and the
    time is the form ``record`` writes; anything else, a hand edit included, is None. So a reply built from these marks
    carries no part of an answer, whatever the file holds."""
    if type(document) is not str or not owned(product):
        return None
    facts = _load(document).get("facts")
    if not isinstance(facts, dict):
        return {}
    marks = {}
    for key, fact in facts.items():
        if not _answered(document, key, fact):
            continue
        who, source, at = fact.get("product"), fact.get("source"), fact.get("at")
        marks[key] = {"product": who if type(who) is str and who in PRODUCTS else None,
                      "source": source if type(source) is str and source in RECORD_SOURCES else None,
                      "at": at if type(at) is str and _STAMP.fullmatch(at) else None}
    return marks


def record(document: str, key: str, value, *, source: str | None, product: str) -> None:
    """Record one fact in ``document``: the buyer's own answer through their channel, or a product's own record. The
    manifest lists the document from its first fact on. ``product`` names the product whose question it answered, and
    must be on the list. ``source`` is where the fact came from: None, or one of RECORD_SOURCES. The document is locked,
    read from itself alone and written atomically (a corrupt one starts fresh rather than from its backup); the manifest
    heals from its own backup, as journeys do. In the business plan's document (PLAN) it refuses a key that isn't one of
    PLAN_CHOICES and a value that isn't one of that key's choices, a blank included, and its reply quotes neither: no
    free text enters the document, and no blank replaces an answer. The document, the key, the product and the source
    (when it is not None), and in the plan the value too, must be exactly ``str``: a subclass can answer ``==`` as it
    likes while its text, which is what the path and the file take, says another thing. A refusal quotes nothing it was
    given."""
    path = _document_path(document)  # refuses a document that isn't exactly str, before a path is built from it
    if type(product) is not str or product not in PRODUCTS:
        raise ValueError("only a product on the list records a buyer's fact")
    if source is not None and (type(source) is not str or source not in RECORD_SOURCES):
        raise ValueError("a fact's source is one of the channels this module records")
    if type(key) is not str or not key:
        raise ValueError("a fact needs a key")
    if document == PLAN and (type(value) is not str or key not in PLAN_CHOICES or value not in PLAN_CHOICES[key]):
        raise ValueError("the business plan's document holds only its own questions' choices")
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
        earlier = facts.get(key)
        rev = (earlier["rev"] if isinstance(earlier, dict) and type(earlier.get("rev")) is int else 0) + 1  # how many times this fact has been recorded
        facts[key] = {"value": value, "source": source, "product": product, "at": at, "rev": rev}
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
