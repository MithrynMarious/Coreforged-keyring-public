"""The products the buyer docks: ~/.coreforged/docked.json. No gateway docks from it at start any more, since a product
docks when a task needs it, but a claim and the menu's Dock and Undock still write it.

The file is {"version": 2, "dock": ["digital-analytics", "paid-media"]}, the plugin names of the products to dock, in
the order they joined. A claim adds its product (add_docked) and undocking removes it (remove_docked). Each write goes
through a temporary file of its own in ~/.coreforged and one replace, so a reader never sees half a file. The file
holds product names and nothing else.

Any program running as the buyer can write the file, so read_docked takes it as untrusted input. A file over MAX_BYTES,
one that isn't JSON or nests too deep, and one that isn't version 2 with a list to dock count as an empty list. An entry
that isn't exactly the plugin name of a product this gateway knows, is the KeyRing (which docks whatever the list
says), repeats an earlier entry or comes after the first MAX_ENTRIES is skipped. Each skip comes back as a short reason
that names the entry by its place and never quotes the file or names a path.

A write keeps each entry shaped like a plugin name, so a product that only a newer gateway knows stays listed for that
gateway, and drops the rest. It refuses a file a newer gateway wrote, and a list that already holds MAX_ENTRIES names.

A gateway, the command line and another client's gateway can each read or write the file at the same moment, so every
read and every read-and-write holds an OS lock on docked.json.lock beside it.

The user's standing yes, ~/.coreforged/agent_dock.json, is kept the same way, by the same code: {"version": 2,
"products": {"paid-media": {"since": "2026-10-18T19:35:03+00:00", "by": "menu"}}}, each product the agent may dock with
no question (cfmcp_gateway._dock_by_name), since when, in UTC to the second, and how the yes was given: typed at a
terminal ("terminal", or "terminal-once" for one dock), or, for a yes given before this version, by the menu's old
switch ("menu") or in the client's old dialog ("elicitation"), which count once the buyer keeps them (keep_held).
read_standing (the names) and read_standing_records (with since and by) read it afresh each time, and only
allow_at_a_terminal, allow and disallow write it, each with a line in the KeyRing's ledger: the same lock, temporary
file and replace, size cap and entry rules as docked.json's, an entry only a newer gateway knows kept, a newer gateway's
file never written over (_FORMS says which file is which and how its entries are held). Every claim counts as the yes (S-34): a claimed product docks at start unless the
buyer's switch turned it off, which is a record of its own (OFF) that only the buyer's On in the menu takes away (clear_off), never a claim. allow refuses a product's own code (_a_products_own_call), so no product gives
itself or another one a yes; disallow only takes a yes away, so anyone may. allow writes its ledger line first and the
yes only once the line is written, so a yes with no line behind it was written past the gateway (no line, no yes).
"""
# debt: written, and read by no start, which docks what is claimed, installed and switched on (S-34) | revisit: when a product uninstalls after its job and leaves its skills behind
import contextlib
import datetime
import hmac
import json
import logging
import os
import re
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable

from coreforged_mcp import cfmcp_principal  # by this one name, as the gateway and the KeyRing import it: one variable
from coreforged_mcp.cfmcp_product_install import _PLUGIN_NAME, _PRODUCTS

log = logging.getLogger("coreforged")

FILE_NAME = "docked.json"
VERSION = 2
STANDING_FILE = "agent_dock.json"
# 2 since its products became records. The first builds wrote a list and then the records, both at
# version 1, so a gateway that wrote the list now refuses this file as newer rather than writing its list over the
# records. Neither shipped, so a file at version 1 is no standing yes.
STANDING_VERSION = 2
MAX_BYTES = 16 * 1024
MAX_ENTRIES = 64
# Each file of products kept here, by its name: the version it is written at, the key that holds its entries, and what
# holds them, a list of names (docked.json) or an object of each name's record (agent_dock.json).
_FORMS = {FILE_NAME: (VERSION, "dock", list), STANDING_FILE: (STANDING_VERSION, "products", dict)}
# How a standing yes is given, the "by" of its record and of its ledger line. "menu" and "elicitation" are yeses given
# before this version, by the menu's old switch or a "from now on" in the client's old dialog, and they count once the
# buyer keeps them (keep_held). "terminal" and "terminal-once": a yes the person typed at a real console
# (cfmcp_dock_request), standing or for one dock. A record may carry "until", the time it ends by the system clock.
# "claim": the yes a claim in the menu gives its product (cfmcp_product_pipeline._keep_the_yes), the buyer's own.
STANDING_BY = ("menu", "elicitation", "terminal", "terminal-once", "claim")
# The "by" of the record the buyer's switch leaves when it turns a claimed product off (turn_off). It is no yes, since it
# isn't one of STANDING_BY, so a gateway that doesn't know it reads it as nothing.
OFF = "off"
_SINCE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00")  # UTC, to the second, as allow writes it
# The package each product's modules dock in (cfmcp_gateway._product_package): a frame of code from one is a product's.
_PRODUCT_PACKAGE = "_coreforged_product_"
_KEYRING_MODULE = "_coreforged_plugin_keyring"  # the docked KeyRing, which keeps the ledger

_LOCK_WAIT = 10.0  # seconds a read or a write waits for another; each holds the lock for one read and one replace
_LOCK_POLL = 0.05
_REPLACE_TRIES = 20  # of 0.05 s each, on Windows only (see _replace)

# Why a file counts as an empty list, by the code _load gives.
_FILE_REASONS = {
    "not_a_file": "not a file",
    "too_big": f"over {MAX_BYTES // 1024} KiB",
    "too_deep": "nested too deep",
    "not_json": "not JSON",
    "newer": "written by a newer gateway; update this one",
    "not_version": f"not version {VERSION}",
    "no_list": "no list to dock",
}


class DockedListRefused(Exception):
    """A write to docked.json that was refused, with nothing written. ``code`` says why: "newer" for a file a newer
    gateway wrote, "full" for a list that already holds MAX_ENTRIES names, "busy" when another program kept the lock
    for _LOCK_WAIT seconds, or "held" when the standing yes holds yeses no yes signed (held_standing)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class StandingYesRefused(Exception):
    """A change to the standing yes that was refused, with nothing written. ``code`` says why: "not_the_users" when a
    product's own code asked allow (_a_products_own_call), "no_ledger" when allow's line in the ledger couldn't be
    written first, else as DockedListRefused's: "newer", "full" or "busy"."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def read_docked() -> tuple[list[str], list[str]]:
    """The products docked.json lists, as plugin names in its order, and a short reason for each entry it skipped.

    Never raises. No file is an empty list with nothing skipped. A file that can't be used as a whole is an empty list
    and one reason ("not JSON"); a skipped entry's reason starts with its place ("entry 3: no such product").
    """
    try:
        return _read(_path())
    except Exception as error:  # whatever is wrong with the file, the gateway still starts
        return [], [f"couldn't be read ({type(error).__name__})"]


