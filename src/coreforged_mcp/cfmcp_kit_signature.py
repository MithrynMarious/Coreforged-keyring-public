"""The signature on a CoreForged product kit: made when the kit is packaged, checked when it is installed, and checked
again each time the gateway docks the installed copy.

A kit is the zip of one of CoreForged's products: a plugin in cfmcp_product_install's table that doesn't come with the
gateway (is_kit). Every other plugin installs and docks as it always did. CoreForged's kit generator adds two
entries to each kit:

- signature/manifest.json: {"format": FORMAT, "plugin": <plugin.json's name>, "files": {<entry name>: <sha-256 hex>}},
  one line in "files" for every file entry in the zip but these two;
- signature/manifest.sig: the release key's ed25519 signature over manifest.json's exact bytes, in base64.

check_archive refuses a kit zip with no signature, one the pinned release key doesn't verify, a manifest for another
plugin, or a file the manifest doesn't list, lists with another hash, or lists but the zip lacks. It raises KitRefused,
whose code names what failed. keep_record keeps the signed manifest, its signature and the signed plugin.json in the
installed copy's RECORD_DIR, and check_installed holds the installed plugin's files to that record when the gateway docks
it: each signed plugin file there and unchanged, and no code file beside them that the release key didn't sign.

At load, the plugin's own files are held to their hashes. The guides are decrypted in place after install
(decode_guides), so their text changes by design and isn't held to its hash; but a code file in guide/ must be a signed
entry, unchanged, because guide/ can be imported from too. plugin.json is compared as JSON without its license_key, which
`install-plugin --key` writes into it. The record folder holds no code: a folder whose name starts with "_" still
imports as a namespace package, so any code file in it is refused. In __pycache__, a .pyc that Python would load
without checking it against its source (PEP 552's unchecked-hash mode) is refused. A timestamp .pyc is held only to
the source's mtime and size, which its own header states, so it proves nothing about the code in it. That is why a
kit's code never comes from a cache at all: the gateway and `setup --plugin` import it from its source alone
(load_from_source, SourceOnlyLoader), and the timestamp and checked-hash files in __pycache__ are left alone, because
nothing loads a kit from them.

The release key's public half is pinned here, in the wheel (RELEASE_PUBLIC_KEY), and nowhere else: no setting or
environment variable can replace it. The doors (install-plugin, the menu's download, `setup --plugin` and the gateway's
dock) check a kit once a key is pinned (enforcing, read at each call). While the pin is empty, as in development and
test builds, they check nothing: a kit installs and docks as before, and install-plugin and the gateway say it wasn't
checked (unchecked_note). The release check (release_key_problems, `python -m coreforged_mcp.cfmcp_kit_signature
--release-check`) refuses a wheel whose pin is empty, malformed or a known test key, so every shipped wheel enforces.

The menu's download seals each guide for its buyer after the kit was signed: the download service replaces the guide's
bytes with an envelope that only that buyer's shard opens (cfmcp_guidebook_decode). So check_archive lets an entry
differ from its signed bytes on four conditions, and on no others: the signed manifest lists it; its name is one the
download seals (sealable_guide: GUIDE.md or a stage name, GUIDE_STAGE_NAME, at the zip's root, or a .md file under
journey/; never a code file, and nothing under plugin/); it is an envelope that the gateway's own decoder opens in
memory, with the buyer's claimed record (shard and product slug); and what it opens to has the signed sha-256. Every
other entry is held byte for byte, a guide in the clear is held to its signed bytes as before, and nothing is written
while the check runs. Once the claim has opened the guides in place, check_guides holds each listed guide on disk to
the same rule, so whatever the decoder made of a file, no guide text the release key didn't sign is left as opened.
The claim passes the record it has just checked. install-plugin passes the records this computer
has claimed for the kit's product (claimed_records_for), read only once a guide is found sealed; with none, a sealed
guide is refused, and the refusal names the menu as the way in.

Every refusal names the kit and what failed, and gives GET_SIGNED, the one way to fetch the signed copy: the CoreForged
menu (`coreforged-mcp welcome`), whose claim downloads the package through cfmcp_product_download. Nothing here prints
or logs a key.
"""
import base64
import hashlib
import importlib.machinery
import json
import os
import re
import sys
import threading
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from coreforged_mcp import cfmcp_product_install as products
from coreforged_mcp.cfmcp_plugin_copy import dock_copy

