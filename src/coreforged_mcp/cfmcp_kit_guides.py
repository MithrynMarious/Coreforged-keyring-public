"""A kit's guide, opened by the claim in the folder the buyer unzipped, with no `decode` step (UNBOXING-228 S-35).

A kit's zip holds its guide beside plugin/: a root guide such as BPB_RefinedWisdom1.md and journey/*.md, sealed for the
buyer. install-plugin installs plugin/ and nothing beside it, so the guide the buyer's agent reads sits in the folder the
buyer unzipped, and it stayed sealed until the buyer ran `coreforged-mcp decode` there.

install-plugin now looks for that folder beside the zip it was given, and remembers it (kit_folders.json, by plugin):
the folder counts only if its signature/manifest.json is, byte for byte, the signed manifest the installed copy keeps, so
it is this release of this kit and nothing else. A claim, in the menu or at the command line, then opens the guides in
each remembered folder with the claim it has just saved, and so does an install-plugin that comes after the claim.

A guide is opened only when what the decoder makes of it has the sha-256 the signed manifest lists for it, and the new
text is written beside it and swapped in whole, so a guide is never left as text the release key didn't sign. Nothing
here is given, reads or logs an Activation code or a key: the saved claim's records go to the decoder and no further, and
every line it logs is a count or a code. The decoder stays the terminal's fallback.

The saved code is read in one place, saved_claim. S-40 moves the codes into the KeyRing and changes that function alone;
a test holds this module to it.
"""
import hashlib
import json
import logging
import os
import tempfile

from coreforged_mcp import cfmcp_kit_signature as kit_signature
from coreforged_mcp import cfmcp_product_install as products

log = logging.getLogger("coreforged.products")

STORE = "kit_folders.json"
MANIFEST_ENTRY = "signature/manifest.json"
MAX_FOLDERS = 8  # remembered for each plugin, newest first
MAX_LOOKED_AT = 200  # entries beside the zip that are looked at for the kit folder
MAX_STORE_BYTES = 64 * 1024


def _store_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".coreforged", STORE)


def _read_store() -> dict[str, list[str]]:
    """What is remembered, by plugin: an object of lists of absolute paths. Anything else is nothing."""
    try:
        with open(_store_path(), "rb") as f:
            data = json.loads(f.read(MAX_STORE_BYTES + 1)[:MAX_STORE_BYTES])
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {plugin: [path for path in paths if isinstance(path, str) and os.path.isabs(path)]
            for plugin, paths in data.items() if isinstance(plugin, str) and isinstance(paths, list)}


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
    """Remember ``folders`` for ``plugin``, ahead of those already kept, at most MAX_FOLDERS. Raises OSError."""
    store = _read_store()
    store[str(plugin)] = list(dict.fromkeys([*folders, *store.get(str(plugin), [])]))[:MAX_FOLDERS]
    _write_store(store)


def _forget(plugin: str, folders: list[str]) -> None:
    store = _read_store()
    kept = [path for path in store.get(str(plugin), []) if path not in folders]
    if kept:
        store[str(plugin)] = kept
    else:
        store.pop(str(plugin), None)
    _write_store(store)


def _manifest_of(folder: str) -> bytes | None:
    try:
        return kit_signature._read_file(os.path.join(folder, *MANIFEST_ENTRY.split("/")))
    except (OSError, kit_signature.KitRefused):
        return None


def find_kit_folders(zip_path: str, manifest: bytes) -> list[str]:
    """The folders beside the zip ``zip_path``, its own and those one and two levels under it, whose signature/manifest.json
    is ``manifest`` byte for byte: the folder the buyer unzipped it into. At most MAX_LOOKED_AT entries are looked at, and
    a link is never followed."""
    parent = os.path.dirname(os.path.abspath(zip_path))
    candidates, looked = [parent], 0
    try:
        for name in sorted(os.listdir(parent)):
            first = os.path.join(parent, name)
            if looked >= MAX_LOOKED_AT:
                break
            looked += 1
            if os.path.isdir(first) and not os.path.islink(first):
                candidates.append(first)
                try:
                    for inner in sorted(os.listdir(first)):
                        second = os.path.join(first, inner)
                        looked += 1
                        if looked >= MAX_LOOKED_AT:
                            break
                        if os.path.isdir(second) and not os.path.islink(second):
                            candidates.append(second)
                except OSError:
                    continue
    except OSError:
        return []
    return [folder for folder in candidates if _manifest_of(folder) == manifest]


def _installed_record(plugin_dir: str) -> bytes | None:
    try:
        return kit_signature._read_file(os.path.join(plugin_dir, kit_signature.RECORD_DIR, "manifest.json"))
    except (OSError, kit_signature.KitRefused):
        return None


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
    """``data`` in place of the file at ``path``, written beside it and swapped in whole."""
    fd, temporary = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=os.path.dirname(path))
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


def open_in(folder: str, plugin_dir: str, plugin: str, records: list[tuple[str, str]]) -> dict:
    """Open the sealed guides in ``folder``, the kit's unzipped folder, with ``records``, the claim this computer has saved
    for the product: each guide the installed copy's signed manifest lists (sealable_guide), once it is the signed
    text. Returns {"opened": guides now open there, "sealed": guides left as they were, "problem": a code or None}.
    "not_this_kit" is a folder whose manifest isn't the installed copy's. A guide that doesn't open to the signed
    sha-256, can't be read or can't be written is left as it was and counted sealed. Never raises."""
    from coreforged_mcp.cfmcp_guidebook_decode import _decode_whole

    result = {"opened": 0, "sealed": 0, "problem": None}
    try:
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
    for entry, digest in files.items():
        if not kit_signature.sealable_guide(entry):
            continue
        path = os.path.join(folder, *entry.split("/"))
        if not _inside(folder, path):
            continue  # a link that leaves the folder is never followed
        try:
            data = kit_signature._read_file(path, kit_signature.MAX_SEALED_GUIDE_BYTES)
        except (OSError, kit_signature.KitRefused):
            continue  # not in this folder: nothing to open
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
    """Open the guides in each folder remembered for ``plugin`` with the claim this computer has saved for it (open_in),
    and forget a folder that has gone or isn't this kit any more. Returns open_in's counts added up, and the first
    problem, "not_claimed" when no claim is saved for the product. Never raises."""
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
            if not os.path.isdir(folder):
                gone.append(folder)
                continue
            got = open_in(folder, plugin_dir, plugin, records)
            if got["problem"] == "not_this_kit":
                gone.append(folder)
            total["opened"] += got["opened"]
            total["sealed"] += got["sealed"]
            total["problem"] = total["problem"] or got["problem"]
        if gone:
            _forget(plugin, gone)
    except Exception as error:  # the log names the kind of fault and nothing it held
        log.warning("The kit folder's guides weren't opened for %s (%s)", plugin, type(error).__name__)
        total["problem"] = "error"
    log.info("Kit folder guides for %s: %d open, %d sealed", plugin, total["opened"], total["sealed"])
    return total


def after_install(zip_path: str, plugin: str, plugin_dir: str) -> dict:
    """install-plugin's step once a kit is installed at ``plugin_dir``: remember the folder the buyer unzipped ``zip_path``
    into, if it sits beside it, and open its guides when the claim is already saved. Never raises."""
    try:
        raw = _installed_record(plugin_dir)
        folders = find_kit_folders(zip_path, raw) if raw is not None else []
        if folders:
            remember(plugin, folders)
    except Exception as error:
        log.warning("The kit's folder wasn't remembered for %s (%s)", plugin, type(error).__name__)
    return open_for(plugin, plugin_dir)