def add_docked(name: str) -> bool:
    """Add ``name``, a product's plugin name, at the end of the list. Returns whether the list changed: False when it
    was there already.

    Raises ValueError for a name that isn't the plugin name of a product the list can hold (the KeyRing isn't one),
    DockedListRefused as its codes say, and OSError when the file can't be written. Nothing is written then.
    """
    return _add(FILE_NAME, name)


def remove_docked(name: str) -> bool:
    """Take ``name``, a product's plugin name, off the list. Returns whether the list changed: False when it wasn't
    there. Raises as add_docked does."""
    return _remove(FILE_NAME, name)


def read_standing(wait: float | None = None) -> tuple[list[str], str | None]:
    """The products the user's standing yes covers, by plugin name in the file's order, read afresh, and None; or no
    names and a code for why the file can't be used whole, as read_standing_records says. Never raises."""
    records, problem = (read_standing_records() if wait is None else read_standing_records(wait))
    return list(records), problem


def read_standing_records(wait: float | None = None) -> tuple[dict[str, dict], str | None]:
    """The user's standing yes, read afresh under the lock: each product it covers, by plugin name in the file's order,
    with its record, {"since", "by"}, and None; or nothing and a code for why the file can't be used whole
    (_FILE_REASONS's codes, "locked" or "unreadable"; "no_list" when its products aren't an object of records), which
    counts as no standing yes. No file is nothing and None. An entry counts only when its name is exactly a product's
    plugin name and its record is one allow writes: since in UTC to the second, and by one of STANDING_BY. Any other
    entry is passed over. Never raises, and nothing of it is kept. ``wait`` is how long it waits for another's
    lock, _LOCK_WAIT when None.

    It reads through the lock and the load docked.json's readers are bound to, under their own names (_lock_beside,
    _load_file), so docked.json's readers (read_docked, _read, _load, _kept, _locked) are only ever asked about
    docked.json while the gateway starts and reports, and a check that it never reads docked.json then watches that
    file alone (tests/test_s21_on_demand.py)."""
    path = _path(STANDING_FILE)
    try:
        if not os.path.lexists(path):
            return {}, None
        read: list = []
        with _lock_beside(path, wait):
            data, problem = _load_file(path, read)
    except DockedListRefused:
        return {}, "locked"
    except Exception:  # whatever is wrong with the file, it is no standing yes
        return {}, "unreadable"
    if problem:
        return {}, problem
    if not _standing_verifies(path, read[0]):  # the very bytes parsed: no yes signed them: edited on disk, planted, or from before this version (held)
        return {}, "unreadable"
    return _records_in(data), None


def _records_in(data: dict) -> dict[str, dict]:
    """The standing yes's records in ``data``, a file of it loaded whole: each product it covers, by plugin name in its
    order, whose record is one allow writes and whose time isn't up."""
    holds = _products()[0]
    found = {}
    for name, record in list(data[_FORMS[STANDING_FILE][1]].items())[:MAX_ENTRIES]:
        if name in holds and _a_record(record) and not _ran_out(record.get("until")):
            found[name] = {"since": record["since"], "by": record["by"],
                           **({"until": record["until"]} if record.get("until") else {})}
    return found


def held_standing(wait: float | None = None) -> dict[str, dict]:
    """The standing yeses that are held: those in a file of the standing yes that no yes signed, as one found at the
    KeyRing's first run (a yes given before this version, or a file planted before then), by plugin name with their
    records. They never count. Status lists them until the buyer keeps them in their own terminal (keep_held,
    `coreforged-mcp dock-keep`) or clears them (clear_held, `coreforged-mcp dock-clear`). Nothing when the file is
    signed, missing, or can't be used whole. Never raises. ``wait`` is as read_standing_records's."""
    path = _path(STANDING_FILE)
    try:
        if not os.path.lexists(path):
            return {}
        with _lock_beside(path, wait):
            return _held_in(path)
    except Exception:
        return {}


def _held_in(path: str) -> dict[str, dict]:
    """held_standing's records, read under the lock the caller holds."""
    return _held_and_carried(path)[0]


def _held_and_carried(path: str) -> tuple[dict[str, dict], dict[str, dict]]:
    """The held yeses (_held_in) and every record a keep or a clear carries on whole (_carried_in) of the file at
    ``path``, read under the lock the caller holds: both empty when nothing is held."""
    if not os.path.lexists(path):
        return {}, {}
    read: list = []
    data, problem = _load_file(path, read)
    if problem or _standing_verifies(path, read[0]):
        return {}, {}
    return _records_in(data), _carried_in(data)


def _carried_in(data: dict) -> dict[str, dict]:
    """The records of a standing file loaded whole that dock-keep and dock-clear carry on as they are, since they are the
    buyer's own switch and not held yeses (S-34): each off (OFF), and each yes allow writes, with
    the mark was_off a yes for one dock carries over an off, and its time. A name that isn't a product's, an entry that
    is neither and a yes whose time is up are passed over, as _records_in passes them."""
    holds = _products()[0]
    found = {}
    for name, record in list(data[_FORMS[STANDING_FILE][1]].items())[:MAX_ENTRIES]:
        if name not in holds:
            continue
        if _an_off(record):
            found[name] = {"since": record["since"], "by": OFF, **_off_marks(record)}
        elif _a_record(record) and not _ran_out(record.get("until")):
            found[name] = {"since": record["since"], "by": record["by"],
                           **({"until": record["until"]} if record.get("until") else {}),
                           **({"was_off": True, **_off_marks(record)} if record.get("was_off") is True else {})}
    return found


def _the_buyers_own_terminal() -> None:
    """Refuses, writing nothing, unless this is the buyer at a real terminal: StandingYesRefused("not_the_users") when
    a product's own code is calling, and ("no_terminal") when no person is at a real terminal, as the pass-through's
    approve refuses."""
    from coreforged_mcp import cfmcp_terminal
    if _a_products_own_call():
        raise StandingYesRefused("not_the_users")
    if not cfmcp_terminal._at_a_terminal():
        raise StandingYesRefused("no_terminal")