# The release key's ed25519 public half, 64 hex characters, pinned at release prep from what the release key's minting
# script prints. Empty until then, and while it is empty no door checks a kit (enforcing).
RELEASE_PUBLIC_KEY = "901c428bba7e88cc04ab9d60d0ac7651f6e8520f2ccd1e7828ce439231348225"  # pragma: allowlist secret

# Keys that are published as examples, so whoever holds a copy of the example holds the private half: RFC 8032's
# ed25519 test vectors 1 to 3, and the all-zero key. A wheel pinning one of them fails the release check.
KNOWN_TEST_KEYS = frozenset({
    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
    "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
    "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
    "0" * 64,
})

FORMAT = "coreforged-kit-signature/1"
# The zip's two signature entries, and the record an installed kit keeps of them: one layout, the install module's.
MANIFEST_ENTRY, SIGNATURE_ENTRY = products.SIGNATURE_ENTRIES
SIGNATURE_ENTRIES = frozenset(products.SIGNATURE_ENTRIES)
PLUGIN_JSON_ENTRY = products.MANIFEST
RECORD_DIR = products.KIT_RECORD
RECORD_MANIFEST = products.KIT_RECORD_FILES[MANIFEST_ENTRY]
RECORD_SIGNATURE = products.KIT_RECORD_FILES[SIGNATURE_ENTRY]
RECORD_PLUGIN_JSON = products.KIT_RECORD_FILES[PLUGIN_JSON_ENTRY]

GET_SIGNED = ("Get the signed copy from your CoreForged menu: run coreforged-mcp welcome and add the product there "
              "with the Activation code from your purchase email.")

# What failed, by code, as the refusal says it after the kit's name.
REASONS = {
    "no_release_key": "this gateway has no CoreForged release key to check it with",
    "unreadable": "it can't be read as a zip",
    "unsigned": "it carries no CoreForged signature",
    "bad_signature": "its signature is not CoreForged's",
    "bad_record": "its signature can't be read",
    "wrong_product": "its signature is for another product",
    "altered": "its files are not the ones CoreForged signed",
}

# Files Python, or a native library loader, can run. One of these in an installed kit that the release key didn't sign
# is refused at load; any other file the plugin writes for itself is left alone, so a plugin's own data never locks it.
CODE_SUFFIXES = (".py", ".pyc", ".pyo", ".pyd", ".pyw", ".pth", ".so", ".dll", ".dylib")

MAX_RECORD_BYTES = 1024 * 1024
# The most bytes of a sealed guide the check reads to open it. A longer entry is refused (altered).
MAX_SEALED_GUIDE_BYTES = 16 * 1024 * 1024
_PLUGIN_PREFIX = PLUGIN_JSON_ENTRY.split("/")[0].casefold() + "/"
_MAX_SIGNATURE_BYTES = 1024
_CHUNK = 64 * 1024
_HEX64 = re.compile(r"[0-9a-f]{64}")


class KitRefused(Exception):
    """A kit that isn't signed by the release key as it stands. ``code`` is one of REASONS' keys, and the message is the
    code alone, so it never carries a path or a hash."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def kit_plugins() -> frozenset[str]:
    """The plugins that are CoreForged's kits: each product in cfmcp_product_install's table but the ones that come
    with the gateway."""
    return frozenset(product.plugin for product in products._PRODUCTS.values() if not product.bundled)


def is_kit(name) -> bool:
    """Is ``name`` the plugin of one of CoreForged's kits, in any case? Windows finds a folder in any case."""
    return isinstance(name, str) and name.casefold() in kit_plugins()


def shown(name: str) -> str:
    """The kit's name for the buyer: the product's, else the plugin's."""
    for product in products._PRODUCTS.values():
        if product.plugin == str(name).casefold():
            return product.name
    return str(name)


