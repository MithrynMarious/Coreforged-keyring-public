"""A kit's guide, opened by the claim in the folder the buyer unzipped, with no `decode` step (UNBOXING-228 S-35).

A kit's zip holds its guide beside plugin/: a root guide such as BPB_RefinedWisdom1.md and journey/*.md, sealed for the
buyer. install-plugin installs plugin/ and nothing beside it, so the guide the buyer's agent reads sits in the folder the
buyer unzipped, and it stayed sealed until the buyer ran `coreforged-mcp decode` there.

install-plugin now looks for that folder beside the zip it was given, and remembers the nearest one (kit_folders.json, by
plugin): the folder counts only if its signature/manifest.json is, byte for byte, the signed manifest the installed copy
keeps, so it is this release of this kit and nothing else. The nearest is a folder named after the zip, one inside it,
the zip's own folder, then any other folder one or two levels under that, and only folders count toward the limit on
what is looked at, so a busy folder of files never hides it. A claim, in the menu or at the command line, then opens the
guides in the newest remembered folder with the claim it has just saved, and so does an install-plugin that comes after
the claim. Only one folder is ever opened, so no second copy of a kit gets its guide written out in the clear.

A guide is opened only when what the decoder makes of it has the sha-256 the signed manifest lists for it, and the new
text is written beside it and swapped in whole, so a guide is never left as text the release key didn't sign. A temporary
file a crash left beside a guide is swept at the next open. A folder that is a link, a junction or any other mount
point, or is on the network, is never looked in, remembered or written to, and every read opens without waiting and
reads only a regular file, so a pipe put in the manifest's or a guide's place holds nothing up. Nothing here is given,
reads or logs an Activation code or a key: the saved claim's records go to the decoder and no further, and every line it
logs is a count or a code. The decoder stays the terminal's fallback.

The saved code is read in one place, saved_claim. S-40 moves the codes into the KeyRing and changes that function alone;
a test holds this module to it.
"""
import hashlib
import json
import logging
import os
import stat
import tempfile

from coreforged_mcp import cfmcp_kit_signature as kit_signature
from coreforged_mcp import cfmcp_product_install as products

log = logging.getLogger("coreforged.products")

STORE = "kit_folders.json"
MANIFEST_ENTRY = "signature/manifest.json"
MAX_FOLDERS = 8  # remembered for each plugin, newest first
MAX_LOOKED_AT = 200  # folders beside the zip that are looked at for the kit folder: files and the named folder don't count
MAX_INSIDE_NAMED = 20  # folders looked at one level inside the folder named after the zip
MAX_STORE_BYTES = 64 * 1024
MAX_STORE_PLUGINS = 64  # plugins read from, and kept in, the store
MAX_PATH_CHARS = 1024  # a remembered path longer than this is no folder
MAX_MANIFEST_BYTES = 1024 * 1024
TEMP_PREFIX = ".cfmcp-guide-"  # the name a guide's temporary file starts with, so a crash's leftover can be told and swept

# What the buyer is told when the kit's folder couldn't be used or a guide stayed sealed. DRAFT, for his word and the
# wording pass.
SEALED_LINE = ("{n} guide(s) in the folder you unzipped the kit into are still sealed. Put that folder next to the kit's "
               "zip and install the kit again.")
NOT_FOUND_LINE = ("CoreForged couldn't use the folder you unzipped this kit into, so its guides there may still be sealed. "
                  "Put that folder next to the kit's zip, on this computer, and install the kit again.")
_NOT_USED = ("cut_short", "network", "link")  # why the folder couldn't be used: the scan stopped, it is on the network, or a link


def _store_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".coreforged", STORE)


def _a_network_path(path: str) -> bool:
    """Whether ``path`` is on the network: a UNC path (\\\\server\\share, \\\\?\\UNC\\..., //server/share) or, on Windows, a
    path on a network drive. A folder on the network is never looked in, remembered or written to."""
    if path.startswith(("\\\\", "//")):
        return True
    if os.name == "nt":
        drive = os.path.splitdrive(path)[0]
        if len(drive) == 2 and drive[1] == ":":
            try:
                import ctypes
                return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4  # DRIVE_REMOTE
            except Exception:
                return False
    return False


