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

The user's standing yes, ~/.coreforged/agent_dock.json, is kept the same way, by the same code: {"version": 1,
"products": [...]}, the plugin names of the products the agent may dock with no question (cfmcp_gateway._dock_by_name).
read_standing reads it, and only allow and disallow write it: the same lock, temporary file and replace, size cap and
entry rules as docked.json's, a name only a newer gateway knows kept, a newer gateway's file never written over (_FORMS
says which file is which). allow refuses a product's own code (_a_products_own_call), so no product gives itself or
another one a yes; disallow only takes a yes away, so anyone may.
"""
# debt: no longer read at start (docking is on demand) | revisit: UNBOXING-228 S-23
import contextlib
import json
import os
import stat
import sys
import tempfile
import time

from coreforged_mcp import cfmcp_principal  # by this one name, as the gateway and the KeyRing import it: one variable
from coreforged_mcp.cfmcp_product_install import _PLUGIN_NAME, _PRODUCTS

FILE_NAME = "docked.json"
VERSION = 2
STANDING_FILE = "agent_dock.json"
STANDING_VERSION = 1
MAX_BYTES = 16 * 1024
MAX_ENTRIES = 64
# Each file of product names kept here, by its name: the version it is written at and the key that holds its list.
_FORMS = {FILE_NAME: (VERSION, "dock"), STANDING_FILE: (STANDING_VERSION, "products")}
# The package each product's modules dock in (cfmcp_gateway._product_package): a frame of code from one is a product's.
_PRODUCT_PACKAGE = "_coreforged_product_"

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
    product's own code asked allow (_a_products_own_call), else as DockedListRefused's: "newer", "full" or "busy"."""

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


def read_standing() -> tuple[list[str], str | None]:
    """The products the user's standing yes covers, as plugin names in its order, read afresh under the lock, and None;
    or no products and a code for why the file can't be used whole (_FILE_REASONS's codes, "locked" or "unreadable"),
    which counts as no standing yes. No file is no products and None. An entry that isn't exactly a product's plugin
    name is passed over, as read_docked passes it over. Never raises.

    It reads through the lock and the load docked.json's readers are bound to, under their own names (_lock_beside,
    _load_file), so docked.json's readers (read_docked, _read, _load, _kept, _locked) are only ever asked about
    docked.json while the gateway starts and reports, and a check that it never reads docked.json then watches that
    file alone (tests/test_s21_on_demand.py)."""
    path = _path(STANDING_FILE)
    try:
        if not os.path.lexists(path):
            return [], None
        with _lock_beside(path):
            data, problem = _load_file(path)
    except DockedListRefused:
        return [], "locked"
    except Exception:  # whatever is wrong with the file, it is no standing yes
        return [], "unreadable"
    if problem:
        return [], problem
    return _entries(data[_form(path)[1]])[0], None


def allow(name: str) -> bool:
    """Give the user's standing yes for ``name``, a product's plugin name, at the end of the list, so the agent docks it
    with no question from then on. Called for the user alone: their "from now on" when coreforged_dock asks them, and
    their switch on the menu. Returns whether the list changed: False when it was there already.

    Raises StandingYesRefused("not_the_users"), writing nothing, when a product's own code calls it (CipherWard's check
    1, _a_products_own_call), and otherwise raises as add_docked does, with StandingYesRefused for its refusals."""
    if _a_products_own_call():
        raise StandingYesRefused("not_the_users")
    try:
        return _add(STANDING_FILE, name)
    except DockedListRefused as refused:
        raise StandingYesRefused(refused.code) from None


def disallow(name: str) -> bool:
    """Take the user's standing yes for ``name`` away, so the agent asks before it docks it again. It only takes a yes
    away, so any caller may. Returns whether the list changed, and raises as allow does, but never "not_the_users"."""
    try:
        return _remove(STANDING_FILE, name)
    except DockedListRefused as refused:
        raise StandingYesRefused(refused.code) from None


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


def _path(file_name: str = FILE_NAME) -> str:
    """~/.coreforged/<file_name>, docked.json unless another is named, worked out each time: the home folder is read
    when the file is used."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", file_name)


def _form(path: str) -> tuple[int, str]:
    """The version the file at ``path`` is written at and the key that holds its list, by its name (_FORMS)."""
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
    """The file's object when it is at its version with a list under its key (_form: docked.json is version 2 with a
    list to dock), else None and a code for what is wrong with it (_FILE_REASONS). Raises OSError when the file can't be
    opened or read. It opens without waiting, so a pipe put in the file's place can't hold up the gateway's start."""
    wanted, key = _form(path)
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
    if not isinstance(data.get(key), list):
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


def _kept(path: str) -> list[str]:
    """What a write keeps of the file (docked.json or agent_dock.json): each of its first MAX_ENTRIES entries shaped
    like a plugin name, but the KeyRing and repeats, in its order. Nothing when there is no file or it isn't a list this
    gateway reads, which the write then replaces. Raises DockedListRefused("newer") for a file a newer gateway wrote."""
    if not os.path.lexists(path):
        return []
    data, problem = _load(path)
    if problem == "newer":
        raise DockedListRefused("newer")
    if data is None:
        return []
    bundled = _products()[1]
    kept = []
    for entry in data[_form(path)[1]][:MAX_ENTRIES]:
        if isinstance(entry, str) and _PLUGIN_NAME.fullmatch(entry) and entry not in bundled and entry not in kept:
            kept.append(entry)
    return kept


def _write(path: str, names: list[str]) -> None:
    """The file at its version listing ``names`` (docked.json as version 2), through a temporary file of its own in
    the same folder and one replace, so a failure leaves the earlier file as it was and no temporary file behind."""
    version, key = _form(path)
    fd, temporary = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps({"version": version, key: names}).encode("ascii"))
            f.flush()
            os.fsync(f.fileno())
        _replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(temporary)
        raise


# The lock and the replace are the KeyRing store's (plugins/keyring/cfkr_crypto.py), copied rather than imported, so
# this file depends on nothing of the KeyRing's.

@contextlib.contextmanager
def _lock_beside(path: str):
    """Hold the OS lock on the .lock file beside ``path`` (docked.json.lock beside docked.json), waiting up to
    _LOCK_WAIT seconds for another holder before raising DockedListRefused("busy"). Each holder opens the lock file for
    itself, so the lock holds across processes and across threads, and it lets go if its holder dies. Don't nest it: a
    second hold in one thread waits for the first."""
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + _LOCK_WAIT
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