def keep_held(shown: dict[str, dict]) -> list[str]:
    """Keep the held standing yeses the buyer was shown (``shown``, as held_standing gave them), as their own yes typed
    in their own terminal: written as they are and signed, so they count from then on. Returns the plugin names kept.
    Only `coreforged-mcp dock-keep` calls it, after the buyer's y.

    Refuses, writing nothing: as _the_buyers_own_terminal says; StandingYesRefused("not_signed") before the KeyRing's
    signing is set up, since this never makes the signing key, which would leave the KeyRing's first run unable to
    sign its own files; ("changed") when the held yeses aren't the ones shown, so nothing the buyer didn't see is ever
    signed; ("swapped") when another program changed the file after the replace, so what's there isn't what was
    signed; ("nothing_held"); and as DockedListRefused's codes, "busy" or "newer"."""
    _the_buyers_own_terminal()
    signing = _signing()
    try:
        ready = signing is not None and signing.signing_key(create=False) is not None \
            and signing._load_registry() is not None
    except Exception:
        ready = False
    if not ready:
        raise StandingYesRefused("not_signed")
    path = _path(STANDING_FILE)
    try:
        with _lock_beside(path):
            generation = _retire_generation()  # before the file, so a retire after this read stops the keep's signing
            held, carried = _held_and_carried(path)
            if not held or held != shown:
                raise StandingYesRefused("nothing_held" if not held else "changed")
            try:
                carried = {**{name: _off_record(unchecked=True) for name in sorted(_products()[0]) if name not in carried},
                           **carried}  # S-34: a product the file has no record of stays off, since an off may have been taken out
                _write(path, carried, generation)  # the offs and once-marks too: they are the buyer's own switch (S-34)
            except DockedListRefused as refused:  # swapped after the replace: what was signed isn't on disk
                raise StandingYesRefused("swapped" if refused.code == "changed" else refused.code) from None
    except DockedListRefused as refused:
        raise StandingYesRefused(refused.code) from None
    return list(held)


def clear_held() -> list[str]:
    """Clear the held standing yeses: the file no yes signed is written again with every product off, signed, so nothing is held, and an agent needs a new
    yes to dock those products. Returns the plugin names cleared; none when nothing is held, and then nothing changes.
    Refuses as _the_buyers_own_terminal says. It signs nothing, but first it retires the standing yes's signature
    (_retire_standing), when anything is held or the file doesn't verify, so no copy signed before counts again, and
    it refuses ("not_retired") when it can't. A file the system won't open under the lock, as a folder put in its
    place, has the signature retired before the error is raised."""
    _the_buyers_own_terminal()
    path = _path(STANDING_FILE)
    if not os.path.lexists(path):
        return []
    try:
        with _lock_beside(path):
            try:
                held, carried = _held_and_carried(path)
            except OSError as error:  # retired first, so no copy signed before counts while the file can't be read
                _retired(STANDING_FILE, error, "read")
                raise
            retire = bool(held) or not _standing_verifies(path)
            if retire:
                _retire_standing()  # first, so no copy of it signed before counts once it's gone
            if held:
                switch = {name: {"since": record["since"], "by": OFF, **_off_marks(record)}
                          for name, record in carried.items()
                          if record["by"] == OFF or record.get("was_off")}  # the buyer's offs stand under a clear (S-34)
                try:
                    # "Keep every product off" (his ruling for a file that can't be checked): a clear writes every product off,
                    # signed, as a damaged file reads, and the offs it carries keep their kinds. The file is never removed, so
                    # an off somebody edited out of it is not lost, and a later deletion reads as vanished.
                    switch = {**_all_off(), **switch}
                    if not _signing_ready():
                        raise DockedListRefused("not_signed")
                    _write(path, switch, _retire_generation())
                except OSError as error:  # after the retire above, so the line says the signature was retired
                    error.retired = "write"
                    raise
    except DockedListRefused as refused:
        raise StandingYesRefused(refused.code) from None
    cleared = Cleared(held)
    cleared.retired = retire and not held  # nothing held, but a file that changed under the lock was retired
    return cleared


class Cleared(list):
    """clear_held's plugin names, and .retired: True when it held nothing to clear but retired the signature all the
    same, since the file had changed under its lock, as when a newer gateway's file is put in its place."""
    retired = False


def _signing():
    """The KeyRing's control-file signing, which signs the standing yes with the KeyRing's own key, or None when it
    can't be loaded (then nothing verifies). Loading it registers nothing: only a write that signs the standing yes
    registers it (_sign_standing), so neither a read nor the KeyRing's first run ever signs a file no yes wrote."""
    try:
        import sys
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins", "keyring")
        if folder not in sys.path:
            sys.path.insert(0, folder)
        import cfkr_control_signing
        return cfkr_control_signing
    except Exception:
        return None


def _signing_ready() -> bool:
    """Whether the KeyRing's signing has its key and its registry, so what is written to the standing yes can be signed.
    S-34: the buyer's switch (turn_off, clear_off, a revoke's rewrite of a damaged file, dock-clear's rewrite) writes
    nothing to agent_dock.json without them, since a file nothing signed reads as every product off and would switch every
    claimed product off at the next start. A yes typed at a terminal (allow_at_a_terminal) is as it was, for S-37: before
    the KeyRing's first run it is written unsigned and held until the buyer keeps it."""
    signing = _signing()
    try:
        return signing is not None and signing.signing_key(create=False) is not None \
            and signing._load_registry() is not None
    except Exception:
        return False


def keep_on_resign() -> None:
    """Name the standing yes to the KeyRing's signing, so a re-sign (sign-control) keeps its signature while the file's
    bytes still verify against it, and never signs it as it stands (cfkr_control_signing.keep_on_resign)."""
    signing = _signing()
    if signing is not None:
        signing.keep_on_resign(STANDING_FILE, lambda: _path(STANDING_FILE))


def _standing_verifies(path: str, data: bytes | None = None) -> bool:
    """Whether the standing yes at ``path`` is exactly as a yes last signed it: its bytes checked here against the
    KeyRing's signature for it. With no signing key or no signatures, as before the KeyRing's first run, nothing
    verifies, so a file planted before then, or kept from before this version, is no standing yes: it is held
    (held_standing). The check never registers the file, so it never signs it either."""
    signing = _signing()
    if signing is None:
        log.warning("the standing yes for the agent's docks can't be checked: the KeyRing's signing could not be "
                    "loaded, so it counts as no standing yes and the agent asks")
        return False
    try:
        key, registry = signing.signing_key(create=False), signing._load_registry()
        want = registry["sigs"].get(STANDING_FILE) if key is not None and registry is not None else None
        if want is None:
            return False
        if data is None:  # a writer's check; a reader passes the bytes it parsed
            with open(path, "rb") as f:
                data = f.read(MAX_BYTES + 1)
        return hmac.compare_digest(str(want), signing._hmac(key, data))
    except Exception:  # a keystore that can't answer leaves the file as no standing yes, never a crash
        return False


def _sign_standing(path: str) -> None:
    """Sign the standing yes a writer just wrote. It is registered now, as a file only its own writers sign, so the
    KeyRing's first run never adopts it as it is. Before that first run nothing is signed, and what was written is
    held until the buyer keeps it (keep_held). It signs the bytes _write wrote, and only while the file on disk still
    holds them: a file another program swapped in raises DockedListRefused("changed"), with nothing signed."""
    signing = _signing()
    if signing is not None:
        signing.register_target(STANDING_FILE, lambda: _path(STANDING_FILE), adopt=False)
        try:
            signing.record_write(path, getattr(_WROTE, "data", None))
        except signing.ControlFileRefused:  # swapped in after the replace: nothing signed, so nothing in it counts
            raise DockedListRefused("changed") from None
        seen = getattr(_WROTE, "generation", None)
        if seen is not None and _retire_generation() != seen:  # a retire came after this writer's read, so its
            _retire_standing()  # signing mustn't make a yes that retire ended count again: it is retired too
            raise DockedListRefused("changed")


