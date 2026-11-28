"""A product the buyer downloaded, installed: the package's checks, a staged install and swap, and its guides opened.

A licence names its product by a slug, the one `claim` stores. product_for maps the slug to the product's plugin, the
loadout that docks it, its name, and the KeyRing principal its tools run as. The KeyRing comes with the gateway and is
free, so it has nothing to download or install, and it has no principal of its own. catalog lists each product once,
the KeyRing first: they are the products the menu shows, whether or not a copy is installed.

Each product's principal is set in this table. It is a lowercase name, never one of the KeyRing's own (admin, _admin,
default, _default), and no two products share one. _check_principals holds the table to that when this module is
imported, so the module doesn't import with a table that breaks it.

A product's package is a zip holding its plugin's files under plugin/ and its guides, docs and skills beside them.
check_package reads the zip's directory and its plugin.json, and refuses a package that isn't safe to unpack, or isn't
the product the licence is for, by raising PackageRefused with a code naming the rule it broke. It extracts nothing.

install_package checks the package, then unpacks it into ~/.coreforged/plugins/<plugin>/, where install-plugin puts a
plugin: the plugin's files at the top, everything else under guide/. Skills stay in guide/skills/, so nothing is written
outside the plugins folder. The new copy is unpacked in a staging folder beside the target and swapped in only once it
is whole. The staging folder's name starts with "_", which the gateway's plugin scan skips, so a half-unpacked copy is
never docked, and a failure leaves any earlier copy as it was. install-plugin isn't used: it deletes the old copy before
it checks anything, takes the folder's name from plugin.json unchecked, and has no size limit.

decode_guides then decrypts the installed guides in place with the gateway's own decoder, each file with the claimed
record whose key opens it, so the licence must be claimed first. It reports counts and nothing of a guide, shard or key.

A package that carries a kit signature keeps it: its two signature entries (SIGNATURE_ENTRIES), and the signed
plugin.json, go in the installed copy's KIT_RECORD folder instead of guide/. The gateway checks the plugin's files
against that record each time it docks the copy (cfmcp_kit_signature). This module checks no signature itself.

Nothing here reaches the network: fetching the package is the caller's job.
"""
import json
import logging
import os
import re
import secrets
import shutil
import stat
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass, field

log = logging.getLogger("coreforged.products")

MAX_PACKAGE_BYTES = 50 * 1024 * 1024
MAX_UNPACKED_BYTES = 200 * 1024 * 1024
MAX_ENTRY_BYTES = 50 * 1024 * 1024
MAX_ENTRIES = 2000
# A plugin.json is a few hundred bytes. One past this is refused rather than read into memory and parsed.
MAX_MANIFEST_BYTES = 64 * 1024

PLUGIN_FOLDER = "plugin/"
MANIFEST = "plugin/plugin.json"
GUIDE_FOLDER = "guide"
# A kit's signature (cfmcp_kit_signature): the two entries that carry it, and where the installed copy keeps them with
# the signed plugin.json, by the name each is kept under. The folder holds no code. A folder whose name starts with
# "_" can still be imported from, as a namespace package, so the gateway's check refuses any code file in it.
SIGNATURE_ENTRIES = ("signature/manifest.json", "signature/manifest.sig")
KIT_RECORD = "_kit_signature"
KIT_RECORD_FILES = {"signature/manifest.json": "manifest.json", "signature/manifest.sig": "manifest.sig",
                    MANIFEST: "plugin.json"}

_CHUNK = 64 * 1024
_PLUGIN_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_PRINCIPAL = re.compile(r"[a-z][a-z0-9-]*")
# The KeyRing's own names: its admins (admin, _admin), the caller when none is named (default), and the grants of a
# caller with none of its own (_default).
_NOT_A_PRINCIPAL = frozenset({"admin", "_admin", "default", "_default"})
# Names Windows opens as a device instead of a file, with or without an extension.
_DEVICES = frozenset({"con", "prn", "aux", "nul", "conin$", "conout$",
                      *(f"{port}{n}" for port in ("com", "lpt") for n in "123456789¹²³")})
# Characters a Windows file name can't hold, besides ":" and "\", which are refused on their own.
_NOT_IN_A_WINDOWS_NAME = frozenset('<>"|?*')