def enforcing() -> bool:
    """Do the doors check kits? Yes once a release key is pinned, read now, at each call. A pin that isn't a key still
    enforces, and the check then refuses every kit (no_release_key)."""
    return bool(RELEASE_PUBLIC_KEY)


def unchecked_note(name: str, where: str, done: str) -> str:
    """The warning a door gives when it ``done`` (installed, docked) the kit at ``where`` with no key pinned."""
    return (f"WARNING: {shown(name)} at {where} was {done} without a signature check: this gateway has no "
            "CoreForged release key pinned.")


def menu_refusal(name: str, code: str) -> str:
    """What the menu's download logs when it refuses the package it fetched for the kit ``name``."""
    return f"Refused the downloaded {shown(name)} package: {REASONS.get(code, code)}. Nothing was installed. {GET_SIGNED}"


def setup_refusal(name: str, plugin_dir: str, code: str) -> str:
    """What `setup --plugin` says when it refuses to run the setup of the kit installed at ``plugin_dir``."""
    return f"Setup for {shown(name)} at {plugin_dir} was refused: {REASONS.get(code, code)}. {GET_SIGNED}"


def install_refusal(zip_path: str, name: str, code: str) -> str:
    """What install-plugin says when it refuses the kit zip at ``zip_path``: "an" before a name that starts with a
    vowel, as Engine Optimization Manager does, else "a"."""
    product = shown(name)
    article = "an" if product[:1].casefold() in ("a", "e", "i", "o", "u") else "a"
    return (f"Refused {zip_path}, {article} {product} kit: {REASONS.get(code, code)}. Nothing was installed. "
            f"{GET_SIGNED}")


def load_refusal(name: str, plugin_dir: str, code: str) -> str:
    """What the gateway says when it refuses to dock the kit installed at ``plugin_dir``. It names the kit's folder
    by its own name, never by its path, which holds the account's name."""
    folder = re.split(r"[\\/]", plugin_dir.rstrip("\\/"))[-1]
    return f"{shown(name)}, in the {folder} folder, was not docked: {REASONS.get(code, code)}. {GET_SIGNED}"


def _no_claims() -> tuple:
    return ()


def check_zip(zip_path: str, name: str, public_key: str | None = None, *, claimed=_no_claims) -> dict:
    """check_archive on the zip at ``zip_path``."""
    try:
        archive = zipfile.ZipFile(zip_path)
    except Exception as e:  # zipfile raises several types for a file it can't read as a zip, and each means the same
        raise KitRefused("unreadable") from e
    with archive:
        return check_archive(archive, name, public_key, claimed=claimed)


def check_archive(archive: zipfile.ZipFile, name: str, public_key: str | None = None, *, claimed=_no_claims) -> dict:
    """Refuse the open kit zip ``archive`` unless the release key signed it as it stands, for plugin ``name``, but for
    guides the download sealed for the buyer (see the module's docstring): raise KitRefused, or return the signed
    manifest. ``claimed`` returns the buyer's claimed records, (shard, product slug), that may open a sealed guide; it
    is called once, and only when a listed entry's bytes differ from the signed ones. ``public_key`` is for tests; the
    pin is used when it is None."""
    entries = {info.orig_filename: info for info in archive.infolist()}
    if not SIGNATURE_ENTRIES <= entries.keys():
        raise KitRefused("unsigned")
    manifest = _verified(_read_entry(archive, entries[MANIFEST_ENTRY], MAX_RECORD_BYTES),
                         _read_entry(archive, entries[SIGNATURE_ENTRY], _MAX_SIGNATURE_BYTES), name, public_key)
    files = {entry: info for entry, info in entries.items() if not info.is_dir() and entry not in SIGNATURE_ENTRIES}
    if len(files) != len(manifest["files"]) or files.keys() != manifest["files"].keys():
        raise KitRefused("altered")
    records = None  # read once a guide is found sealed
    for entry, info in files.items():
        signed = manifest["files"][entry]
        if _entry_digest(archive, info) == signed:
            continue
        if not sealable_guide(entry):
            raise KitRefused("altered")
        if records is None:
            records = _records(claimed)
        if not records or _opened_digest(archive, info, records) != signed:
            raise KitRefused("altered")
    return manifest