def _retire_standing() -> bool:
    """Retire the standing yes's signature (cfkr_control_signing.retire, which takes it out of the registry), so no
    copy of the file signed before counts again: for a file there that doesn't verify, and before clear_held takes
    one away. Returns whether there was one. Raises DockedListRefused("not_retired") when it can't, so nothing says
    "Done." while an old copy could still count. The retire generation changes before the signature is retired and
    again right after, so a writer that read the generation in between, with the file still signed, finds it changed
    once it has signed (_sign_standing). When it retires the signature but can't write a generation
    (_bump_retire_generation), it raises that OSError, marked "guard", so the line says the signature was retired and
    a writer may still have signed again."""
    signing = _signing()
    if signing is None:
        raise DockedListRefused("not_retired")
    unguarded = _bumped()  # first, so a writer that read before this retire never signs (_sign_standing)
    try:
        there = signing.retire(STANDING_FILE)
    except Exception:
        raise DockedListRefused("not_retired") from None
    unguarded = _bumped() or unguarded  # right after, so a writer that read in between never signs either
    if unguarded is not None:  # retired all the same, but a writer isn't surely stopped, so it's said, then raised
        unguarded.retired = "guard"
        raise unguarded
    return there


def _bumped() -> OSError | None:
    """Change the retire generation (_bump_retire_generation): None when it changed, else the OSError that stopped it."""
    try:
        _bump_retire_generation()
    except OSError as error:
        return error
    return None


# Beside the standing yes: its retire generation, which each retire changes (_bump_retire_generation).
_RETIRES = "agent_dock.retires"


def _retire_generation() -> str:
    """The standing yes's retire generation, "" with none yet. A writer reads it before the file (_kept) and checks it
    once it has signed (_sign_standing), so a writer whose read came before a retire never makes a yes count again."""
    try:
        with open(_path(_RETIRES), encoding="utf-8") as f:
            return f.read(64)
    except OSError:
        return ""


def _bump_retire_generation() -> None:
    """A new retire generation, through a temporary file and one replace. Raises OSError when it can't be written."""
    target = _path(_RETIRES)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=_RETIRES + ".", suffix=".tmp", dir=os.path.dirname(target))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(os.urandom(8).hex())
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporary)
        raise


def allow(name: str, by: str) -> bool:
    """Give the user's standing yes for ``name``, a product's plugin name, so the agent docks it with no question from
    then on, recording since when and ``by`` what (STANDING_BY), and a line in the ledger. Before this version the
    menu's old switch ("menu") and the client's old dialog ("elicitation") called it, and the yeses they gave count once
    the buyer keeps them (keep_held); now the yes is typed at a terminal (allow_at_a_terminal). Returns whether the file
    changed: False when the yes was there already, which keeps its first since and by.

    ``by`` has no default: each caller says how the yes was given, and a call without it is a
    TypeError, as Python raises it, before anything is written.

    No line, no yes: the line is written first, under the file's lock once nothing else refuses the
    write, and the yes only after it. A write that fails after its line leaves a line with no yes, which is harmless,
    since the menu shows the yes off.

    Raises StandingYesRefused("not_the_users"), writing nothing, when a product's own code calls it
    (_a_products_own_call); StandingYesRefused("no_ledger"), writing no yes, when the line can't be written, as when
    no KeyRing that keeps the ledger is docked (the command line's own welcome page docks none); ValueError for a name
    that isn't a product's plugin name, the KeyRing's included, or a by that isn't one of STANDING_BY;
    StandingYesRefused for DockedListRefused's codes; and OSError when the file can't be written."""
    if _a_products_own_call():
        raise StandingYesRefused("not_the_users")
    _check_by(by)
    since = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    try:
        return _set_record(STANDING_FILE, name, {"since": since, "by": by}, lambda: _line_first(name, by))
    except DockedListRefused as refused:
        raise StandingYesRefused(refused.code) from None


def allow_at_a_terminal(name: str, *, once: bool, until: str | None) -> bool:
    """The yes a person typed at a real console (cfmcp_dock_request): standing ("terminal"), or for one dock
    ("terminal-once"), until ``until`` when it has one. It replaces the yes before it, so a new time limit lands. Its
    line goes in the ledger first, and it refuses as allow does."""
    if _a_products_own_call():
        raise StandingYesRefused("not_the_users")
    by = "terminal-once" if once else "terminal"
    since = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    record = {"since": since, "by": by, **({"until": until} if until else {})}
    try:
        return _set_record(STANDING_FILE, name, record, lambda: _line_first(name, by), replace=True)
    except DockedListRefused as refused:
        raise StandingYesRefused(refused.code) from None


def disallow(name: str, by: str) -> bool:
    """Take the user's standing yes for ``name`` away, so the agent asks before it docks it again, with a line in the
    ledger saying ``by`` what, which is required, as allow's is. It only takes a yes away, so any caller may, and its
    line comes after the write and is no condition of it: a yes kept for want of a line would keep the power the user
    meant to take back. Returns whether the file changed, and raises as allow does, but never "not_the_users" or
    "no_ledger"."""
    _check_by(by)
    try:
        changed = _drop_record(STANDING_FILE, name)
    except DockedListRefused as refused:
        error = StandingYesRefused(refused.code)
        error.retired = getattr(refused, "retired", None)  # as _retired marked it, so the line can say so
        raise error from None
    if changed:
        _record_standing(name, False, by)
    return changed


def _off_record(unchecked: bool = False) -> dict:
    """An off record. ``unchecked`` marks one a writer made when the file couldn't be used whole (_all_off): the buyer's
    switch didn't write it, so the agent's dock isn't refused for it (S-34) and the menu says the file couldn't be checked."""
    return {"since": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "by": OFF,
            **({"unchecked": True} if unchecked else {})}


def _off_marks(record) -> dict:
    """The marks an off record carries beyond being off: "unchecked" (a writer made it when the file couldn't be used
    whole) and "via" "terminal" (the buyer typed it with dock-revoke). A yes for one dock given over the off keeps them
    (S-34), and the spend, a keep and a clear put the same kind back, so a yes never turns an unchecked off into the
    buyer's own switch, and the agent's refusal says where the off came from."""
    return {**({"unchecked": True} if record.get("unchecked") is True else {}),
            **({"via": "terminal"} if record.get("via") == "terminal" else {})}


def _all_off() -> dict[str, dict]:
    """The standing yes as read_off answers for a file it can't use: every product off, each with an off record. A writer
    that finds such a file starts from this (_kept), so acting on one product never changes another's on or off: the next
    read answers the same for every product but the one acted on, and the menu's On is the way back for its product alone."""
    return {name: _off_record(unchecked=True) for name in sorted(_products()[0])}