@dataclass(frozen=True)
class Product:
    """A product a licence can be for: its plugin's name, the loadout that docks it, its name for the buyer, whether
    it comes with the gateway (then there is nothing to download or install), and the KeyRing principal its tools run
    as, None for the KeyRing.

    The principal has a default and takes no part in comparing two products, so Product(plugin, loadout, name, bundled)
    still makes and matches a product as it did before principals. The table's check keeps each principal to one
    product."""
    plugin: str
    loadout: str
    name: str
    bundled: bool
    principal: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Plan:
    """A package that passed check_package: its plugin.json's name and version, and every entry's name in the zip's
    order. The version is "" when plugin.json gives none as a short line of printable text."""
    plugin: str
    version: str
    entries: tuple[str, ...]


@dataclass(frozen=True)
class Installed:
    """An installed product: its plugin and version, the folder it is in, and its guides' folder inside that one."""
    plugin: str
    version: str
    path: str
    guide_path: str


class PackageRefused(Exception):
    """A package that isn't safe to unpack, or isn't the product the licence is for. ``code`` names the rule it broke
    (see check_package), and the message is the code alone, so it never carries an entry's name or a path."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


_DIGITAL_ANALYTICS = Product("digital-analytics", "analytics", "Digital Analytics Manager", False, "dam")
_PAID_MEDIA = Product("paid-media", "paid-media", "Paid Media Manager", False, "pmm")
_EOM = Product("eom", "eom", "Engine Optimization Manager", False, "eom")
_BUSINESS_PLAN = Product("business-plan", "business-plan", "Business Plan Builder", False, "bpb")
_FINANCIAL_FOUNDATION = Product("financial-foundation", "financial-foundation", "Financial Foundation", False, "ff")
_KEYRING = Product("keyring", "default", "CoreforgedMCP KeyRing", True)

# A product sells under its own slug and under the gateway's, and the KeyRing under three.
_PRODUCTS = {
    "digital-analytics-manager": _DIGITAL_ANALYTICS,
    "coreforgedmcp-digital-analytics": _DIGITAL_ANALYTICS,
    "paid-media-manager": _PAID_MEDIA,
    "coreforgedmcp-paid-media": _PAID_MEDIA,
    "engine-optimization-manager": _EOM,  # the licence slug, from the Polar product's name
    "coreforgedmcp-eom": _EOM,
    "business-plan-builder": _BUSINESS_PLAN,  # the store's slug: the kit's name, hyphenated
    "coreforgedmcp-business-plan": _BUSINESS_PLAN,
    "financial-foundation": _FINANCIAL_FOUNDATION,  # the store's slug: the kit's name, hyphenated
    "coreforgedmcp-financial-foundation": _FINANCIAL_FOUNDATION,
    "coreforgedmcp-keyring": _KEYRING,
    "keyring": _KEYRING,
    "coreforgedmcp": _KEYRING,
}


def _check_principals(table: dict) -> None:
    """Raise ValueError unless every principal in ``table`` (a product table by slug, as _PRODUCTS is) is None or a
    lowercase name ([a-z][a-z0-9-]*) that isn't admin, _admin, default or _default, and no two products (two plugins)
    share one. A product sold under several slugs is one product."""
    owners: dict[str, str] = {}
    for product in table.values():
        principal = product.principal
        if principal is None:
            continue
        if not isinstance(principal, str) or not _PRINCIPAL.fullmatch(principal) or principal in _NOT_A_PRINCIPAL:
            raise ValueError(f"{product.plugin} has {principal!r} as its principal, which isn't one a product can have")
        owner = owners.setdefault(principal, product.plugin)
        if owner != product.plugin:
            raise ValueError(f"{owner} and {product.plugin} both have {principal!r} as their principal")


_check_principals(_PRODUCTS)


def product_for(slug: str) -> Product | None:
    """The product a licence's slug names, in any case, or None for a slug this gateway doesn't know."""
    return _PRODUCTS.get(slug.lower()) if isinstance(slug, str) else None


def slugs_for(plugin: str) -> tuple[str, ...]:
    """The slugs ``plugin``'s product sells under, in the table's order, and none for a plugin that isn't a product."""
    return tuple(slug for slug, product in _PRODUCTS.items() if product.plugin == plugin)


