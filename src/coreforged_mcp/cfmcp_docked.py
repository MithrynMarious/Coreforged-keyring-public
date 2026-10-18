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
"""
# debt: no longer read at start (docking is on demand) | revisit: UNBOXING-228 S-23
import contextlib
import json
import os
import stat
import tempfile
import time

from coreforged_mcp.cfmcp_product_install import _PLUGIN_NAME, _PRODUCTS

FILE_NAME = "docked.json"
VERSION = 2
MAX_BYTES = 16 * 1024
MAX_ENTRIES = 64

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
    _check(name)
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _locked(path):
        kept = _kept(path)
        if name in kept:
            return False
        if len(kept) >= MAX_ENTRIES:
            raise DockedListRefused("full")
        _write(path, [*kept, name])
    return True


def remove_docked(name: str) -> bool:
    """Take ``name``, a product's plugin name, off the list. Returns whether the list changed: False when it wasn't
    there. Raises as add_docked does."""
    _check(name)
    path = _path()
    if not os.path.lexists(path):
        return False
    with _locked(path):
        kept = _kept(path)
        if name not in kept:
            return False
        _write(path, [entry for entry in kept if entry != name])
    return True


def _path() -> str:
    """~/.coreforged/docked.json, worked out each time: the home folder is read when the file is used."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", FILE_NAME)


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


def _load(path: str) -> tuple[dict | None, str | None]:
    """docked.json's object when it is version 2 with a list to dock, else None and a code for what is wrong with it
    (_FILE_REASONS). Raises OSError when the file can't be opened or read. It opens without waiting, so a pipe put in
    the file's place can't hold up the gateway's start."""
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
    if whole and version > VERSION:
        return None, "newer"
    if not whole or version != VERSION:
        return None, "not_version"
    if not isinstance(data.get("dock"), list):
        return None, "no_list"
    return data, None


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
    """What a write keeps of docked.json: each of its first MAX_ENTRIES entries shaped like a plugin name, but the
    KeyRing and repeats, in its order. Nothing when there is no file or it isn't a list this gateway reads, which the
    write then replaces. Raises DockedListRefused("newer") for a file a newer gateway wrote."""
    if not os.path.lexists(path):
        return []
    data, problem = _load(path)
    if problem == "newer":
        raise DockedListRefused("newer")
    if data is None:
        return []
    bundled = _products()[1]
    kept = []
    for entry in data["dock"][:MAX_ENTRIES]:
        if isinstance(entry, str) and _PLUGIN_NAME.fullmatch(entry) and entry not in bundled and entry not in kept:
            kept.append(entry)
    return kept


def _write(path: str, names: list[str]) -> None:
    """docked.json as version 2 listing ``names``, through a temporary file of its own in the same folder and one
    replace, so a failure leaves the earlier file as it was and no temporary file behind."""
    fd, temporary = tempfile.mkstemp(prefix=FILE_NAME + ".", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps({"version": VERSION, "dock": names}).encode("ascii"))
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
def _locked(path: str):
    """Hold the OS lock on docked.json.lock beside ``path``, waiting up to _LOCK_WAIT seconds for another holder before
    raising DockedListRefused("busy"). Each holder opens the lock file for itself, so the lock holds across processes
    and across threads, and it lets go if its holder dies. Don't nest it: a second hold in one thread waits for the
    first."""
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