def _turned_off(record) -> bool:
    """An off record, or a yes for one dock given over one (the mark was_off): the buyer's off stands under that yes, and
    is back when it is spent."""
    return _an_off(record) or (isinstance(record, dict) and record.get("was_off") is True and _a_record(record))


def _an_off(record) -> bool:
    """Whether ``record`` is an off record as turn_off writes it: since in UTC to the second, and by OFF."""
    return (isinstance(record, dict) and record.get("by") == OFF and isinstance(record.get("since"), str)
            and bool(_SINCE.fullmatch(record["since"])))


def _was_signed() -> bool:
    """Whether the KeyRing's signing holds a signature for the standing yes's file, so that a file gone was taken away."""
    signing = _signing()
    try:
        registry = signing._load_registry() if signing is not None else None
        return registry is not None and registry["sigs"].get(STANDING_FILE) is not None
    except Exception:
        return False


def read_off(wait: float | None = None) -> tuple[set[str], str | None]:
    """The products turned off, by plugin name, read afresh under the lock, and None; or no names and a code for why the
    file can't be used whole (_FILE_REASONS's codes, "locked", "unreadable", or "vanished" for a file that was signed and
    is gone). A caller treats a code as every product off, since an off may be in the file it can't read. No file that was
    never signed is nothing and None. The file must verify, as read_standing_records's must. Never raises. ``wait`` is as
    read_standing_records's."""
    kinds, problem = read_off_kinds(wait)
    return set(kinds), problem


def read_off_records(wait: float | None = None) -> tuple[dict[str, dict], str | None]:
    """The record of each product turned off, as {plugin name: record} and None, or none and the code read_off gives (S-34); read_off_kinds words them: "switch" for an off the buyer's switch wrote
    (turn_off), "unchecked" for one a writer made when the file couldn't be used whole (_all_off). Only a "switch" off
    refuses the agent's dock (S-34); the menu words each kind its own way. Never raises."""
    path = _path(STANDING_FILE)
    try:
        if not os.path.lexists(path):
            # debt: a file and its registry entry both deleted read as a fresh start, so the offs in it are lost | revisit: when the signing registry keeps its own copy of the standing file's offs
            return {}, ("vanished" if _was_signed() else None)
        read: list = []
        with _lock_beside(path, wait):
            data, problem = _load_file(path, read)
    except DockedListRefused:
        return {}, "locked"
    except Exception:  # whatever is wrong with the file, an off may be in it
        return {}, "unreadable"
    if problem:
        return {}, problem
    if not _standing_verifies(path, read[0]):
        return {}, "unreadable"
    holds = _products()[0]
    entries = data[_FORMS[STANDING_FILE][1]]
    return {name: record for name, record in list(entries.items())[:MAX_ENTRIES]
            if name in holds and _turned_off(record)}, None


def read_off_kinds(wait: float | None = None) -> tuple[dict[str, str], str | None]:
    """read_off with why each product is off, as {plugin name: kind}: "switch" for an off the buyer's switch wrote
    (turn_off), "unchecked" for one a writer made when the file couldn't be used whole (_all_off). Only a "switch" off
    refuses the agent's dock (S-34); the menu words each kind its own way. Never raises."""
    records, problem = read_off_records(wait)
    return {name: ("unchecked" if record.get("unchecked") is True else "switch") for name, record in records.items()}, problem


def off_via(plugin_name: str, wait: float | None = 0.5) -> str:
    """Where the buyer's off for ``plugin_name`` came from: "terminal" for one `dock-revoke` typed, else "menu" (the menu's
    Off, and an off whose file can't be read). The words a page and a note say it in follow it. Never raises."""
    try:
        records, problem = read_off_records(wait)
    except Exception:
        return "menu"
    record = records.get(plugin_name)
    return "terminal" if problem is None and isinstance(record, dict) and record.get("via") == "terminal" else "menu"