def _a_link(path: str) -> bool:
    """Whether ``path`` is a link, or on Windows a junction (a mount point): none is followed. A path that can't be looked at
    counts as one. os.path.islink is False for a junction, so the reparse tag is read."""
    try:
        found = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(found.st_mode):
        return True
    if getattr(found, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        tag = getattr(found, "st_reparse_tag", None)
        return tag is None or tag in (0xA0000003, 0xA000000C)  # a mount point (a junction) or a symbolic link
    return False


def _read_regular(path: str, limit: int) -> bytes | None:
    """The bytes of the regular file at ``path``, or None when it isn't one, is bigger than ``limit`` or can't be read. It is
    opened without waiting, so a pipe put in its place holds nothing up, and read only once fstat says it is a regular file,
    as cfmcp_docked's readers do."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        opened = os.fdopen(fd, "rb")
    except OSError:
        os.close(fd)
        return None
    try:
        with opened:
            if not stat.S_ISREG(os.fstat(opened.fileno()).st_mode):
                return None
            data = opened.read(limit + 1)
    except OSError:
        return None
    return data if len(data) <= limit else None


def _read_store() -> dict[str, list[str]]:
    """What is remembered, by plugin: an object of lists of absolute paths, at most MAX_STORE_PLUGINS plugins and MAX_FOLDERS
    local folders each. A path on the network, one too long or one that isn't absolute is dropped, and anything else is nothing."""
    raw = _read_regular(_store_path(), MAX_STORE_BYTES)
    if raw is None:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    found = {}
    for plugin, paths in list(data.items())[:MAX_STORE_PLUGINS]:
        if isinstance(plugin, str) and isinstance(paths, list):
            found[plugin] = [path for path in paths[:MAX_FOLDERS * 4] if isinstance(path, str) and len(path) <= MAX_PATH_CHARS
                             and os.path.isabs(path) and not _a_network_path(path)][:MAX_FOLDERS]
    return found


def _write_store(store: dict[str, list[str]]) -> None:
    path = _store_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=STORE + ".", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(store, f)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def recorded(plugin: str) -> list[str]:
    """The folders remembered for ``plugin``, newest first."""
    return list(_read_store().get(str(plugin), []))


def remember(plugin: str, folders: list[str]) -> None:
    """Remember ``folders`` for ``plugin``, ahead of those already kept, at most MAX_FOLDERS. A folder on the network is
    never remembered. Raises OSError."""
    local = [path for path in folders if isinstance(path, str) and len(path) <= MAX_PATH_CHARS and not _a_network_path(path)]
    store = _read_store()
    kept = list(dict.fromkeys([*local, *store.get(str(plugin), [])]))[:MAX_FOLDERS]
    if not kept:
        return
    store.pop(str(plugin), None)
    store[str(plugin)] = kept
    _write_store(dict(list(store.items())[-MAX_STORE_PLUGINS:]))


def _forget(plugin: str, folders: list[str]) -> None:
    store = _read_store()
    kept = [path for path in store.get(str(plugin), []) if path not in folders]
    if kept:
        store[str(plugin)] = kept
    else:
        store.pop(str(plugin), None)
    _write_store(store)


def _manifest_of(folder: str) -> bytes | None:
    return _read_regular(os.path.join(folder, *MANIFEST_ENTRY.split("/")), MAX_MANIFEST_BYTES)


def _folders_in(path: str, limit: int) -> list[str]:
    """The folders directly inside ``path``, sorted by name, at most ``limit``; files are never counted. Links aren't
    followed, and a junction is left out (_a_link)."""
    found = []
    try:
        with os.scandir(path) as entries:
            names = sorted(entry.name for entry in entries if entry.is_dir(follow_symlinks=False))
    except OSError:
        return []
    for name in names:
        inner = os.path.join(path, name)
        if not _a_link(inner):
            found.append(inner)
        if len(found) >= limit:
            break
    return found


def scan(zip_path: str, manifest: bytes) -> tuple[list[str], str | None]:
    """The folders beside the zip ``zip_path`` whose signature/manifest.json is ``manifest`` byte for byte, nearest first, and
    why none could be used when none was: "cut_short" when MAX_LOOKED_AT folders were looked at and more were left,
    "network" when the zip is on the network, else None. Nearest first is a folder named after the zip, the folders
    one level inside it, the zip's own folder, then the folders one level and two levels under that. Only folders count
    toward the limit, so a busy folder of files hides nothing; a link, a junction and a folder on the network are never
    looked in."""
    zip_path = os.path.abspath(zip_path)
    parent = os.path.dirname(zip_path)
    if _a_network_path(parent):
        return [], "network"
    named = os.path.join(parent, os.path.splitext(os.path.basename(zip_path))[0])
    candidates = []
    if os.path.isdir(named) and not _a_link(named):
        candidates += [named, *_folders_in(named, MAX_INSIDE_NAMED)]
    if not _a_link(parent):
        candidates.append(parent)
    looked, cut_short = 0, False
    for first in _folders_in(parent, MAX_LOOKED_AT + 1):
        if first == named:
            continue
        looked += 1
        if looked > MAX_LOOKED_AT:
            cut_short = True
            break
        candidates.append(first)
        for second in _folders_in(first, MAX_LOOKED_AT - looked + 1):
            looked += 1
            if looked > MAX_LOOKED_AT:
                cut_short = True
                break
            candidates.append(second)
        if cut_short:
            break
    found = [folder for folder in dict.fromkeys(candidates) if _manifest_of(folder) == manifest]
    return found, (None if found else "cut_short" if cut_short else None)


def find_kit_folders(zip_path: str, manifest: bytes) -> list[str]:
    """The folders scan finds, nearest first."""
    return scan(zip_path, manifest)[0]


def _installed_record(plugin_dir: str) -> bytes | None:
    return _read_regular(os.path.join(plugin_dir, kit_signature.RECORD_DIR, "manifest.json"), MAX_MANIFEST_BYTES)


def _signed_files(plugin_dir: str, plugin: str, raw: bytes) -> dict:
    """The signed manifest's entries and their sha-256: verified against the release key once one is pinned, else read
    as the installed record holds them. Raises KitRefused or ValueError."""
    if kit_signature.enforcing():
        files = kit_signature._installed_manifest(plugin_dir, plugin, None)["files"]
    else:
        files = json.loads(raw)["files"]
    if not isinstance(files, dict):
        raise ValueError("no files")
    return files


def _inside(folder: str, path: str) -> bool:
    """Whether ``path`` is, once its links are followed, still inside ``folder``: a guide reached through a link that
    leaves the folder is never read for opening or written."""
    root = os.path.normcase(os.path.realpath(folder)) + os.sep
    return os.path.normcase(os.path.realpath(path)).startswith(root)


def _write_whole(path: str, data: bytes) -> None:
    """``data`` in place of the file at ``path``, written beside it and swapped in whole. A failure takes the temporary
    file away; one a crash leaves is swept at the next open (_sweep)."""
    fd, temporary = tempfile.mkstemp(prefix=TEMP_PREFIX, suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise


def _sweep(folder: str, files: dict) -> None:
    """Take away what a crash left beside a guide: a regular file whose name _write_whole gave a temporary file, in each
    folder a signed guide sits in, so no guide's text in the clear stays behind a crash."""
    seen = set()
    for entry in files:
        if not kit_signature.sealable_guide(entry):
            continue
        directory = os.path.dirname(os.path.join(folder, *entry.split("/")))
        here = os.path.normcase(os.path.realpath(directory)) == os.path.normcase(os.path.realpath(folder))
        if directory in seen or not (here or _inside(folder, directory)):
            continue
        seen.add(directory)
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            leftover = os.path.join(directory, name)
            if name.startswith(TEMP_PREFIX) and name.endswith(".tmp") and not _a_link(leftover):
                try:
                    if os.path.isfile(leftover):
                        os.remove(leftover)
                except OSError:
                    pass


def open_in(folder: str, plugin_dir: str, plugin: str, records: list[tuple[str, str]]) -> dict:
    """Open the sealed guides in ``folder``, the kit's unzipped folder, with ``records``, the claim this computer has saved
    for the product: each guide the installed copy's signed manifest lists (sealable_guide), once it is the signed
    text. Returns {"opened": guides now open there, "sealed": guides left as they were, "problem": a code or None}.
    "not_this_kit" is a folder whose manifest isn't the installed copy's, "link" a folder that is a link or a junction
    and "network" one on the network, which nothing is read from or written to. A guide that doesn't open to the signed
    sha-256, can't be read or can't be written is left as it was and counted sealed. Never raises."""
    from coreforged_mcp.cfmcp_guidebook_decode import _decode_whole

    result = {"opened": 0, "sealed": 0, "problem": None}
    try:
        if _a_network_path(folder):
            result["problem"] = "network"
            return result
        if _a_link(folder):
            result["problem"] = "link"
            return result
        raw = _installed_record(plugin_dir)
        if raw is None:
            result["problem"] = "no_record"
            return result
        if _manifest_of(folder) != raw:
            result["problem"] = "not_this_kit"
            return result
        files = _signed_files(plugin_dir, plugin, raw)
    except (kit_signature.KitRefused, ValueError, KeyError, TypeError, RecursionError):
        result["problem"] = "record"
        return result
    _sweep(folder, files)
    for entry, digest in files.items():
        if not kit_signature.sealable_guide(entry):
            continue
        path = os.path.join(folder, *entry.split("/"))
        if not _inside(folder, path):
            continue  # a link that leaves the folder is never followed
        data = _read_regular(path, kit_signature.MAX_SEALED_GUIDE_BYTES)
        if data is None:
            continue  # not in this folder, not a regular file or too big: nothing to open
        if hashlib.sha256(data).hexdigest() == digest:
            result["opened"] += 1
            continue
        try:
            cleartext, status = _decode_whole(data.decode("utf-8"), "", "", choices=records)
            opens = status == "decoded" and isinstance(cleartext, str)
            opens = opens and hashlib.sha256(cleartext.encode("utf-8")).hexdigest() == digest
            if opens:
                _write_whole(path, cleartext.encode("utf-8"))
        except Exception:  # a guide that doesn't open, or can't be written, is left as it was
            opens = False
        result["opened" if opens else "sealed"] += 1
    return result


def saved_claim(plugin: str) -> list[tuple[str, str]]:
    """The only place this module gets the Activation code: the records, (code, product slug), this computer has saved for
    ``plugin``'s product, from wherever the claim keeps them, or none. S-40 moves the codes into the KeyRing and changes
    this function alone. Whoever calls it passes the records to the decoder and no further, and logs nothing of them."""
    return kit_signature.claimed_records_for(plugin)


def open_for(plugin: str, plugin_dir: str) -> dict:
    """Open the guides in the newest folder remembered for ``plugin`` that is still this kit's (open_in), with the claim this
    computer has saved for it, and forget a folder that has gone, isn't this kit any more, is a link or a junction, or is on
    the network. Only that one folder is opened. Returns open_in's counts, and the first problem, "not_claimed" when no
    claim is saved for the product. Never raises."""
    total = {"opened": 0, "sealed": 0, "problem": None}
    try:
        folders = recorded(plugin)
        if not folders:
            return total
        records = saved_claim(plugin)
        if not records:
            total["problem"] = "not_claimed"
            return total
        gone = []
        for folder in folders:
            if _a_network_path(folder) or _a_link(folder):
                gone.append(folder)
                total["problem"] = total["problem"] or ("network" if _a_network_path(folder) else "link")
                continue
            if not os.path.isdir(folder):
                gone.append(folder)
                continue
            got = open_in(folder, plugin_dir, plugin, records)
            if got["problem"] == "not_this_kit":
                gone.append(folder)
                total["problem"] = total["problem"] or got["problem"]
                continue
            total["opened"] += got["opened"]
            total["sealed"] += got["sealed"]
            total["problem"] = total["problem"] or got["problem"]
            break  # the nearest is the one: no other copy of the kit gets its guide written out
        if gone:
            _forget(plugin, gone)
    except Exception as error:  # the log names the kind of fault and nothing it held
        log.warning("The kit folder's guides weren't opened for %s (%s)", plugin, type(error).__name__)
        total["problem"] = "error"
    log.info("Kit folder guides for %s: %d open, %d sealed", plugin, total["opened"], total["sealed"])
    return total


def open_after_claim(slug: str) -> dict:
    """The command line's claim takes the same guide step the menu's does: open the guides in the folder remembered for the
    product ``slug`` names, whose copy sits in ~/.coreforged/plugins (open_for). Never raises."""
    total = {"opened": 0, "sealed": 0, "problem": None}
    try:
        product = products.product_for(slug)
        if product is not None:
            total = open_for(product.plugin, os.path.join(os.path.expanduser("~"), ".coreforged", "plugins", product.plugin))
    except Exception as error:
        log.warning("The kit folder's guides weren't opened after the claim (%s)", type(error).__name__)
        total["problem"] = "error"
    return total


def lines_for(result: dict) -> list[str]:
    """What the buyer is told of the kit folder after an install or a claim: how many guides stayed sealed, or that the folder
    couldn't be used, and nothing when all is well or there is no folder to speak of. DRAFT words (SEALED_LINE, NOT_FOUND_LINE)."""
    if result.get("sealed"):
        return [SEALED_LINE.format(n=result["sealed"])]
    if result.get("problem") in _NOT_USED or result.get("scan") in _NOT_USED:
        return [NOT_FOUND_LINE]
    return []


def after_install(zip_path: str, plugin: str, plugin_dir: str) -> dict:
    """install-plugin's step once a kit is installed at ``plugin_dir``: remember the nearest folder the buyer unzipped
    ``zip_path`` into, if it sits beside it, and open its guides when the claim is already saved. Returns open_for's
    answer, and "scan": why no folder could be used (scan), or None. Never raises."""
    why = None
    try:
        raw = _installed_record(plugin_dir)
        folders, why = scan(zip_path, raw) if raw is not None else ([], None)
        if folders:
            remember(plugin, folders[:1])
    except Exception as error:
        log.warning("The kit's folder wasn't remembered for %s (%s)", plugin, type(error).__name__)
    return {**open_for(plugin, plugin_dir), "scan": why}
