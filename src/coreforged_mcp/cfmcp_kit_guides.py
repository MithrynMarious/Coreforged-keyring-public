"""A kit's guide, opened by the claim in the folder the buyer unzipped, with no `decode` step.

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
file a crash left beside a guide is swept at install and at the next open, once it is older than _TEMP_AGE_S, so a
guide that another open is writing is left alone. A folder that is a link, a junction or any other mount
point, or is on the network, is never looked in, remembered or written to. Only the folder itself is judged, though: a
link higher up its path, such as a Downloads folder that is a junction or a symbolic link to a network share, is
followed, since the path alone can't tell the buyer's own redirect from anyone else's. Every read opens without waiting and
reads only a regular file, so a pipe put in the manifest's or a guide's place holds nothing up. Nothing here is given,
reads or logs an Activation code or a key: the saved claim's records go to the decoder and no further, and every line it
logs is a count or a code. The decoder stays the terminal's fallback.

The records of the folders it remembers, with the installed copy's, also tell install-plugin which skills in
~/.claude/skills are the kit's own (skill_records, own_skill_record, at the end of this file): it replaces those
without asking, and asks only about a skill its owner wrote.

The saved code is read in one place, saved_claim. Moving the codes into the KeyRing changes that function alone;
a test holds this module to it.
"""
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import time
from typing import NamedTuple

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
_TEMP_AGE_S = 60  # a leftover temporary file is swept only once it is this old, so a write that is under way is left alone
TEMP_PREFIX = ".cfmcp-guide-"  # the name a guide's temporary file starts with, so a crash's leftover can be told and swept

# What the buyer is told when a guide stayed sealed or the kit's folder couldn't be used, one line for each cause (lines_for).
# No line tells the buyer to move a folder that is already beside the zip.
SEALED_LINE = ("{n} guide(s) in the folder you unzipped the kit into are still locked. Install the kit again. If they "
               "stay locked, write to corporate@coreforged.com.")
OTHER_CODE_LINE = ("{n} guide(s) in the folder you unzipped the kit into were locked with a different Activation code than "
                   "the one on this computer, so CoreForged left them alone. In your CoreForged menu (coreforged-mcp menu), add the "
                   "Activation code that came with this kit. It replaces the one on this computer. If they stay "
                   "locked, install the kit again.")
CHANGED_LINE = ("{n} guide(s) in the folder you unzipped the kit into aren't the original guides for this kit, so "
                "CoreForged left them as they were. To get fresh ones, unzip the kit again into that same folder and "
                "replace the files when asked. That undoes any changes you made to them. If your computer won't "
                "replace them, copy the kit's zip into a new folder of its own and unzip it there instead. Then "
                "install the kit again, using the zip you just unzipped. If it happens again, write to "
                "corporate@coreforged.com.")
DAMAGED_LINE = ("CoreForged can't read {n} guide(s) in the folder you unzipped the kit into, so no action could be "
                "taken. They may be damaged. To get fresh ones, unzip the kit again into that same folder and replace "
                "the files when asked. That undoes any changes you made to them. If your computer won't replace "
                "them, copy the kit's zip into a new folder of its own and unzip it there instead. Then install the "
                "kit again, using the zip you just unzipped. If it happens again, write corporate@coreforged.com.")
WRITE_REFUSED_LINE = ("CoreForged couldn't unlock {n} guide(s), because it couldn't save to the folder you unzipped the "
                      "kit into. Close any program that has a guide open. Check that the folder isn't read-only and "
                      "that antivirus isn't blocking it. Then install the kit again.")
CUT_SHORT_LINE = ("CoreForged couldn't find the folder you unzipped the kit into, because there are too many folders "
                  "beside the kit's zip. Put the zip in a folder of its own and unzip the kit there. Then install the "
                  "kit again, using the zip in its new place.")
NETWORK_LINE = ("The folder you unzipped the kit into is on a network drive, and CoreForged unlocks guides only in a "
                "folder on this computer. Copy the kit's zip to this computer and unzip it there. Then install the "
                "kit again, using the copy.")