def sealable_guide(entry: str) -> bool:
    """Is ``entry`` a name the download seals a guide under for its buyer: GUIDE.md or a stage name (the decoder's
    GUIDE_STAGE_NAME) at the zip's root, in any case, or a .md file under journey/? Never a code file, and never
    anything under plugin/, whose files install as the plugin itself."""
    from coreforged_mcp.cfmcp_guidebook_decode import GUIDE_STAGE_NAME

    if not isinstance(entry, str) or "\\" in entry:
        return False
    folded = entry.casefold()
    if folded.endswith(CODE_SUFFIXES) or folded.startswith(_PLUGIN_PREFIX):
        return False
    if "/" not in entry:
        return (entry.isascii() and entry.lower() == "guide.md") or GUIDE_STAGE_NAME.fullmatch(entry) is not None
    parts = entry.split("/")
    return parts[0] == "journey" and entry.endswith(".md") and all(part not in ("", ".", "..") for part in parts)


def claimed_records_for(name: str) -> list[tuple[str, str]]:
    """The records this computer has claimed for the product of the kit ``name``, as (shard, product slug), from where
    the claim keeps them: identity.json and the KeyRing's store, read as decode_guides reads them, and nothing is
    written. install-plugin opens a sealed guide with these. Empty when none is claimed or the claims can't be read."""
    from coreforged_mcp.cfmcp_guidebook_decode import claimed_records

    try:
        records, _ = claimed_records()
    except Exception:  # claims that can't be read open no guide, so a sealed one is refused
        return []
    plugin = str(name).casefold()
    return [(shard, slug) for shard, slug in records if getattr(products.product_for(slug), "plugin", None) == plugin]


def _records(claimed) -> list[tuple[str, str]]:
    """The (shard, product slug) pairs ``claimed`` returns, each two strings that aren't empty. Anything else, or a
    call that fails, opens no guide."""
    try:
        records = list(claimed())
    except Exception:  # what can't be read opens nothing, so the sealed guide is refused
        return []
    return [(record[0], record[1]) for record in records
            if isinstance(record, tuple) and len(record) == 2 and all(isinstance(part, str) and part for part in record)]


def _opened_digest(archive: zipfile.ZipFile, info: zipfile.ZipInfo, records: list[tuple[str, str]]) -> str | None:
    """The sha-256 of what the sealed guide ``info`` holds, opened in memory by the gateway's own decoder (the one
    decode_guides writes guides back with) with the record of ``records`` whose key opens it. None when it doesn't
    open whole: an entry over MAX_SEALED_GUIDE_BYTES or one that can't be read, text that isn't UTF-8 or holds no
    envelope, or a section that doesn't decrypt."""
    try:
        data = _read_entry(archive, info, MAX_SEALED_GUIDE_BYTES)
    except KitRefused:
        return None
    return _opened_digest_of(data, records)


def _opened_digest_of(data: bytes, records: list[tuple[str, str]]) -> str | None:
    """The sha-256 of what the sealed guide ``data`` holds, opened in memory as _opened_digest says, or None."""
    from coreforged_mcp.cfmcp_guidebook_decode import _decode_whole

    try:
        source = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    try:
        cleartext, status = _decode_whole(source, "", "", choices=records)
    except Exception:  # whatever the decoder raises, a guide that doesn't open is refused
        return None
    if status != "decoded" or not isinstance(cleartext, str):
        return None
    return hashlib.sha256(cleartext.encode("utf-8")).hexdigest()


def keep_record(archive: zipfile.ZipFile, plugin_dir: str) -> None:
    """Keep the signed manifest, its signature and the signed plugin.json from ``archive`` (a kit check_archive passed)
    in ``plugin_dir``/RECORD_DIR, where check_installed reads them: install_package's own step, for install-plugin."""
    try:
        products.keep_signature(archive, plugin_dir)
    except products.PackageRefused:
        raise KitRefused("bad_record") from None


