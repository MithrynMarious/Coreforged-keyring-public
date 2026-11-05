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
switch ("menu") or in the client's old dialog ("elicitation"), which still count. read_standing (the names) and
read_standing_records (with since and by) read it afresh each time, and only allow_at_a_terminal, allow and disallow
write it, each with a line in the KeyRing's ledger: the
same lock, temporary file and replace, size cap and entry rules as docked.json's, an entry only a newer gateway knows
kept, a newer gateway's file never written over (_FORMS says which file is which and how its entries are held). A
claim never writes it, so a product claimed later starts with no yes. allow refuses a product's own code
(_a_products_own_call), so no product gives itself or another one a yes; disallow only takes a yes away, so anyone may.
allow writes its ledger line first and the yes only once the line is written, so a yes with no line behind it was
written past the gateway (CipherWard's C-2: no line, no yes).
"""
# debt: no longer read at start (docking is on demand) | revisit: UNBOXING-228 S-23
import contextlib
import datetime
import json
import logging
import os
import re
import stat
import sys
import tempfile
import time
from collections.abc import Callable

from coreforged_mcp import cfmcp_principal  # by this one name, as the gateway and the KeyRing import it: one variable
from coreforged_mcp.cfmcp_product_install import _PLUGIN_NAME, _PRODUCTS

log = logging.getLogger("coreforged")

FILE_NAME = "docked.json"
VERSION = 2
STANDING_FILE = "agent_dock.json"
# 2 since its products became records (CipherWard's C-6). The first builds wrote a list and then the records, both at
# version 1, so a gateway that wrote the list now refuses this file as newer rather than writing its list over the
# records. Neither shipped, so a file at version 1 is no standing yes.
STANDING_VERSION = 2
MAX_BYTES = 16 * 1024
MAX_ENTRIES = 64
# Each file of products kept here, by its name: the version it is written at, the key that holds its entries, and what
# holds them, a list of names (docked.json) or an object of each name's record (agent_dock.json).
_FORMS = {FILE_NAME: (VERSION, "dock", list), STANDING_FILE: (STANDING_VERSION, "products", dict)}
# How a standing yes is given, the "by" of its record and of its ledger line. "menu" and "elicitation" are yeses given
# before this version, by the menu's old switch or a "from now on" in the client's old dialog, and they still count.
# "terminal" and "terminal-once": a yes the person typed at a real console (cfmcp_dock_request), standing or for
# one dock. A record may carry "until", the time it ends by the system clock.
STANDING_BY = ("menu", "elicitation", "terminal", "terminal-once")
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
    gateway wrote, "full" for a list that already holds MAX_ENTRIES names, or "busy" when another program kept the lock
    for _LOCK_WAIT seconds."""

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
        with _lock_beside(path, wait):
            data, problem = _load_file(path)
    except DockedListRefused:
        return {}, "locked"
    except Exception:  # whatever is wrong with the file, it is no standing yes
        return {}, "unreadable"
    if problem:
        return {}, problem
    if not _standing_verifies(path):  # edited on disk, not by the menu or the "from now on" answer
        return {}, "unreadable"
    holds = _products()[0]
    found = {}
    for name, record in list(data[_form(path)[1]].items())[:MAX_ENTRIES]:
        if name in holds and _a_record(record) and not _ran_out(record.get("until")):
            found[name] = {"since": record["since"], "by": record["by"],
                           **({"until": record["until"]} if record.get("until") else {})}
    return found, None


def _signing():
    """The KeyRing's control-file signing, which signs the standing yes with the KeyRing's own key, or None when it
    can't be loaded (then the file is read as it is)."""
    try:
        import sys
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins", "keyring")
        if folder not in sys.path:
            sys.path.insert(0, folder)
        import cfkr_control_signing
        cfkr_control_signing.register_target(STANDING_FILE, lambda: _path(STANDING_FILE))
        return cfkr_control_signing
    except Exception:
        return None


def keep_on_resign() -> None:
    """Name the standing yes to the KeyRing's signing, so a re-sign (sign-control) keeps its signature while the file's
    bytes still verify against it, and never signs it as it stands (cfkr_control_signing.keep_on_resign)."""
    signing = _signing()
    if signing is not None:
        signing.keep_on_resign(STANDING_FILE, lambda: _path(STANDING_FILE))


def _standing_verifies(path: str) -> bool:
    """Whether the standing yes at ``path`` is as the menu's switch or the "from now on" answer last signed it. A file
    edited on disk is no standing yes, so the agent is asked."""
    signing = _signing()
    if signing is None:
        log.warning("the standing yes for the agent's docks can't be checked: the KeyRing's signing could not be "
                    "loaded, so it counts as no standing yes and the agent asks")
        return False
    try:
        signing.verify(path, STANDING_FILE)
        return True
    except signing.ControlFileRefused:
        return False
    except Exception:  # a keystore that can't answer leaves the file as no standing yes, never a crash
        return False


def _sign_standing(path: str) -> None:
    signing = _signing()
    if signing is not None:
        signing.record_write(path)


def allow(name: str, by: str) -> bool:
    """Give the user's standing yes for ``name``, a product's plugin name, so the agent docks it with no question from
    then on, recording since when and ``by`` what (STANDING_BY), and a line in the ledger. Before this version the
    menu's old switch ("menu") and the client's old dialog ("elicitation") called it, and the yeses they gave still
    count; now the yes is typed at a terminal (allow_at_a_terminal). Returns whether the file changed: False when the
    yes was there already, which keeps its first since and by.

    ``by`` has no default (CipherWard's C-7): each caller says how the yes was given, and a call without it is a
    TypeError, as Python raises it, before anything is written.

    No line, no yes (CipherWard's C-2): the line is written first, under the file's lock once nothing else refuses the
    write, and the yes only after it. A write that fails after its line leaves a line with no yes, which is harmless,
    since the menu shows the yes off.

    Raises StandingYesRefused("not_the_users"), writing nothing, when a product's own code calls it (CipherWard's check
    1, _a_products_own_call); StandingYesRefused("no_ledger"), writing no yes, when the line can't be written, as when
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
        raise StandingYesRefused(refused.code) from None
    if changed:
        _record_standing(name, False, by)
    return changed


def _check_by(by) -> None:
    if by not in STANDING_BY:
        raise ValueError("a standing yes is given on the menu or in the dialog")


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
        if _a_record(kept.get(name)) and not replace:
            return False
        if name not in kept and len(kept) >= MAX_ENTRIES:
            raise DockedListRefused("full")
        first()
        _write(path, {**kept, name: record})
    return True


def _drop_record(file_name: str, name: str) -> bool:
    """``name``'s record taken out of ``file_name``'s object of records, under the lock. Returns whether the file
    changed. Raises as add_docked does."""
    _check(name)
    path = _path(file_name)
    if not os.path.lexists(path):
        return False
    with _locked(path):
        kept = _kept(path)
        if name not in kept:
            return False
        _write(path, {entry: record for entry, record in kept.items() if entry != name})
    return True


def _path(file_name: str = FILE_NAME) -> str:
    """~/.coreforged/<file_name>, docked.json unless another is named, worked out each time: the home folder is read
    when the file is used."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", file_name)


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


def _load_file(path: str) -> tuple[dict | None, str | None]:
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
    held_in = _form(path)[2]
    if not os.path.lexists(path):
        return held_in()
    if os.path.basename(path) == STANDING_FILE and not _standing_verifies(path):
        return held_in()  # entries edited in on disk are never written back under the person's signature
    data, problem = _load(path)
    if problem == "newer":
        raise DockedListRefused("newer")
    if data is None:
        return held_in()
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


def _write(path: str, names: list[str] | dict[str, dict]) -> None:
    """The file at its version holding ``names`` (docked.json as version 2 listing them), through a temporary file of
    its own in the same folder and one replace, so a failure leaves the earlier file as it was and no temporary file
    behind."""
    version, key, _held_in = _form(path)
    fd, temporary = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps({"version": version, key: names}).encode("ascii"))
            f.flush()
            os.fsync(f.fileno())
        _replace(temporary, path)
        if os.path.basename(path) == STANDING_FILE:
            _sign_standing(path)  # the menu's switch and the "from now on" answer sign what they write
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