NOT_FOUND_LINE = ("CoreForged can't use the folder you unzipped the kit into. It may have been moved or deleted, or it "
                  "may be a link to another folder. Copy the kit's zip into an ordinary folder on this computer and "
                  "unzip it there. Then install the kit again, using the copy.")
_LINES = {"other_code": OTHER_CODE_LINE, "changed": CHANGED_LINE, "damaged": DAMAGED_LINE, "write_refused": WRITE_REFUSED_LINE,
          "cut_short": CUT_SHORT_LINE, "network": NETWORK_LINE, "link": NOT_FOUND_LINE}  # each cause's own line, by the code open_in, open_for and scan give
_SEALED_CAUSES = ("other_code", "changed", "damaged", "write_refused")  # why a guide stays sealed, in the order lines_for tells them
# What the decoder's own status says of a guide it couldn't open: only wrong_shard means it is sealed for another Activation
# code. A guide that isn't encrypted at all, or that opens to text the signed manifest doesn't list, isn't the signed guide.
_CAUSE_OF_STATUS = {"wrong_shard": "other_code", "not_encrypted": "changed", "damaged": "damaged"}
# A status this map doesn't know, a decoder that raises and a regular guide file that can't be read say nothing about why a guide
# stayed sealed: that guide is "unknown", which counts as locked, since it is still sealed, and is told with SEALED_LINE, which
# gives no cause. A folder, a pipe or the like where a guide should be, or a file where its folder should be, is "damaged".


class _Cause(str):
    """The code of the first cause a guide stayed sealed for, which also holds how many guides stayed sealed for each cause
    (.counts), so lines_for words each line with its own count. It is the plain string a test compares, so open_in's answer
    keeps its three keys."""

    def __new__(cls, code: str, counts: dict[str, int]):
        made = super().__new__(cls, code)
        made.counts = dict(counts)
        return made


def _store_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".coreforged", STORE)


# debt: a POSIX mount of NFS or SMB isn't known as the network, since only a UNC path and a Windows network drive are | revisit: when a POSIX build runs the kit folder step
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
    as cfmcp_docked's readers do. A path that can't be opened at all, a name with a NUL in it among them, is no file."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
    except (OSError, ValueError):
        return None
    try:
        opened = os.fdopen(fd, "rb")
    except (OSError, ValueError):
        os.close(fd)
        return None
    try:
        with opened:
            if not stat.S_ISREG(os.fstat(opened.fileno()).st_mode):
                return None
            data = opened.read(limit + 1)
    except (OSError, ValueError):
        return None
    return data if len(data) <= limit else None


def _unread_cause(folder: str, entry: str) -> str | None:
    """Why the guide ``entry`` of the kit in ``folder`` couldn't be read, once _read_regular has said it can't. None when it isn't
    there, or a folder on the way to it isn't, so there is nothing to open. "damaged" when no guide can be read from what is
    there: a folder, a pipe or another file that isn't a regular one where the guide should be, or a file where one of its folders
    should be (Windows says a path through a file isn't found, as it does a path that leads nowhere, so each folder on the way is
    looked at). "unknown" when a regular file is there and can't be read (another program or antivirus holds it, this account is
    refused it, it is over the limit), or when something on the way can't be looked at: it may be a sealed guide, so it is locked."""
    parts = entry.split("/")
    for depth in range(1, len(parts) + 1):
        try:
            found = os.stat(os.path.join(folder, *parts[:depth]))
        except FileNotFoundError:
            return None
        except NotADirectoryError:
            return "damaged"
        except OSError:
            return "unknown"
        is_the_guide = depth == len(parts)
        if not (stat.S_ISREG(found.st_mode) if is_the_guide else stat.S_ISDIR(found.st_mode)):
            return "damaged"
    return "unknown"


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