def catalog() -> list[Product]:
    """The products the menu lists, whether or not a copy is installed: one for each plugin in the table, however many
    slugs it sells under, the KeyRing first and the others in the table's order. Nothing else is a product."""
    one_each = {product.plugin: product for product in _PRODUCTS.values()}  # a plugin keeps its first place
    return sorted(one_each.values(), key=lambda product: not product.bundled)


def check_package(zip_path: str, product: Product) -> Plan:
    """Refuse the package at ``zip_path`` unless it is safe to unpack and is ``product``'s, reading the zip's directory
    and its plugin.json and extracting nothing. Raises PackageRefused with one of these codes:

    - too_big: the file is over MAX_PACKAGE_BYTES, an entry declares more than MAX_ENTRY_BYTES, or the entries declare
      more than MAX_UNPACKED_BYTES between them.
    - too_many_entries: more than MAX_ENTRIES entries.
    - unsafe_path: an entry's name is empty, starts with "/" or "\\", holds a ":" (a drive or a Windows stream), a
      backslash, a control character or a character Windows refuses in a name, or has a part that is empty, "." or
      "..", ends in "." or " ", or is a Windows device name (CON, PRN, AUX, NUL, COM1-9, LPT1-9, with or without an
      extension, in any case). One trailing "/" marks a folder. Also a plugin/ entry under plugin/guide, where the
      install keeps the guides.
    - duplicate_entry: two entries' names are the same compared without regard to case, as Windows compares them, two
      entries land on one file or folder, or one lands as a file where another needs a folder.
    - symlink: an entry whose Unix mode is a symbolic link.
    - encrypted_entry: an entry the zip marks as encrypted.
    - no_manifest: no plugin/plugin.json.
    - bad_manifest: more than one plugin.json anywhere in the zip, or a plugin/plugin.json that isn't a JSON object in
      UTF-8 of at most MAX_MANIFEST_BYTES with a "name" of 1 to 64 lowercase letters, digits and hyphens that starts
      with a letter or digit.
    - wrong_product: plugin.json's name isn't ``product``'s plugin.
    - bad_zip: the file isn't a zip, or its data can't be read.

    ``product`` must be one to download: the KeyRing comes with the gateway, and passing it raises ValueError.
    """
    _not_bundled(product)
    with open(zip_path, "rb") as package, _open_package(package) as archive:
        return _check(archive, product)


def default_plugins_dir() -> str:
    """~/.coreforged/plugins, worked out when called: where install_package puts a product, and where a claim looks for the copy
    it would replace."""
    return os.path.abspath(os.path.join(os.path.expanduser("~"), ".coreforged", "plugins"))


def install_package(zip_path: str, product: Product, plugins_dir: str | None = None) -> Installed:
    """Check the package at ``zip_path`` (check_package), then install it as ``product`` in ``plugins_dir``.

    ``plugins_dir`` is ~/.coreforged/plugins unless given, worked out when this is called. Each plugin/<path> entry
    goes to <plugins_dir>/<plugin>/<path> and every other entry to <plugins_dir>/<plugin>/guide/<path>. The copy is
    unpacked in a folder named _staging-<plugin>-<8 hex> beside the target, counting the bytes written rather than
    trusting the zip's sizes, and every file written must resolve inside that folder. Then an earlier copy, if there is
    one, is moved aside to _previous-<plugin>-<8 hex>, the new copy takes its place, and the earlier copy is removed.
    A refusal or a failure at any step leaves any earlier copy as it was and removes the staging folder.
    """
    _not_bundled(product)
    if plugins_dir is None:
        plugins_dir = default_plugins_dir()
    plugins_dir = os.path.abspath(plugins_dir)
    try:
        with open(zip_path, "rb") as package, _open_package(package) as archive:
            plan = _check(archive, product)
            os.makedirs(plugins_dir, exist_ok=True)
            dest = os.path.join(plugins_dir, plan.plugin)
            staging = os.path.join(plugins_dir, f"_staging-{plan.plugin}-{secrets.token_hex(4)}")
            os.mkdir(staging)
            try:
                _unpack(archive, staging)
                _swap(staging, dest, os.path.join(plugins_dir, f"_previous-{plan.plugin}-{secrets.token_hex(4)}"))
            finally:
                shutil.rmtree(staging, ignore_errors=True)
    except PackageRefused as refused:
        log.warning("Refused the %s package: %s", product.name, refused.code)
        raise
    log.info("Installed %s %s", plan.plugin, plan.version)
    return Installed(plan.plugin, plan.version, dest, os.path.join(dest, GUIDE_FOLDER))