def installed_fingerprint(plugin_dir: str) -> str | None:
    """The sha-256 of the signed manifest install-plugin kept in ``plugin_dir`` (RECORD_DIR), which names every file the kit signed: the
    same kit put there again gives the same fingerprint, and another release or build gives another. None for a folder with no record,
    such as a copy the gateway ships or one nothing signed, and for a record that can't be read."""
    return record_reading(plugin_dir)[1]


def record_reading(plugin_dir: str) -> tuple[str, str | None]:
    """What the record install-plugin kept in ``plugin_dir`` (RECORD_DIR) says now, as (state, fingerprint). ``read``: the fingerprint is the
    sha-256 of the signed manifest, as installed_fingerprint gives it. ``gone``: the folder or the record isn't there, as for a kit that was
    removed, a copy the gateway ships, one nothing signed or an install that is part-way through. ``unreadable``: it is there and won't open
    now, as when an antivirus scan or a file sync holds it. Only the last is a moment's trouble; the other two say what is on the disk."""
    try:
        with open(os.path.join(plugin_dir, RECORD_DIR, RECORD_MANIFEST), "rb") as handle:
            return "read", hashlib.sha256(handle.read(1024 * 1024)).hexdigest()
    except (FileNotFoundError, NotADirectoryError):
        return "gone", None
    except OSError:
        return "unreadable", None


def record_identity(plugin_dir: str) -> tuple[int, int, tuple[int, int] | None] | None:
    """What one os.stat says of the record's manifest: its size, its modified time in nanoseconds and its file ID, or None when the disk can't
    say. The file ID is (st_dev, st_ino), the volume and the file index on NTFS. A held file still answers it, as it answers the rest, so a
    record that can't be read can still be told to be the file it was; and a file written in staging and renamed over the record, as
    install-plugin replaces one, has another, whatever its modified time is set to. Where the volume gives no file ID (st_ino 0) the ID is
    None, and the identity is the size and the modified time alone: a held record then passes as unchanged when those two are what they were."""
    try:
        seen = os.stat(os.path.join(plugin_dir, RECORD_DIR, RECORD_MANIFEST))
    except OSError:
        return None
    return seen.st_size, seen.st_mtime_ns, ((seen.st_dev, seen.st_ino) if seen.st_ino else None)


def record_stamp(plugin_dir: str) -> tuple[int, int] | None:
    """The size and the modified time, in nanoseconds, of the record's manifest, or None when the disk can't say (record_identity, less its file ID)."""
    identity = record_identity(plugin_dir)
    return None if identity is None else identity[:2]


# The warning the gateway logs at docking and install-plugin prints at install when the buyer's copy of a plugin
# docks in place of the one the gateway ships. Its wording is fixed buyer text; it is said here, not in
# cfmcp_plugin_copy.
def shadow_note(name: str, bundled: dict | None, installed: dict | None) -> str | None:
    """The warning that the installed copy of ``name`` replaces the one the gateway ships, or None when it doesn't
    (there is no pair of copies, or the bundled one docks, as the KeyRing's always does). Both doors that let an
    installed copy stand in for a bundled one say it, so the swap is never silent."""
    if bundled is None or installed is None or dock_copy(name, bundled, installed) is not installed:
        return None
    where = installed.get("_plugin_dir", "the buyer's plugins folder")
    return (f"WARNING: the copy of {name} installed at {where} replaces the one that ships with the gateway, and is "
            "the one that docks. Remove that folder to use the gateway's own copy.")