# debt: a guide's write held up for longer than _TEMP_AGE_S can have its temporary file swept by a second open, which fails that write and leaves the guide sealed, never half written | revisit: if a buyer is told a write was refused with nothing else holding the folder
def _sweep(folder: str, files: dict) -> None:
    """Take away what a crash left beside a guide: a regular file, older than _TEMP_AGE_S, whose name _write_whole gave a temporary file, in each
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
                    if os.path.isfile(leftover) and time.time() - os.stat(leftover).st_mtime > _TEMP_AGE_S:
                        os.remove(leftover)
                except OSError:
                    pass


BOX_OWN = "the installed kit's own folder"
BOX_UNZIPPED = "the unzipped folder of the installed kit (its signed record is the installed copy's)"
BOX_REMEMBERED = "a remembered unzipped folder (no installed kit's record here to check it against)"
BOX_TREE = "the kit's own folder (no installed kit's record here)"


def _release_of(raw: bytes | None) -> str | None:
    """The release a signed record names, when it names one."""
    try:
        data = json.loads(raw) if raw else None
    except (ValueError, RecursionError):
        return None
    for holder in (data, data.get("manifest") if isinstance(data, dict) else None):
        if isinstance(holder, dict):
            for key in ("version", "release", "kit_version"):
                if isinstance(holder.get(key), (str, int, float)) and not isinstance(holder.get(key), bool):
                    return str(holder[key])[:40]
    return None


def _why_not_installed(folder: str, theirs: bytes | None, record: bytes) -> str:
    """Why a remembered folder isn't the installed kit's, in words."""
    if not os.path.isdir(folder):
        return "the folder is gone"
    if theirs is None:
        return "it has no signed record the box can read (signature/manifest.json)"
    mine, other = _release_of(record), _release_of(theirs)
    if mine and other and mine != other:
        return f"it is release {other} of the kit, and the installed kit is release {mine}"
    return "its signed record isn't the installed kit's, so it isn't this release of the kit"


def box_folders(plugin: str, plugin_dir: str, own: tuple) -> dict:
    """Where a kit's stage box looks for its guide and checklist, in order, what it leaves out and why, and the signed record each file is held to:
    {"roots": (...), "labels": (...), "ignored": ((folder, why), ...), "installed": bool, "signed": ((entry, sha-256), ...) or None}.

    With a kit installed (``plugin_dir`` keeps the signed record install-plugin wrote), the installed kit comes first: its own folder, ``plugin_dir``
    and no other, since the folder above it holds every installed kit. A remembered folder follows only if its signed record is, byte for byte, the
    installed copy's, since install-plugin installs plugin/ and nothing beside it, so the guide of the installed release sits in the folder that was
    unzipped. Any other remembered folder, another release or another signed record, is left out and named in ``ignored`` with its reason. ``signed``
    is the installed record's list of files and their sha-256: the box reads a guide file only if it is the one the record lists. A record that can't be
    read or checked leaves the box nothing to read. With no kit installed there is no record to hold a folder or a file to: the remembered folders
    come first, newest first, then ``own``, and the labels say so."""
    remembered = recorded(plugin)
    record = _installed_record(plugin_dir)
    if record is None:
        roots = (*remembered, *own)
        return {"roots": roots, "labels": (*([BOX_REMEMBERED] * len(remembered)), *([BOX_TREE] * len(own))), "ignored": (), "installed": False, "signed": None}
    try:
        files = _signed_files(plugin_dir, plugin, record)
    except (kit_signature.KitRefused, ValueError, KeyError, TypeError, RecursionError):
        return {"roots": (), "labels": (), "installed": True, "signed": (),
                "ignored": ((plugin_dir, "the installed kit's signed record can't be read or checked, so no guide file is trusted"),)}
    signed = tuple(sorted((entry, digest) for entry, digest in files.items() if isinstance(entry, str) and isinstance(digest, str)))
    kept, ignored = [], []
    for folder in remembered:
        theirs = _manifest_of(folder)
        if theirs is not None and theirs == record:
            kept.append(folder)
        else:
            ignored.append((folder, _why_not_installed(folder, theirs, record)))
    return {"roots": (plugin_dir, *kept), "labels": (BOX_OWN, *([BOX_UNZIPPED] * len(kept))), "ignored": tuple(ignored), "installed": True, "signed": signed}


# ``seen``, when a list is given, takes the signed name of each guide that is open in the folder when this returns, which is how claim
# tells which guide it opened (opened_message). The answer gains nothing: its keys stay opened, sealed and problem.
def open_in(folder: str, plugin_dir: str, plugin: str, records: list[tuple[str, str]], *, seen: list | None = None) -> dict:
    """Open the sealed guides in ``folder``, the kit's unzipped folder, with ``records``, the claim this computer has saved
    for the product: each guide the installed copy's signed manifest lists (sealable_guide), once it is the signed
    text. Returns {"opened": guides now open there, "sealed": guides left as they were, "problem": a code or None}.
    "not_this_kit" is a folder whose manifest isn't the installed copy's, "link" a folder that is a link or a junction
    and "network" one on the network, which nothing is read from or written to. A guide that doesn't open to the signed
    sha-256 is left as it was and counted sealed, with the cause the decoder's own status gives ("other_code": it is sealed
    for another Activation code; "changed": it isn't the text CoreForged signed, as an edit or a guide that was never sealed
    isn't; "damaged": it can't be read as a guide, or a folder, a pipe or another file that isn't a regular one is where it should
    be, or a file is where one of its folders should be), "write_refused" when it opens and can't be written, or "unknown" when the decoder raised or gave a
    status the map doesn't know, or the guide is a regular file that can't be read (another program or antivirus holds it, this
    account is refused it, it is over MAX_SEALED_GUIDE_BYTES): it is still sealed, so it counts as locked. A guide
    that isn't in the folder, or is behind a link that leaves it, is nothing to open and isn't counted. The first cause is
    the problem, and it holds how many guides stayed sealed for each (_Cause). Never raises."""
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
    counts: dict[str, int] = {}  # how many guides stayed sealed, by the cause
    for entry, digest in files.items():
        if not kit_signature.sealable_guide(entry):
            continue
        path = os.path.join(folder, *entry.split("/"))
        if not _inside(folder, path):
            continue  # a link that leaves the folder is never followed
        data = _read_regular(path, kit_signature.MAX_SEALED_GUIDE_BYTES)
        if data is None:
            why = _unread_cause(folder, entry)
            if why is None:
                continue  # not in this folder: nothing to open
            # Something is there and can't be read. A regular file (another program or antivirus holds it, this account is refused
            # it, it is over the limit) may be a sealed guide, and nothing says why it stays sealed: "unknown", which is locked.
            # Anything else (a folder, a pipe, a file where a folder should be) is no guide at all: "damaged".
            result["sealed"] += 1
            counts[why] = counts.get(why, 0) + 1
            continue
        if hashlib.sha256(data).hexdigest() == digest:
            result["opened"] += 1
            if seen is not None:
                seen.append(entry)
            continue
        cause = "unknown"  # until the decoder says why, a guide that stays sealed is locked: nothing says it is anything else
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            cause = "damaged"  # its bytes aren't text, so it can't be a guide at all
        else:
            try:
                cleartext, status = _decode_whole(text, "", "", choices=records)
                cause = _CAUSE_OF_STATUS.get(status, "unknown")  # a status the map doesn't know says nothing about why
                if status == "decoded" and isinstance(cleartext, str):
                    cause = "changed"  # it opens, to text CoreForged didn't sign, unless the hash says it is the signed text
                    if hashlib.sha256(cleartext.encode("utf-8")).hexdigest() == digest:
                        cause = "write_refused"  # it opens to the signed text: what can still fail is the write
                        _write_whole(path, cleartext.encode("utf-8"))
                        cause = None
            except Exception:  # a decoder that raises says nothing about why either (unknown); a refused write is write_refused
                pass
        if cause is None:
            result["opened"] += 1
            if seen is not None:
                seen.append(entry)
        else:
            result["sealed"] += 1
            counts[cause] = counts.get(cause, 0) + 1
    if counts:  # the first cause is the problem, and it carries the count for each
        result["problem"] = _Cause(next(iter(counts)), counts)
    return result


def saved_claim(plugin: str) -> list[tuple[str, str]]:
    """The only place this module gets the Activation code: the records, (code, product slug), this computer has saved for
    ``plugin``'s product, from wherever the claim keeps them, or none. Moving the codes into the KeyRing changes
    this function alone. Whoever calls it passes the records to the decoder and no further, and logs nothing of them."""
    return kit_signature.claimed_records_for(plugin)


def open_for(plugin: str, plugin_dir: str, *, seen: list | None = None) -> dict:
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
            got = (open_in(folder, plugin_dir, plugin, records) if seen is None
                   else open_in(folder, plugin_dir, plugin, records, seen=seen))
            if got["problem"] == "not_this_kit":
                gone.append(folder)
                total["problem"] = total["problem"] or got["problem"]
                continue
            total["opened"] += got["opened"]
            total["sealed"] += got["sealed"]
            total["problem"] = got["problem"]  # the folder that is used decides: a link or a folder that wasn't this kit, passed over, is no problem once an older one opens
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


# The guide each product ships inside its own zip, by plugin: a file in the root of the folder the buyer unzipped the kit into.
# A product with a name here has no guidebook (.gbk) to download. The names are the ones FoundryLine's assemblers zip the guides
# under (foundryline/output/<kit>/); a test holds this table to the catalog and, where claudecode is beside this checkout, to
# the kits. Financial Foundation's has no number in it, as FoundryLine's has none.
KIT_GUIDES = {
    "keyring": "CFKR_RefinedWisdom1.md",
    "digital-analytics": "DAM_RefinedWisdom1.md",
    "paid-media": "PMM_RefinedWisdom1.md",
    "eom": "EOM_RefinedWisdom1.md",
    "business-plan": "BPB_RefinedWisdom1.md",
    "financial-foundation": "FF_RefinedWisdom.md",
}
# What claim says when it decrypted nothing and the claimed product's guide is in its zip: where the guide is, and how to open it
# with the code this computer now holds. The advice to download a .gbk is for a product with no name in KIT_GUIDES.
IN_THE_ZIP_LINES = (
    "\n  Your guide, {guide}, came inside the kit's zip, so there is no guidebook to download."
    "\n  It is in the folder you unzipped the kit into. To open it, go into that folder and run:"
    "\n    coreforged-mcp decode .\n"
)


def guide_in_zip(slug: str) -> str | None:
    """The file name of the guide the product ``slug`` names ships inside its own zip, or None for a slug this gateway doesn't
    know, whose download may be a guidebook (.gbk) the buyer places by hand."""
    product = products.product_for(slug)
    return KIT_GUIDES.get(product.plugin) if product is not None else None


def in_the_zip_message(slug: str) -> str | None:
    """What claim prints, in place of the .gbk advice, for the product ``slug`` names when its guide is in its zip
    (IN_THE_ZIP_LINES with the guide's file name), or None when it isn't (guide_in_zip)."""
    guide = guide_in_zip(slug)
    return IN_THE_ZIP_LINES.format(guide=guide) if guide else None


# What claim says when the guide the claimed product ships in its zip is open in the folder its kit was unzipped into, whether this claim
# opened it or it was open already. The guide is named by its file name from KIT_GUIDES, never from the folder, and no path is told.
# The second line is the one IN_THE_ZIP_LINES has.
OPENED_LINES = (
    "\n  Your guide, {guide}, is open and ready to read."
    "\n  It is in the folder you unzipped the kit into.\n"
)


def opened_message(slug: str) -> str | None:
    """What claim prints, after the lines for guides that stayed sealed, when the guide the product ``slug`` names ships in its zip and is
    open in the folder remembered for its kit (OPENED_LINES with the guide's file name). None when it isn't, when only another file of the
    kit is open (a journey/ guide), when the product has no guide in a zip, and when looking fails. It asks open_for again, for the names
    of the guides that are open: a second look at the same folder. Never raises."""
    try:
        guide, product = guide_in_zip(slug), products.product_for(slug)
        if guide is None or product is None:
            return None
        seen: list[str] = []
        open_for(product.plugin, os.path.join(os.path.expanduser("~"), ".coreforged", "plugins", product.plugin), seen=seen)
        return OPENED_LINES.format(guide=guide) if guide in seen else None
    except Exception as error:  # the log names the kind of fault and nothing it held
        log.warning("The open guide wasn't looked for after the claim (%s)", type(error).__name__)
        return None


def lines_for(result: dict) -> list[str]:
    """What the buyer is told of the kit folder after an install or a claim: for guides that stayed sealed, a line for each
    cause with the number of guides it kept sealed (open_in's problem holds them, _Cause): sealed for another Activation
    code, not the guides CoreForged signed, damaged, or a write that was refused. Otherwise a line for the scan cut short
    among too many folders, a folder on the network or a link (_LINES). A guide that stayed sealed with no cause given gets
    SEALED_LINE, and all being well, or no folder to speak of, nothing."""
    problem = result.get("problem")
    counts = getattr(problem, "counts", None)
    if counts:
        lines = [_LINES[cause].format(n=counts[cause]) for cause in _SEALED_CAUSES if counts.get(cause)]
        unnamed = max(result.get("sealed") or 0, sum(counts.values())) - sum(counts.get(cause, 0) for cause in _SEALED_CAUSES)
        if unnamed > 0:  # guides of an unknown cause, or that the counts leave out, are still sealed: SEALED_LINE, which gives no cause
            lines.append(SEALED_LINE.format(n=unnamed))
        return lines
    cause = next((code for code in (problem, result.get("scan")) if code in _LINES), None)
    if cause:
        return [_LINES[cause].format(n=result.get("sealed") or 0)]
    if result.get("sealed"):
        return [SEALED_LINE.format(n=result["sealed"])]
    return []


def locked_and_not_signed(result: dict) -> tuple[int, int]:
    """(locked, not_signed) among the guides an open_for or open_in answer says stayed sealed. not_signed is the guides that
    aren't the ones CoreForged signed (an edit, a guide never sealed, another release) or are damaged: they are not locked,
    and the menu says so in words of their own. Everything else that stayed sealed is locked, whatever the counts name: sealed
    for another Activation code, a write that was refused, a cause unknown, and a guide the counts leave out, so counts that
    don't add up can't hide one. An answer that counts no cause gives every sealed guide as locked."""
    sealed = result.get("sealed") or 0
    counts = getattr(result.get("problem"), "counts", None)
    if not counts:
        return sealed, 0
    not_signed = counts.get("changed", 0) + counts.get("damaged", 0)
    return max(max(sealed, sum(counts.values())) - not_signed, 0), not_signed


def _sweep_at_install(folder: str, plugin_dir: str, plugin: str, raw: bytes) -> None:
    """install-plugin takes away what a crash left beside a guide in the folder it has just remembered, as the next open
    does (_sweep), so no guide's text in the clear waits for a claim. Never raises."""
    try:
        _sweep(folder, _signed_files(plugin_dir, plugin, raw))
    except Exception:  # the next open sweeps it
        pass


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
            _sweep_at_install(folders[0], plugin_dir, plugin, raw)
    except Exception as error:
        log.warning("The kit's folder wasn't remembered for %s (%s)", plugin, type(error).__name__)
    return {**open_for(plugin, plugin_dir), "scan": why}


# --- Which skills in ~/.claude/skills are the kit's own ---------------------------------------------------------------
# install-plugin stopped on every skill in the skills folder whose text wasn't the new copy's, so a skill an earlier release
# of the kit had written (DAM's newTag, which most releases change) stopped an install just as a skill its owner wrote did.
# The answer was already on the disk: a kit's signed manifest lists the sha-256 of every skills/*.md the kit shipped. A skill
# folder whose SKILL.md has its hash in such a record holds text CoreForged shipped, so replacing it takes nothing the owner
# wrote. Two records count, each only once the release key verifies it for this kit, as the dock's own check does: the
# installed copy's (_kit_signature/manifest.json beside manifest.sig), and a remembered kit folder's (signature/manifest.json
# beside manifest.sig, in a folder the buyer unzipped an earlier release into). A record that is missing, can't be read, is
# signed by another key or for another product, or was altered after it was signed counts for nothing, and so does every
# record while no release key is pinned. The skill's file is hashed as it lies and with each CRLF read as LF: the zip's lines
# end in LF, and the install writes them CRLF on Windows. A skill that is a link, or whose SKILL.md is, is never the kit's
# own, since replacing it would write through the link.

SKILL_ENTRY = re.compile(r"skills/[^/]+\.md")  # the zip entries install-plugin installs as skills, as the manifest names them
MAX_SKILL_BYTES = 1024 * 1024  # a SKILL.md over this is no kit's skill
RECORD_INSTALLED, RECORD_FOLDER = "installed", "folder"  # where a record was found


class SkillRecord(NamedTuple):
    """A checked record: ``where`` it was found, its ``fingerprint`` (the sha-256 of the signed manifest, as
    cfmcp_kit_signature.installed_fingerprint gives it) and the sha-256 of each skill it lists."""
    where: str
    fingerprint: str
    skills: frozenset
    kit: str = ""  # the kit the signed record is for, as the release key verified it
    version: str = ""  # the version the record gives that kit ("" when it gives none)


def _record_version(manifest: dict, manifest_path: str) -> str:
    """The version a signed record names for its kit: the manifest's own ``version`` where it has one, else the ``version`` in the plugin.json beside the record, only if
    that file is the one the manifest lists (its sha-256, as it lies or with each CRLF read as LF). "" when the record gives none."""
    import json as _json
    version = manifest.get("version")
    if isinstance(version, str) and version:
        return version
    files = manifest["files"]
    listed = files.get("plugin.json") or files.get("plugin/plugin.json")
    data = _read_regular(os.path.join(os.path.dirname(os.path.dirname(manifest_path)), "plugin.json"), kit_signature.MAX_RECORD_BYTES)
    if data is None or listed not in (hashlib.sha256(data).hexdigest(), hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()):
        return ""
    try:
        found = _json.loads(data.decode("utf-8")).get("version")
    except (ValueError, AttributeError):
        return ""
    return found if isinstance(found, str) else ""


def _checked_skill_record(manifest_path: str, signature_path: str, plugin: str, where: str) -> SkillRecord | None:
    """The record at ``manifest_path`` once the release key verifies ``signature_path``'s signature over those bytes and the
    manifest is ``plugin``'s, else None. Each is read as a regular file only, so a pipe put in its place holds nothing up."""
    signed = _read_regular(manifest_path, kit_signature.MAX_RECORD_BYTES)
    signature = _read_regular(signature_path, kit_signature._MAX_SIGNATURE_BYTES)
    if signed is None or signature is None:
        return None
    try:
        manifest = kit_signature._verified(signed, signature, plugin, None)
    except (kit_signature.KitRefused, ValueError):
        return None
    skills = frozenset(digest for entry, digest in manifest["files"].items() if SKILL_ENTRY.fullmatch(entry))
    kit_name = manifest["plugin"] if isinstance(manifest.get("plugin"), str) else ""
    return SkillRecord(where, hashlib.sha256(signed).hexdigest(), skills, kit_name, _record_version(manifest, manifest_path)) if skills else None


def skill_records(plugin: str, plugin_dir: str) -> list[SkillRecord]:
    """The checked records of kit ``plugin`` that list a skill: the installed copy's at ``plugin_dir`` first, then each
    remembered kit folder's, newest first. A remembered folder that is a link is never looked in."""
    record = os.path.join(plugin_dir, kit_signature.RECORD_DIR)
    found = [_checked_skill_record(os.path.join(record, kit_signature.RECORD_MANIFEST),
                                   os.path.join(record, kit_signature.RECORD_SIGNATURE), plugin, RECORD_INSTALLED)]
    for folder in recorded(plugin):
        if not _a_link(folder):
            found.append(_checked_skill_record(os.path.join(folder, *MANIFEST_ENTRY.split("/")),
                                               os.path.join(folder, *kit_signature.SIGNATURE_ENTRY.split("/")),
                                               plugin, RECORD_FOLDER))
    return [record for record in found if record is not None]


def _skill_digests(folder: str) -> set[str]:
    """The sha-256 of the SKILL.md in ``folder``, as it lies and with each CRLF read as LF. Empty when the folder or the
    file is a link, or the file isn't a regular one that can be read."""
    path = os.path.join(folder, "SKILL.md")
    if _a_link(folder) or os.path.islink(path):
        return set()
    data = _read_regular(path, MAX_SKILL_BYTES)
    if data is None:
        return set()
    return {hashlib.sha256(data).hexdigest(), hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()}


def own_skill_record(folder: str, records: list[SkillRecord]) -> SkillRecord | None:
    """The first of ``records`` that lists the text of the skill in ``folder``, which makes it the kit's own, or None."""
    if not records:
        return None
    digests = _skill_digests(folder)
    return next((record for record in records if digests & record.skills), None)