def decode_guides(guide_path: str) -> dict:
    """Decrypt the installed guides in ``guide_path`` in place with the gateway's own decoder, and count them.

    Each guide file is decrypted with the claimed record (identity.json's or the KeyRing's) whose key opens it, so the
    licence must be claimed before this runs. Only ``guide_path`` is scanned, never the current folder or the home
    folder, so it must be the absolute path of a folder; anything else raises ValueError. Returns
    {"decoded": n, "locked": m}: the guide files now readable, and the ones left as they were because no claimed record
    opens them or they are damaged.
    """
    if not os.path.isabs(guide_path) or not os.path.isdir(guide_path):
        raise ValueError("decode_guides takes the absolute path of an installed product's guide folder")
    # Imported when used, as the CLI imports it: checking and installing a package need none of the decoder.
    from coreforged_mcp.cfmcp_guidebook_decode import claimed_records, decode_path

    records, _ = claimed_records()
    shard, slug = records[0] if records else ("", "")
    results = decode_path(guide_path, shard, slug, choices=records)
    decoded = sum(1 for result in results if result["status"] == "decoded")
    counts = {"decoded": decoded, "locked": len(results) - decoded}
    log.info("Guides for %s: %d decoded, %d locked", os.path.basename(os.path.dirname(guide_path)), decoded,
             counts["locked"])
    return counts


def _not_bundled(product: Product) -> None:
    if product.bundled:
        raise ValueError(f"{product.name} comes with the gateway: it has no package to check or install")


def _open_package(package) -> zipfile.ZipFile:
    """The open file ``package`` as a zip, once its size is under the cap."""
    if os.fstat(package.fileno()).st_size > MAX_PACKAGE_BYTES:
        raise PackageRefused("too_big")
    try:
        return zipfile.ZipFile(package)
    except Exception as e:  # zipfile raises several types for a file it can't read as a zip, and each means the same
        raise PackageRefused("bad_zip") from e


def is_encrypted(info: zipfile.ZipInfo) -> bool:
    """Whether the zip marks the entry ``info`` as encrypted. check_package refuses such an entry ("encrypted_entry"),
    and so does install-plugin."""
    return bool(info.flag_bits & 0x1)


def _check(archive: zipfile.ZipFile, product: Product) -> Plan:
    entries = archive.infolist()
    if len(entries) > MAX_ENTRIES:
        raise PackageRefused("too_many_entries")
    total = 0
    for info in entries:
        # orig_filename is the name as the zip spells it: zipfile's filename turns "\" into "/" on Windows only.
        if _unsafe(info.orig_filename):
            raise PackageRefused("unsafe_path")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise PackageRefused("symlink")
        if is_encrypted(info):
            raise PackageRefused("encrypted_entry")
        if info.file_size > MAX_ENTRY_BYTES:
            raise PackageRefused("too_big")
        total += info.file_size
    if total > MAX_UNPACKED_BYTES:
        raise PackageRefused("too_big")
    if _clash([info.orig_filename for info in entries]):
        raise PackageRefused("duplicate_entry")
    manifests = [info for info in entries if info.orig_filename == MANIFEST]
    if not manifests:
        raise PackageRefused("no_manifest")
    if sum(1 for info in entries if info.orig_filename.rsplit("/", 1)[-1].casefold() == "plugin.json") > 1:
        raise PackageRefused("bad_manifest")
    manifest = _manifest(archive, manifests[0])
    if manifest["name"] != product.plugin:
        raise PackageRefused("wrong_product")
    version = manifest.get("version")
    if not isinstance(version, str) or len(version) > 64 or not version.isprintable():
        version = ""  # shown to the buyer and logged, so only a short line of printable text is kept
    return Plan(manifest["name"], version, tuple(info.orig_filename for info in entries))