def check_installed(plugin_dir: str, name: str, public_key: str | None = None) -> None:
    """Refuse the kit installed at ``plugin_dir`` unless its record verifies with the release key and the plugin's
    files are the ones it signed: raise KitRefused. See the module's docstring for what is and isn't checked."""
    record = os.path.join(plugin_dir, RECORD_DIR)
    manifest = _installed_manifest(plugin_dir, name, public_key)
    prefix = PLUGIN_JSON_ENTRY.split("/")[0] + "/"
    expected ={entry[len(prefix):]: digest for entry, digest in manifest["files"].items()
                if entry.startswith(prefix) and len(entry) > len(prefix)}
    for relative, digest in expected.items():
        path = os.path.join(plugin_dir, *relative.split("/"))
        if relative == RECORD_PLUGIN_JSON:
            if not _same_plugin_json(path, os.path.join(record, RECORD_PLUGIN_JSON), digest):
                raise KitRefused("altered")
        elif _file_digest(path) != digest:
            raise KitRefused("altered")
    known = {relative.casefold() for relative in expected}
    # Where install_package puts every other signed entry: guide/<entry>. The claim then rewrites the guides there in
    # place as it decrypts them, and writes a decrypted .md beside a .gbk and an .md.bak, none of them code. So a code
    # file in guide/ must be a signed entry, unchanged; anything else there is the guides' own business.
    signed_guide = {entry.casefold(): digest for entry, digest in manifest["files"].items()
                    if not entry.startswith(prefix) and entry not in SIGNATURE_ENTRIES}
    for root, folders, files in os.walk(plugin_dir):
        here = os.path.relpath(root, plugin_dir)
        parts = [] if here == "." else here.split(os.sep)
        folded = [part.casefold() for part in parts]
        in_record = bool(folded) and folded[0] == RECORD_DIR.casefold()
        in_guide = bool(folded) and folded[0] == products.GUIDE_FOLDER
        in_cache = "__pycache__" in folded
        for file in files:
            if not file.casefold().endswith(CODE_SUFFIXES):
                continue
            if in_record:  # the record holds no code, and its folder can still be imported from
                raise KitRefused("altered")
            if in_cache:  # Python's cache, which no kit is loaded from (SourceOnlyLoader); Python writes only .pyc there
                if not file.casefold().endswith(".pyc") or _unchecked_hash_pyc(os.path.join(root, file)):
                    raise KitRefused("altered")
                continue
            if in_guide:
                digest = signed_guide.get("/".join(parts[1:] + [file]).casefold())
                if digest is None or _file_digest(os.path.join(root, file)) != digest:
                    raise KitRefused("altered")
            elif "/".join(parts + [file]).casefold() not in known:
                raise KitRefused("altered")


def check_guides(plugin_dir: str, name: str, public_key: str | None = None, *, claimed=_no_claims) -> None:
    """Refuse the kit installed at ``plugin_dir`` unless every entry its record lists outside plugin/ is, as it now
    sits in guide/, its signed bytes, or a guide still sealed that one of ``claimed()``'s records opens to its signed
    sha-256, as check_archive holds it: raise KitRefused. The claim runs it once the guides are opened in place, so no
    guide text the release key didn't sign is left as opened, whatever the decoder made of a file. Nothing is
    written."""
    manifest = _installed_manifest(plugin_dir, name, public_key)
    prefix = PLUGIN_JSON_ENTRY.split("/")[0] + "/"
    records = None  # read once a guide is found still sealed
    for entry, digest in manifest["files"].items():
        if entry.startswith(prefix) or entry in SIGNATURE_ENTRIES:
            continue
        try:
            data = _read_file(os.path.join(plugin_dir, products.GUIDE_FOLDER, *entry.split("/")),
                              MAX_SEALED_GUIDE_BYTES)
        except (OSError, KitRefused):  # missing, unreadable or over the cap
            raise KitRefused("altered") from None
        if hashlib.sha256(data).hexdigest() == digest:
            continue
        if not sealable_guide(entry):
            raise KitRefused("altered")
        if records is None:
            records = _records(claimed)
        if not records or _opened_digest_of(data, records) != digest:
            raise KitRefused("altered")


def _installed_manifest(plugin_dir: str, name: str, public_key: str | None) -> dict:
    """The signed manifest the kit installed at ``plugin_dir`` keeps in its record, once the release key verifies it."""
    record = os.path.join(plugin_dir, RECORD_DIR)
    try:
        signed = _read_file(os.path.join(record, RECORD_MANIFEST))
        signature = _read_file(os.path.join(record, RECORD_SIGNATURE), _MAX_SIGNATURE_BYTES)
    except FileNotFoundError:
        raise KitRefused("unsigned") from None
    except OSError:
        raise KitRefused("bad_record") from None
    return _verified(signed, signature, name, public_key)