def turn_off(name: str, by: str, *, over_held: bool = False) -> bool:
    """The buyer's switch turning ``name``'s standing yes off, a product's plugin name: its record becomes an off record
    (OFF). Off is undock until turned on (S-34, his ruling of 2026-11-13): a start doesn't dock the product, the running
    gateway undocks it (the menu's Off at once, a `dock-revoke` through the gateway's watch), and Claude's dock of it is
    refused, with no yes asked for. It only takes power away, so any caller may, and its line in the ledger
    (standing_yes_off, by ``by``) comes after the write and is no condition of it, as disallow's does. A write that fails
    retires the standing yes's signature first, as disallow's does (_retired), so no copy signed before counts again and a
    start docks nothing on a file it can no longer read. Only the menu's On gives the yes back (clear_off), with no code;
    a claim never changes the switch. ``over_held`` lets `dock-revoke` go over a file whose yeses are held. Returns
    whether the file changed. Raises as disallow does."""
    _check_by(by)
    _check(name)
    if not _signing_ready():  # S-34: refused before anything is read or retired, so no unsigned file ever says "off"
        raise StandingYesRefused("not_signed")
    path = _path(STANDING_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    since = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    try:
        with _locked(path):
            try:
                kept = _kept(path)
            except (OSError, DockedListRefused) as error:  # a newer gateway's file, or one the system won't open
                _retired(STANDING_FILE, error, "newer" if isinstance(error, DockedListRefused) else "read")
                raise
            if _held_in(path):
                if not over_held:  # only the terminal's dock-revoke goes over them: they never counted, and the rewrite signs none
                    raise DockedListRefused("held")  # a new record would throw the held yeses away before they are kept
            if name not in kept and len(kept) >= MAX_ENTRIES:
                raise DockedListRefused("full")
            if (_an_off(kept.get(name)) and not kept[name].get("unchecked")
                    and not getattr(_READ, "failed_closed", False)):
                return False  # off already: one change, one line, and its first since is kept (the buyer's press makes an unchecked off its own)
            generation = _READ.generation
            if getattr(_READ, "failed_closed", False) and os.path.lexists(path):
                _retire_standing()  # S-14o: a file there that doesn't verify has its signature retired first, so no copy of it signed before counts again
                generation = _retire_generation()
            records = {**kept, name: {"since": since, "by": OFF, **({"via": by} if by == "terminal" else {})}}
            try:
                try:
                    _write(path, records, generation)
                except OSError:  # tried once more under the same lock, so a passing hold, as a scanner's, ends no yes
                    _write(path, records, generation)
            except OSError as error:
                _retired(STANDING_FILE, error, "write")
                raise
            except DockedListRefused as error:  # the signing refused ("changed"): a file swapped in after the replace
                _retired(STANDING_FILE, error, "changed")
                raise
            except Exception as error:
                _retired(STANDING_FILE, error, "write")
                raise
    except DockedListRefused as refused:
        error = StandingYesRefused(refused.code)
        error.retired = getattr(refused, "retired", None)  # as _retired marked it, so the line can say so
        raise error from None
    _record_standing(name, False, by)
    return True


def clear_off(name: str) -> bool:
    """Give ``name`` back the yes the buyer's switch turned off: its off record taken out, which is how the menu's On turns a
    product back on, with no code (S-34); a claim never does. A yes for one dock given over the off keeps its time and loses
    the mark (was_off). On a standing file that can't be used whole every other product stays off (_kept starts from
    _all_off), so the menu's On of one product is the way back for that product alone. It refuses a product's own code as allow
    does. Returns whether the file changed: False when the product wasn't off. Raises StandingYesRefused, as allow does,
    and OSError."""
    if _a_products_own_call():
        raise StandingYesRefused("not_the_users")
    _check(name)
    path = _path(STANDING_FILE)
    if not os.path.lexists(path) and not _was_signed():
        return False
    if not _signing_ready():  # S-34: nothing is written unsigned
        raise StandingYesRefused("not_signed")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with _locked(path):
            kept = _kept(path)
            if _held_in(path):
                raise DockedListRefused("held")  # as turn_off's: a new record would throw the held yeses away unkept (S-34)
            record = kept.get(name)
            if _an_off(record):
                kept = {entry: other for entry, other in kept.items() if entry != name}
            elif isinstance(record, dict) and record.get("was_off") is True:
                kept = {**kept, name: {key: value for key, value in record.items() if key not in ("was_off", "unchecked", "via")}}
            else:
                return False
            _write(path, kept, _READ.generation)
    except DockedListRefused as refused:
        raise StandingYesRefused(refused.code) from None
    return True


def _check_by(by) -> None:
    if by not in STANDING_BY:
        raise ValueError("a standing yes is typed at a terminal, or was given on the menu or in the dialog before "
                         "this version")


def _a_record(record) -> bool:
    """Whether ``record`` is a standing yes's record as allow writes it."""
    return (isinstance(record, dict) and isinstance(record.get("since"), str)
            and bool(_SINCE.fullmatch(record["since"])) and record.get("by") in STANDING_BY
            and (record.get("until") is None or isinstance(record.get("until"), str)))


def _ran_out(until) -> bool:
    """Whether a record's time is up by the system clock; no time never runs out, and one that can't be read has."""
    if until is None:
        return False
    try:
        end = datetime.datetime.fromisoformat(until)
    except (TypeError, ValueError):
        return True
    end = end if end.tzinfo else end.replace(tzinfo=datetime.timezone.utc)
    return datetime.datetime.now(datetime.timezone.utc) >= end


def _line_first(name: str, by: str) -> None:
    """allow's line in the ledger for the standing yes of plugin ``name`` turned on ``by`` what, written before the
    yes is: StandingYesRefused("no_ledger") when it can't be."""
    if not _record_standing(name, True, by):
        raise StandingYesRefused("no_ledger")


def _record_standing(name: str, on: bool, by: str) -> bool:
    """The ledger's line for the standing yes of plugin ``name`` turned on or off, by the docked KeyRing's
    record_standing_yes, naming the product's principal. Returns whether it was written: never without a docked KeyRing
    that keeps such lines, and not when record_standing_yes says it wasn't (its False) or raises."""
    record = getattr(sys.modules.get(_KEYRING_MODULE), "record_standing_yes", None)
    principal = next((product.principal for product in _PRODUCTS.values() if product.plugin == name), None)
    if not callable(record) or not isinstance(principal, str):
        return False
    try:
        return record(name, principal, on, by) is True
    except Exception as e:
        log.warning("  %s: the checkout ledger has no line for its standing yes (%s)", name, type(e).__name__)
        return False


def _a_products_own_call() -> bool:
    """Whether a product's own code is running this: a docked tool's call (cfmcp_principal's variable holds whom it runs
    as), or a frame on this thread's stack of code from a product's package (_coreforged_product_<name>), as in a thread
    a product started. It stops a product giving itself, or another one, a standing yes by mistake. It can't stop code
    that sets out to get round it, which runs in the same process, so the scan of the products' own code checks that
    none of it names this module or the file (tests/test_s21_consent_gate.py)."""
    if cfmcp_principal.principal.get() is not cfmcp_principal.UNSET:
        return True
    frame = sys._getframe(1)
    while frame is not None:
        if str(frame.f_globals.get("__name__") or "").startswith(_PRODUCT_PACKAGE):
            return True
        frame = frame.f_back
    return False


def _add(file_name: str, name: str) -> bool:
    """``name`` added at the end of ``file_name``'s list, as add_docked says."""
    _check(name)
    path = _path(file_name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _locked(path):
        kept = _kept(path)
        if name in kept:
            return False
        if len(kept) >= MAX_ENTRIES:
            raise DockedListRefused("full")
        _write(path, [*kept, name])
    return True


def _remove(file_name: str, name: str) -> bool:
    """``name`` taken off ``file_name``'s list, as remove_docked says."""
    _check(name)
    path = _path(file_name)
    if not os.path.lexists(path):
        return False
    with _locked(path):
        kept = _kept(path)
        if name not in kept:
            return False
        _write(path, [entry for entry in kept if entry != name])
    return True


def _set_record(file_name: str, name: str, record: dict, first: Callable[[], None], replace: bool = False) -> bool:
    """``record`` kept for ``name`` in ``file_name``'s object of records, under the lock, unless a record allow writes
    is there already. ``first`` runs under the lock just before the write, once nothing else refuses it, and refuses it
    by raising. Returns whether the file changed. Raises as add_docked does, and as ``first`` does."""
    _check(name)
    path = _path(file_name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _locked(path):
        kept = _kept(path)
        if file_name == STANDING_FILE and _held_in(path):
            raise DockedListRefused("held")  # a new yes would throw the held ones away before the buyer kept or cleared them
        if file_name == STANDING_FILE and record.get("by") == "claim" and _turned_off(kept.get(name)):
            return False  # a claim never changes the buyer's switch (S-34): an off stays until the buyer turns it on
        if file_name == STANDING_FILE and record.get("by") == "terminal-once" and _turned_off(kept.get(name)):
            record = {**record, "was_off": True, **_off_marks(kept[name])}  # a yes for one dock never ends an off: _drop_record puts it back
        if _a_record(kept.get(name)) and not replace:
            return False
        if name not in kept and len(kept) >= MAX_ENTRIES:
            raise DockedListRefused("full")
        first()
        _write(path, {**kept, name: record}, _READ.generation if file_name == STANDING_FILE else None)
    return True


def _drop_record(file_name: str, name: str) -> bool:
    """``name``'s record taken out of ``file_name``'s object of records, under the lock. Returns whether the file
    changed. Raises as add_docked does. A standing yes that isn't there is written as an empty record and signed, so a
    yes signed before can't be put back and count. One there that doesn't verify has its signature retired
    (_retire_standing), so no copy of it signed before counts again, and so has one the system won't open under the
    lock, as a folder put in its place, one a newer gateway wrote, and one whose write fails after the read, each before
    its error is raised (_retired). One taken away while this waited for the lock counts as changed, so its revoke
    writes its line."""
    _check(name)
    path = _path(file_name)
    if not os.path.lexists(path):
        if file_name == STANDING_FILE and _signing_ready():  # S-34: with no signing key nothing is written
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with _locked(path):
                if not os.path.lexists(path):
                    _write(path, _all_off() if _was_signed() else {})  # a file signed and gone is every product off
        return False
    with _locked(path):
        try:
            kept = _kept(path)
        except (OSError, DockedListRefused) as error:  # a file the system won't open, as a folder put in its place, or
            # a newer gateway's file ("newer"): retired before the error, so no copy signed before counts again
            _retired(file_name, error, "newer" if isinstance(error, DockedListRefused) else "read")
            raise
        if name not in kept or getattr(_READ, "failed_closed", False):  # a file that can't be used whole holds no yes
            raw = getattr(_READ, "raw", None)  # the very bytes _kept read and checked
            if file_name == STANDING_FILE and not (raw is not None and _standing_verifies(path, raw)):
                _retire_standing()  # there but not verifying: no copy of it signed before may count again
                _READ.retired = "held" if os.path.lexists(path) else "vanished"  # for a spend's line (retired_here)
                if os.path.lexists(path) and _signing_ready():
                    # S-34: written again as every product off and signed, so a later deletion of the file
                    # reads as vanished (every product off), never as a fresh start with the offs lost
                    try:
                        _write(path, _all_off(), _retire_generation())
                    except (OSError, DockedListRefused) as error:
                        _retired(file_name, error, "write")
                        raise
                return not os.path.lexists(path)  # taken away while this waited: a change, which disallow logs
            return False
        records = {entry: record for entry, record in kept.items() if entry != name}
        if isinstance(kept[name], dict) and kept[name].get("was_off") is True:
            records[name] = {**_off_record(), **_off_marks(kept[name])}  # the yes for one dock was given over an off: spent, the product is off again
        try:
            try:
                _write(path, records, _READ.generation)
            except OSError:  # tried once more under the same lock, so a passing hold, as a scanner's, ends no yes
                _write(path, records, _READ.generation)
        except OSError as error:  # a write that fails twice after the read, as when a folder is put in its place
            _retired(file_name, error, "write")
            raise
        except DockedListRefused as error:  # the signing refused ("changed"): a file swapped in after the replace
            _retired(file_name, error, "changed")
            raise
        except Exception as error:  # any other error from the write or its signing: retired too, so no door opens
            _retired(file_name, error, "write")
            raise
    return True


def _retired(file_name: str, error: BaseException, stage: str) -> None:
    """Before ``error`` is raised from the standing yes's file, retire its signature, so no copy signed before counts
    again, and mark ``error`` with the ``stage`` the change stopped at (its .retired: "read", "newer" or "write"), so
    the buyer's line says the signature was retired (retired_words). Raises DockedListRefused("not_retired") instead
    when it can't retire it."""
    if file_name == STANDING_FILE:
        _retire_standing()
        error.retired = stage


# What stopped a revoke or a clear that retired the signature first, by the stage its error is marked with (_retired).
_RETIRED_AT = {"read": "the file couldn't be read ({kind})", "newer": "a newer gateway wrote the file",
               "write": "the file couldn't be written ({kind})",
               "changed": "another program changed the file while it was being written",
               "remove": "the file couldn't be removed ({kind})", "busy": "another program held the file",
               "spend": "the yes for one dock couldn't be spent ({kind})",
               "held": "the file didn't match its signature", "vanished": "the file was taken away",
               "guard": "the retire's guard file couldn't be written ({kind})"}


def retire_for_a_spend(error: BaseException) -> None:
    """For a one-dock yes's spend that failed (``error``) before anything retired: the yes can't be taken away now and
    would count at the next dock, so its signature is retired, and ``error`` is marked "busy" when the lock was busy,
    else "spend" (retired_words). Raises DockedListRefused("not_retired") when it can't retire it."""
    _retired(STANDING_FILE, error, "busy" if getattr(error, "code", None) == "busy" else "spend")


def retired_here() -> str | None:
    """Where this thread's last revoke retired the signature without raising: "held" for a file there that didn't
    verify, or "vanished" for one taken away while it waited, else None. It clears the mark."""
    stage, _READ.retired = getattr(_READ, "retired", None), None
    return stage


def retired_words(error: BaseException, plugin: str | None = None) -> str | None:
    """The words a line says for ``error`` when its revoke or clear retired the standing yes's signature first, with no
    closing full stop, or None when it retired nothing (_retired). One retire ends every standing yes, so each product
    needs a new one, except at the "guard" stage: with no guard file a program that was writing may sign a yes again,
    so the words say how to revoke it, for ``plugin`` when it is named."""
    stage = getattr(error, "retired", None)
    if stage not in _RETIRED_AT:
        return None
    kind = getattr(error, "code", None) or type(error).__name__
    if stage == "guard":
        ended = (", so the standing yes's signature was retired, but a program that was writing could sign a yes "
                 f"again: if one still counts, revoke it with `coreforged-mcp dock-revoke {plugin or '<plugin>'}`")
    else:
        ended = ", so the standing yes's signature was retired: each product needs a new yes"
    return _RETIRED_AT[stage].format(kind=kind) + ended


def _path(file_name: str = FILE_NAME) -> str:
    """~/.coreforged/<file_name>, docked.json unless another is named, worked out each time: the home folder is read
    when the file is used."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", file_name)


def standing_stamp() -> tuple[int, int] | None:
    """The standing yes's modified time and size, or None when the file isn't there: what the gateway's watch of the
    buyer's switch compares (cfmcp_gateway._watch_the_switch). It reads nothing of the file."""
    try:
        found = os.stat(_path(STANDING_FILE))
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size


def _form(path: str) -> tuple[int, str, type]:
    """The version the file at ``path`` is written at, the key that holds its entries and what holds them, a list or
    an object, by its name (_FORMS)."""
    return _FORMS[os.path.basename(path)]


def _products() -> tuple[set[str], set[str]]:
    """The plugin names the list can hold, and those of the products that come with the gateway (the KeyRing), which
    dock whatever the list says."""
    table = _PRODUCTS.values()
    return ({product.plugin for product in table if not product.bundled},
            {product.plugin for product in table if product.bundled})


def _check(name) -> None:
    holds, bundled = _products()
    if not isinstance(name, str):
        raise ValueError("a product's plugin name is text")
    if name in bundled:
        raise ValueError("the KeyRing always docks, so the docked list never holds it")
    if name not in holds:
        raise ValueError("no product the docked list can hold has that plugin name")


def _read(path: str) -> tuple[list[str], list[str]]:
    if not os.path.lexists(path):
        return [], []
    try:
        with _locked(path):
            data, problem = _load(path)
    except DockedListRefused:
        return [], ["locked by another program"]
    if problem:
        return [], [_FILE_REASONS[problem]]
    return _entries(data["dock"])


def _load_file(path: str, keep: list | None = None) -> tuple[dict | None, str | None]:
    """The file's object when it is at its version with its entries under its key, held as _form says (docked.json is
    version 2 with a list to dock), else None and a code for what is wrong with it (_FILE_REASONS). Raises OSError when
    the file can't be opened or read. It opens without waiting, so a pipe put in the file's place can't hold up the
    gateway's start."""
    wanted, key, held_in = _form(path)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
    with open(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None, "not_a_file"
        raw = f.read(MAX_BYTES + 1)
    _READ.raw = raw
    if keep is not None:
        keep.append(raw)  # the very bytes parsed, so a reader checks their signature and not a second read's
    if len(raw) > MAX_BYTES:
        return None, "too_big"
    try:
        data = json.loads(raw)
    except RecursionError:
        return None, "too_deep"
    except ValueError:  # not JSON, or bytes that aren't text in any encoding JSON allows
        return None, "not_json"
    version = data.get("version") if isinstance(data, dict) else None
    whole = isinstance(version, int) and not isinstance(version, bool)
    if whole and version > wanted:
        return None, "newer"
    if not whole or version != wanted:
        return None, "not_version"
    if not isinstance(data.get(key), held_in):
        return None, "no_list"
    return data, None


_READ = threading.local()  # .raw: the bytes the last _load_file on this thread parsed, so its caller checks those
_WROTE = threading.local()  # .data: the bytes _write just wrote, so _sign_standing signs those and nothing else
_load = _load_file  # docked.json's readers' name for it (read_standing says why there are two)


def _entries(dock: list) -> tuple[list[str], list[str]]:
    """The products ``dock`` names, in its order, and why each other entry was skipped."""
    holds, bundled = _products()
    names, skipped = [], []
    for place, entry in enumerate(dock, 1):
        if place > MAX_ENTRIES:
            skipped.append(f"entry {place} and later: the list holds {MAX_ENTRIES} at most")
            break
        if not isinstance(entry, str):
            why = "not a product's name"
        elif entry in bundled:
            why = "the KeyRing, which always docks"
        elif entry not in holds:
            why = "no such product"
        elif entry in names:
            why = "listed already"
        else:
            names.append(entry)
            continue
        skipped.append(f"entry {place}: {why}")
    return names, skipped


def _kept(path: str) -> list[str] | dict[str, dict]:
    """What a write keeps of the file: each of its first MAX_ENTRIES entries shaped like a plugin name, but the KeyRing
    and repeats, in its order, as a list of names (docked.json) or, in agent_dock.json, an object of each name's record
    as it is, whatever it holds. Nothing when there is no file or it isn't one this gateway reads, which the write then
    replaces. Raises DockedListRefused("newer") for a file a newer gateway wrote."""
    _READ.raw = None  # first, so a judgment of the file uses this read's bytes or none, never an earlier read's
    _READ.generation = _retire_generation()  # before the file, so a retire after this read stops this writer's signing
    _READ.failed_closed = False
    held_in = _form(path)[2]
    standing = os.path.basename(path) == STANDING_FILE

    def unusable():  # S-34: a standing file that can't be used whole is every product off, as read_off answers
        if standing and (os.path.lexists(path) or _was_signed()):
            _READ.failed_closed = True
            return _all_off()
        return held_in()

    if not os.path.lexists(path):
        return unusable()
    data, problem = _load(path)
    raw = _READ.raw  # the very bytes that parse read, on this thread
    if problem == "newer":
        raise DockedListRefused("newer")  # a newer gateway's file is never written over, signed or not
    if standing and not (raw is not None and _standing_verifies(path, raw)):
        return unusable()  # entries edited in on disk are never written back under the person's signature: the very
        # bytes parsed are the ones checked, so a file swapped in around the parse is never signed into the file
    if data is None:
        return unusable()
    bundled = _products()[1]
    entries = data[_form(path)[1]]
    if held_in is dict:
        return {entry: record for entry, record in list(entries.items())[:MAX_ENTRIES]
                if _PLUGIN_NAME.fullmatch(entry) and entry not in bundled and isinstance(record, dict)}
    kept = []
    for entry in entries[:MAX_ENTRIES]:
        if isinstance(entry, str) and _PLUGIN_NAME.fullmatch(entry) and entry not in bundled and entry not in kept:
            kept.append(entry)
    return kept


def _write(path: str, names: list[str] | dict[str, dict], generation: str | None = None) -> None:
    """The file at its version holding ``names`` (docked.json as version 2 listing them), through a temporary file of
    its own in the same folder and one replace, so a failure leaves the earlier file as it was and no temporary file
    behind."""
    version, key, _held_in = _form(path)
    data = json.dumps({"version": version, key: names}).encode("ascii")
    fd, temporary = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _replace(temporary, path)
        if os.path.basename(path) == STANDING_FILE:
            _WROTE.data, _WROTE.generation = data, generation  # the retire generation its writer read (_kept)
            try:
                _sign_standing(path)  # the menu's switch and the "from now on" answer sign what they write
            finally:
                _WROTE.data = _WROTE.generation = None
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporary)
        raise


# The lock and the replace are the KeyRing store's (plugins/keyring/cfkr_crypto.py), copied rather than imported, so
# this file depends on nothing of the KeyRing's.

@contextlib.contextmanager
def _lock_beside(path: str, wait: float | None = None):
    """Hold the OS lock on the .lock file beside ``path`` (docked.json.lock beside docked.json), waiting up to
    _LOCK_WAIT seconds, or ``wait`` when given, for another holder before raising DockedListRefused("busy"). Each holder opens the lock file for
    itself, so the lock holds across processes and across threads, and it lets go if its holder dies. Don't nest it: a
    second hold in one thread waits for the first."""
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + (_LOCK_WAIT if wait is None else wait)
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                raise DockedListRefused("busy")
            time.sleep(_LOCK_POLL)
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


_locked = _lock_beside  # docked.json's readers' name for it (read_standing says why there are two)


def _try_lock(fd: int) -> bool:
    """Take the lock on ``fd`` without waiting. True if this handle now holds it."""
    if os.name == "nt":
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass  # closing the handle releases it anyway


def _replace(source: str, target: str) -> None:
    """os.replace. On Windows a program that has the file open (a virus scanner, an indexer) makes the replace fail
    until it lets go, so a refusal there is retried briefly."""
    for attempt in range(_REPLACE_TRIES):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if os.name != "nt" or attempt == _REPLACE_TRIES - 1:
                raise
            time.sleep(0.05)


# The standing yes is signed with the KeyRing's control files, so it is registered as this module loads: the first
# run's adoption, which comes when the KeyRing docks, then covers a file that is already there.
_signing()