def unsafe_name(name) -> bool:
    """Is ``name`` a relative, "/"-separated path that can't be written as given on every system the gateway runs on?
    The rule check_package holds each entry's name to (unsafe_path), without its rule for plugin/guide. install-plugin
    holds to it every file it unpacks, its plugin's name and each skill's name."""
    if not isinstance(name, str) or not name or name.startswith(("/", "\\")) or "\\" in name or ":" in name:
        return True
    parts = (name[:-1] if name.endswith("/") else name).split("/")
    return any(_unsafe_part(part) for part in parts)


def _unsafe(name: str) -> bool:
    """Is ``name`` an entry's name that can't be unpacked as written on every system the gateway runs on?"""
    if unsafe_name(name):
        return True
    parts = (name[:-1] if name.endswith("/") else name).split("/")
    return parts[0] == "plugin" and len(parts) > 1 and parts[1].casefold() == GUIDE_FOLDER


def _unsafe_part(part: str) -> bool:
    if part in ("", ".", "..") or part.endswith((".", " ")):
        return True
    if any(unicodedata.category(c) == "Cc" or c in _NOT_IN_A_WINDOWS_NAME for c in part):
        return True
    return part.split(".", 1)[0].rstrip(" ").casefold() in _DEVICES


def _destination(name: str) -> str:
    """Where entry ``name`` goes, relative to the product's folder. A folder's entry keeps its trailing "/", and
    plugin/ itself is the product's folder, ""."""
    return name[len(PLUGIN_FOLDER):] if name.startswith(PLUGIN_FOLDER) else f"{GUIDE_FOLDER}/{name}"


def _clash(names: list[str]) -> bool:
    """Are two of the entries' ``names`` the same compared without regard to case, as Windows compares them? Or do two
    entries land on one file or folder, or one as a file where another needs a folder?

    Names one case apart are refused even where this layout would put them in different places (Plugin/ goes under
    guide/, plugin/ doesn't): unzipped anywhere else on Windows, one overwrites the other, so no sound package has them.
    """
    if len({name.casefold() for name in names}) < len(names):
        return True
    seen, files, folders = set(), set(), set()
    for destination in map(_destination, names):
        key = destination.casefold()
        if key in seen:
            return True
        seen.add(key)
        path = key.rstrip("/")
        if not path:
            continue
        parts = path.split("/")
        folders.update("/".join(parts[:i]) for i in range(1, len(parts)))
        (folders if key.endswith("/") else files).add(path)
    return not files.isdisjoint(folders)