class SourceOnlyLoader(importlib.machinery.SourceFileLoader):
    """The loader for a kit's modules. Each module's code is compiled from the source it reads, so no bytecode cache
    is read for it, or written. Python trusts a timestamp .pyc by the source's mtime and size alone, which the .pyc's
    own header states, so a cache beside a kit's checked source could hold any code at all."""

    def get_code(self, fullname):
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)

    def set_data(self, path, data, *, _mode=0o666):
        """Writes nothing: the bytecode cache is the only thing a source loader writes."""


_SOURCE_ONLY_FINDER = importlib.machinery.FileFinder.path_hook((SourceOnlyLoader, importlib.machinery.SOURCE_SUFFIXES))
_kit_folders: set[str] = set()
_kit_folders_lock = threading.Lock()


def _folder_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _under_a_kit(path) -> bool:
    """Is ``path`` a kit's folder that load_from_source named, or inside one?"""
    if not isinstance(path, str) or not path:
        return False
    key = _folder_key(path)
    with _kit_folders_lock:
        return any(key == folder or key.startswith(folder + os.sep) for folder in _kit_folders)


def _kit_path_hook(path):
    """The sys.path_hooks entry: for a folder inside a kit, a finder whose only loader is SourceOnlyLoader, so a
    kit's package, its subpackages and a sys.path entry inside it all load from source; ImportError for any other
    folder, which the next hook then takes as before."""
    if not _under_a_kit(path):
        raise ImportError("not a kit's folder")
    return _SOURCE_ONLY_FINDER(path)


def load_from_source(folder: str) -> None:
    """From now on, import every module of the kit at ``folder``, and of any folder below it, from its source alone
    (SourceOnlyLoader): its package's submodules, lazy imports included, and anything found through a sys.path entry
    there. Finders made for those folders before this call are dropped, so none of them is used again."""
    key = _folder_key(folder)
    with _kit_folders_lock:
        _kit_folders.add(key)
        if _kit_path_hook not in sys.path_hooks:
            sys.path_hooks.insert(0, _kit_path_hook)
    for entry in list(sys.path_importer_cache):
        if isinstance(entry, str) and entry and (_folder_key(entry) == key or _folder_key(entry).startswith(key + os.sep)):
            sys.path_importer_cache.pop(entry, None)


def loader_for(name: str, path: str):
    """The loader for module ``name`` at ``path``: a SourceOnlyLoader inside a kit load_from_source named, else None,
    which leaves the choice to Python as before."""
    return SourceOnlyLoader(name, path) if _under_a_kit(path) else None


def release_key_problems(pinned: str | None = None) -> list[str]:
    """Why a wheel pinning ``pinned`` (RELEASE_PUBLIC_KEY when None) must not be built: an empty list when it may."""
    pinned = RELEASE_PUBLIC_KEY if pinned is None else pinned
    if not pinned:
        return ["the pinned release key is empty: mint it at release prep and pin the public half it prints"]
    if not isinstance(pinned, str) or not _HEX64.fullmatch(pinned):
        return ["the pinned release key isn't 64 lowercase hex characters"]
    if pinned in KNOWN_TEST_KEYS:
        return ["the pinned release key is a published test key"]
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pinned))
    except ValueError:
        return ["the pinned release key isn't an ed25519 public key"]
    return []


def _public_key(public_key: str | None) -> Ed25519PublicKey:
    pinned = RELEASE_PUBLIC_KEY if public_key is None else public_key
    if not isinstance(pinned, str) or not _HEX64.fullmatch(pinned):
        raise KitRefused("no_release_key")
    try:
        return Ed25519PublicKey.from_public_bytes(bytes.fromhex(pinned))
    except ValueError:
        raise KitRefused("no_release_key") from None


def _verified(signed: bytes, signature: bytes, name: str, public_key: str | None) -> dict:
    """The manifest in ``signed`` once ``signature`` verifies it with the release key and it is plugin ``name``'s."""
    key = _public_key(public_key)
    try:
        key.verify(base64.b64decode(signature.strip(), validate=True), signed)
    except (InvalidSignature, ValueError):
        raise KitRefused("bad_signature") from None
    try:
        manifest = json.loads(signed.decode("utf-8"))
    except (ValueError, RecursionError):
        raise KitRefused("bad_record") from None
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if (manifest.get("format") if isinstance(manifest, dict) else None) != FORMAT or not isinstance(files, dict) \
            or not all(isinstance(entry, str) and isinstance(digest, str) and _HEX64.fullmatch(digest)
                       for entry, digest in files.items()):
        raise KitRefused("bad_record")
    plugin = manifest.get("plugin")
    if not isinstance(plugin, str) or not isinstance(name, str) or plugin.casefold() != name.casefold():
        raise KitRefused("wrong_product")
    return manifest


def _read_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo, cap: int) -> bytes:
    try:
        with archive.open(info) as source:
            data = source.read(cap + 1)
    except Exception as e:  # damaged data: zipfile and each compression method raise their own types for it
        raise KitRefused("bad_record") from e
    if len(data) > cap:
        raise KitRefused("bad_record")
    return data


def _entry_digest(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
    digest = hashlib.sha256()
    try:
        with archive.open(info) as source:
            while chunk := source.read(_CHUNK):
                digest.update(chunk)
    except Exception as e:  # as in _read_entry
        raise KitRefused("altered") from e
    return digest.hexdigest()


def _read_file(path: str, cap: int = MAX_RECORD_BYTES) -> bytes:
    with open(path, "rb") as source:
        data = source.read(cap + 1)
    if len(data) > cap:
        raise KitRefused("bad_record")
    return data


def _file_digest(path: str) -> str | None:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as source:
            while chunk := source.read(_CHUNK):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _unchecked_hash_pyc(path: str) -> bool:
    """Is the .pyc at ``path`` one Python loads without checking it against its source? Under PEP 552 its header's
    flags word (bytes 4 to 8, little-endian) marks it hash-based (bit 0) and says whether the hash is checked (bit 1):
    bit 0 set with bit 1 clear is unchecked-hash. A file too short to have the word is one Python can't load either. A
    file that can't be read counts as unchecked: what can't be checked is refused."""
    try:
        with open(path, "rb") as source:
            header = source.read(8)
    except OSError:
        return True
    if len(header) < 8:
        return False
    flags = int.from_bytes(header[4:8], "little")
    return bool(flags & 0b01) and not flags & 0b10


def _same_plugin_json(installed: str, signed_copy: str, digest: str) -> bool:
    """Is the installed plugin.json the signed one, but for a license_key install-plugin --key wrote into it?"""
    try:
        signed = _read_file(signed_copy)
    except OSError:
        raise KitRefused("bad_record") from None
    if hashlib.sha256(signed).hexdigest() != digest:
        raise KitRefused("bad_record")
    try:
        mine = _read_file(installed)
    except OSError:
        return False
    if mine == signed:
        return True
    try:
        ours, theirs = json.loads(mine.decode("utf-8")), json.loads(signed.decode("utf-8"))
    except (ValueError, RecursionError):
        return False
    if not isinstance(ours, dict) or not isinstance(theirs, dict):
        return False
    ours.pop("license_key", None)
    theirs.pop("license_key", None)
    return ours == theirs


def main(argv: list[str] | None = None) -> int:
    """`python -m coreforged_mcp.cfmcp_kit_signature --release-check`: exit 1, naming why, when this wheel's pinned
    release key must not ship, else print the pinned public key and exit 0."""
    argv = sys.argv[1:] if argv is None else argv
    if argv != ["--release-check"]:
        print("Usage: python -m coreforged_mcp.cfmcp_kit_signature --release-check", file=sys.stderr)
        return 2
    problems = release_key_problems()
    for problem in problems:
        print(f"RELEASE CHECK FAILED: {problem}. Don't build this wheel.", file=sys.stderr)
    if not problems:
        print(f"Release key pinned: {RELEASE_PUBLIC_KEY}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