def _manifest(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> dict:
    if info.file_size > MAX_MANIFEST_BYTES:
        raise PackageRefused("bad_manifest")
    with _open_entry(archive, info) as source:
        data = _read(source, MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES:
        raise PackageRefused("bad_manifest")
    try:
        manifest = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise PackageRefused("bad_manifest") from None
    name = manifest.get("name") if isinstance(manifest, dict) else None
    if not isinstance(name, str) or not _PLUGIN_NAME.fullmatch(name):
        raise PackageRefused("bad_manifest")
    return manifest


def _open_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo):
    try:
        return archive.open(info)
    except Exception as e:  # damaged data: zipfile and each compression method raise their own types for it
        raise PackageRefused("bad_zip") from e


def _read(source, size: int) -> bytes:
    try:
        return source.read(size)
    except Exception as e:  # as in _open_entry
        raise PackageRefused("bad_zip") from e


def _unpack(archive: zipfile.ZipFile, staging: str) -> None:
    os.mkdir(os.path.join(staging, GUIDE_FOLDER))
    written, total = [], 0
    for info in archive.infolist():
        if info.orig_filename in SIGNATURE_ENTRIES:  # kept by keep_signature, below
            continue
        target = os.path.join(staging, *_destination(info.orig_filename).rstrip("/").split("/"))
        if info.is_dir():
            os.makedirs(target, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        size = 0
        with _open_entry(archive, info) as source, open(target, "xb") as out:
            while chunk := _read(source, _CHUNK):
                size += len(chunk)
                total += len(chunk)
                if size > MAX_ENTRY_BYTES or total > MAX_UNPACKED_BYTES:
                    raise PackageRefused("too_big")
                out.write(chunk)
        written.append(target)
    root = os.path.normcase(os.path.realpath(staging)) + os.sep
    if not all(os.path.normcase(os.path.realpath(path)).startswith(root) for path in written):
        raise PackageRefused("unsafe_path")
    keep_signature(archive, staging)


def keep_signature(archive: zipfile.ZipFile, folder: str) -> None:
    """Keep the kit signature ``archive`` carries, with its plugin.json, in ``folder``/KIT_RECORD, each under its name
    in KIT_RECORD_FILES. A package without both signature entries keeps nothing. Damaged data raises PackageRefused
    ("bad_zip")."""
    entries = {info.orig_filename: info for info in archive.infolist()}
    if not all(entry in entries for entry in SIGNATURE_ENTRIES):
        return
    record = os.path.join(folder, KIT_RECORD)
    os.makedirs(record, exist_ok=True)
    for entry, kept in KIT_RECORD_FILES.items():
        if entry in entries:
            if entries[entry].file_size > MAX_MANIFEST_BYTES * 16:
                raise PackageRefused("too_big")
            with _open_entry(archive, entries[entry]) as source, open(os.path.join(record, kept), "wb") as out:
                out.write(_read(source, MAX_MANIFEST_BYTES * 16))


def _swap(staging: str, dest: str, previous: str) -> None:
    """Put ``staging`` at ``dest``. An earlier copy there is moved aside to ``previous`` first, put back if the new copy
    can't take its place, and removed once it has."""
    moved = os.path.lexists(dest)
    if moved:
        os.replace(dest, previous)
    try:
        os.replace(staging, dest)
    except BaseException:
        if moved:
            try:
                os.replace(previous, dest)
            except OSError:
                log.error("The earlier copy of %s could not be put back. It is at %s", os.path.basename(dest), previous)
        raise
    if moved:
        shutil.rmtree(previous, ignore_errors=True)
        if os.path.lexists(previous):
            log.warning("The earlier copy of %s could not be removed. It is at %s", os.path.basename(dest), previous)


# --- The bundle installer: which kit zips a release zip or a folder holds ----------------------------------------------
# `coreforged-mcp install-bundle` installs each kit zip of a bundle one by one, through install-plugin. This part only
# finds the zips and installs nothing. A folder's zips are used where they lie. A release zip's are unpacked one at a time
# into a scratch folder that the caller makes and removes.

MAX_BUNDLE_KITS = 64  # a bundle with more kit zips than any release holds is refused as a whole, never cut short


class BundleRefused(Exception):
    """A bundle that can't be used as a whole. ``code`` is one of not_found, not_a_zip, unreadable, none, too_many (kit zips),
    too_many_entries, too_big and disk, and the message is the code alone, so it never carries a path."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class BundleKit:
    """One kit zip of a bundle. ``path`` is the zip install-plugin reads, or None when the release zip couldn't give it
    up or must not be installed, and ``problem`` then says why (unsafe_name, encrypted, too_big, unreadable,
    duplicate, whose ``clash`` names the other zips for the same plugin). ``near`` is where the folder the
    buyer unzipped the kit into is looked for when that isn't beside ``path``: beside the release zip it came out of.
    ``where`` is the folder the zip sat in, inside the release zip or under the folder given, and "" at the top: it
    tells two zips of one file name apart."""

    name: str
    path: str | None
    near: str | None = None
    problem: str | None = None
    clash: tuple[str, ...] = ()
    where: str = ""


def _by_name(name: str) -> tuple[str, str]:
    return name.casefold(), name


def _zips_in(folder: str, strict: bool) -> list[str]:
    """The .zip files directly in ``folder``, by name, leaving out hidden ones (a copy's "._" companion, for one). A
    folder that can't be listed is refused when ``strict``, and holds none otherwise."""
    try:
        names = sorted(os.listdir(folder), key=_by_name)
    except OSError:
        if strict:
            raise BundleRefused("unreadable") from None
        return []
    return [os.path.join(folder, name) for name in names
            if name.casefold().endswith(".zip") and not name.startswith(".")
            and os.path.isfile(os.path.join(folder, name))]


def _kits_in_folder(folder: str) -> list[BundleKit]:
    zips = _zips_in(folder, strict=True)
    if not zips:  # an unzipped release keeps its kits one folder down
        try:
            inner = sorted(os.listdir(folder), key=_by_name)
        except OSError:
            raise BundleRefused("unreadable") from None
        for name in inner:
            if os.path.isdir(os.path.join(folder, name)):
                zips += _zips_in(os.path.join(folder, name), strict=False)
            if len(zips) > MAX_BUNDLE_KITS:
                break
    if not zips:
        raise BundleRefused("none")
    if len(zips) > MAX_BUNDLE_KITS:
        raise BundleRefused("too_many")
    return [BundleKit(os.path.basename(path), path, where=_where_in(folder, path)) for path in zips]


def _entry_name(info: zipfile.ZipInfo) -> str:
    """The file name an entry of a release zip is kept under: its last part, however the zip separates its parts."""
    return info.filename.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _kits_in_release(path: str, scratch: str) -> list[BundleKit]:
    try:
        archive = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, zlib.error, EOFError, UnicodeDecodeError):
        raise BundleRefused("not_a_zip") from None
    except OSError:
        raise BundleRefused("unreadable") from None
    with archive as zf:
        entries = zf.infolist()
        if len(entries) > MAX_ENTRIES:
            raise BundleRefused("too_many_entries")
        if any(info.filename.endswith("plugin.json") for info in entries) or is_keyring_kit(zf):  # a kit zip itself
            return [BundleKit(os.path.basename(path), path)]
        inside = sorted((info for info in entries
                         if not info.is_dir() and info.filename.casefold().endswith(".zip")
                         and not _entry_name(info).startswith(".") and "__MACOSX" not in info.filename.split("/")),
                        key=lambda info: (_by_name(_entry_name(info)), info.filename))
        if not inside:
            raise BundleRefused("none")
        if len(inside) > MAX_BUNDLE_KITS:
            raise BundleRefused("too_many")
        beside = os.path.dirname(os.path.abspath(path))
        kits, unpacked = [], 0
        for number, info in enumerate(inside, 1):
            name = _entry_name(info)
            problem = ("unsafe_name" if unsafe_name(name) else "encrypted" if is_encrypted(info)
                       else "too_big" if info.file_size > MAX_PACKAGE_BYTES else None)
            target = os.path.join(scratch, f"{number:02d}", name)
            if problem is None:
                try:
                    os.makedirs(os.path.dirname(target))
                    size = 0
                    with zf.open(info) as source, open(target, "wb") as out:
                        while chunk := source.read(_CHUNK):
                            size += len(chunk)
                            unpacked += len(chunk)
                            if unpacked > MAX_UNPACKED_BYTES:
                                raise BundleRefused("too_big")
                            if size > MAX_PACKAGE_BYTES:
                                problem = "too_big"
                                break
                            out.write(chunk)
                except (zipfile.BadZipFile, zlib.error, EOFError, UnicodeDecodeError, RuntimeError, NotImplementedError):
                    problem = "unreadable"  # a size or checksum the zip states falsely, or a way of packing it can't read
                except OSError:
                    raise BundleRefused("disk") from None
            kits.append(BundleKit(name, None if problem else target, os.path.join(beside, name), problem,
                                  where=_entry_dir(info)))
        return kits


def bundle_kits(path: str, scratch: str) -> list[BundleKit]:
    """The kit zips ``path`` holds, in the order they install. A folder gives the .zip files in it, or, when it holds
    none, the ones in the folders one level down (an unzipped release keeps its kits in one), each used where it lies. A
    zip with a plugin.json in it is a kit itself, and a bundle of one. Any other zip is a release zip: each .zip inside
    it is unpacked into a folder of its own under ``scratch``, which the caller makes and removes. A kit zip that can't
    be unpacked from it comes back with ``problem`` set, so one bad kit costs only itself. What is wrong with the bundle
    as a whole raises BundleRefused."""
    if os.path.isdir(path):
        return _kits_in_folder(path)
    if not os.path.isfile(path):
        raise BundleRefused("not_found")
    return _kits_in_release(path, scratch)


def kit_plugin_name(zip_path: str) -> str | None:
    """The plugin install-plugin would install the kit zip at ``zip_path`` as: the "name" in the first plugin.json it
    finds, else the zip's own file name. None when the zip can't be read as far as that, so install-plugin alone says what
    is wrong with it."""
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            candidates = [name for name in zf.namelist() if name.endswith("plugin.json")]
            if not candidates:
                return None
            info = zf.getinfo(candidates[0])
            if info.file_size > MAX_MANIFEST_BYTES or is_encrypted(info):
                return None
            manifest = json.loads(zf.read(info))
    except (OSError, ValueError, RecursionError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError,
            NotImplementedError):
        return None
    if not isinstance(manifest, dict):
        return None
    name = manifest.get("name", os.path.basename(zip_path).replace(".zip", ""))
    return name if isinstance(name, str) and name else None


def mark_duplicates(kits: list[BundleKit]) -> list[BundleKit]:
    """``kits`` with every zip that shares its plugin with another zip of the same bundle held back: each comes back
    unused, with ``problem`` "duplicate" and ``clash`` naming the others, and none of them is installed. That keeps one
    zip of the bundle from going over another. It looks inside the bundle only: install-plugin compares no versions, so a
    kit of the bundle still goes over a copy that is already installed, older or newer. Plugins compare in any case, as
    Windows finds a folder. A zip whose plugin can't be read is left for install-plugin to refuse."""
    by_plugin: dict[str, list[int]] = {}
    for at, kit in enumerate(kits):
        if kit.path is not None:
            plugin = kit_plugin_name(kit.path)
            if plugin is not None:
                by_plugin.setdefault(plugin.casefold(), []).append(at)
    marked = list(kits)
    for held in by_plugin.values():
        if len(held) > 1:
            for at in held:
                marked[at] = BundleKit(kits[at].name, None, kits[at].near, "duplicate",
                                       tuple(bundle_label(kits[other], kits) for other in held if other != at),
                                       kits[at].where)
    return marked


KEYRING_KIT = "agent-keyring"  # the plugin the KeyRing's kit is signed for. It holds no plugin: the KeyRing comes with the gateway


def is_keyring_kit(archive: zipfile.ZipFile) -> bool:
    """Does the open zip give itself out as the KeyRing's kit: no plugin of its own, and a signed manifest that names
    KEYRING_KIT? This only routes it. cfmcp_kit_signature.check_archive still has to verify it, as it verifies any kit, and
    a zip it refuses is refused. A zip with no signature, or one signed for another plugin, is not this kit."""
    entries = {info.orig_filename: info for info in archive.infolist()}
    if not all(entry in entries for entry in SIGNATURE_ENTRIES):
        return False
    info = entries[SIGNATURE_ENTRIES[0]]
    if info.file_size > MAX_MANIFEST_BYTES * 16 or is_encrypted(info):
        return False
    try:
        manifest = json.loads(archive.read(info))
    except (ValueError, RecursionError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        return False
    return isinstance(manifest, dict) and manifest.get("plugin") == KEYRING_KIT


def _where_in(folder: str, path: str) -> str:
    """The folder under ``folder`` that the zip at ``path`` sits in, "/"-separated, or "" when it sits in ``folder``."""
    rel = os.path.relpath(os.path.dirname(path), folder).replace("\\", "/")
    return "" if rel == "." else rel


def _entry_dir(info: zipfile.ZipInfo) -> str:
    """The folder an entry of a release zip sits in, as the zip names it, or "" at the top."""
    return info.filename.replace("\\", "/").rstrip("/").rpartition("/")[0]


def bundle_label(kit: BundleKit, kits: list[BundleKit]) -> str:
    """What a line calls ``kit``: its file name, and, when another zip of the bundle has the same file name, the folder it
    sat in too (``eom-v1.5.4.zip in kits/a``), so each line says which one it is about."""
    if kit.where and sum(1 for other in kits if other.name == kit.name) > 1:
        return f"{kit.name} in {kit.where}"
    return kit.name
