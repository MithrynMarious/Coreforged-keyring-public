"""A product claimed on the menu page: its shard checked and kept, then the product downloaded, installed and docked.

run_claim is the page's pipeline (cfmcp_welcome_page.open_page's ``pipeline``). It runs on the page's claim thread and
reports through the page's Steps:

1. The shard is checked and kept as the `claim` command keeps it: the licence service checks it, and it goes in
   identity.json and on the KeyRing. The answer names the licence's product and its email, masked.
2. The KeyRing comes with the gateway and is free, so it needs nothing more. Any other product is downloaded with the
   buyer's email: the one the page sent, or else the one on file. A typed email whose masked form isn't the licence's
   is questioned once, since it is most likely a typo, and sending it again confirms it. A typed email is kept on file
   once the download service has taken it.
3. The package is fetched into a temporary folder and installed in ~/.coreforged/plugins/<plugin>, and its file and
   folder are removed whatever happens. A copy already installed there is read first (S-42, DAM walk B #33): a copy whose
   signed record can't be read, or fails, stops the claim before it uses a download, and nothing is replaced. The account's
   release has its version only in its package (the download service's answer carries none), so the package is fetched and
   read, and then a checked, signed copy is kept, and nothing is installed over it, unless the release is shown to be newer:
   both versions can be read (cfmcp_plugin_copy.version_key) and the release's is higher. At one number the installed copy
   stays, since a patch keeps its number under a new signed record, and a version that can't be read, on either side,
   never makes a replace of a checked copy. A record folder that is there but reads as gone (emptied, its manifest
   missing, a file in its place) is a record that fails, and stops the claim. The claim says what it kept, or what it
   replaced and by what record, on the page and in the claim log. The guides and the dock go on over the copy kept. A kit
   install-plugin put there has no guide folder, so it has none to open or hold here: the guides in the folder the buyer
   unzipped are open_for's.
4. The guides are opened in place. If they can't be, the product is installed all the same.
5. The product joins the docked list, ~/.coreforged/docked.json, which no gateway docks from at start any more, and
   the product docks at once in the gateway, which passes its dock in. A claim adds to the list, so the products
   already on it stay.

A refusal ends the claim in the page's stop for it, and any other failure in server_error. A claim whose page has gone
(Steps.stopped) stops before the next step that would change this computer or use one of the licence's downloads, and
says nothing more to the page. Two claims of one product never run at once.

email_status and update_email are the page's hooks for the email on file. The page lists every product it is given,
and mark_owned marks each one as the buyer's or not (owned_products), so the page can grey out the rest.

The shard, the email, its masked form and the download link never reach the log, the console or an exception's
message; the masked form goes to the page alone. The log holds codes and counts. Nothing here imports the gateway,
which docks every plugin as it is imported, so the gateway passes its dock in.
"""
import contextlib
import http.client
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import urllib.error
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from coreforged_mcp import cfmcp_docked as docked
from coreforged_mcp import cfmcp_email_on_file as email_on_file
from coreforged_mcp import cfmcp_identity as identity
from coreforged_mcp import cfmcp_kit_guides
from coreforged_mcp import cfmcp_kit_signature as kit_signature
from coreforged_mcp import cfmcp_product_download as download
from coreforged_mcp import cfmcp_product_install as products
from coreforged_mcp.cfmcp_plugin_copy import version_key
from coreforged_mcp.cfmcp_welcome_page import ClaimRequest, Steps

log = logging.getLogger("coreforged.products")
# The claim's own log: run_claim's lines, codes only as they are, kept in ~/.coreforged/logs/claim.log whatever level the
# process logs at, so an agent can read why a claim stopped after its page or its command has gone.
CLAIM_LOG = ("logs", "claim.log")  # under cfmcp_identity.COREFORGED_DIR
CLAIM_LOG_MAX = 256 * 1024  # past this many bytes the file starts again, keeping one old copy as claim.log.1
_SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")  # a slug the claim's lines show as it is; any other, by its length

Dock = Callable[[str], dict]  # a plugin's name -> {"docked", "reason", "restart_needed", "tools"}

CLAIM_WAIT_S = 30  # how long a claim waits for a claim of the same product that is still running
_KEYRING = "keyring"  # the KeyRing's plugin, which comes with the gateway
# What docking answers when no dock is passed in, as on the command line: nothing docks there, and the page says
# Claude docks the product when a task needs it (its "restart" notice, which asks for no restart).
_NO_DOCK = {"docked": False, "reason": "no_session", "restart_needed": True, "tools": 0}
# verify-shard's refusals by status. Any other status is server_error.
_VERIFY_STOPS = {400: "wrong_shard", 403: "revoked", 404: "not_found"}
# The download refusals the page has a stop of the same name for. Every other is server_error.
_DOWNLOAD_STOPS = ("email_mismatch", "not_found", "revoked", "download_limit", "network_error")
_CODE = re.compile(r"[a-z][a-z_]{0,47}")

_locks = threading.Lock()
_claim_locks: dict[str, threading.Lock] = {}  # by plugin: held while a claim of that product runs


class _Stop(Exception):
    """A claim that ends in the page's stop ``state``. ``why`` is a code or a status for the log, never a secret.
    ``refusal`` is the sentence the page shows for kit_refused (cfmcp_kit_signature.menu_refusal), None otherwise."""

    def __init__(self, state: str, why: str | None = None, refusal: str | None = None):
        super().__init__(state)
        self.state, self.why, self.refusal = state, why, refusal


class _Abandoned(Exception):
    """A claim whose page has gone, stopped before ``step``."""

    def __init__(self, step: str):
        super().__init__(step)
        self.step = step


def _say(level: int, message: str, *args) -> None:
    """Log one of the claim's lines, and keep it in the claim log."""
    log.log(level, message, *args)
    _keep(message, args)


def _keep(message: str, args: tuple) -> None:
    """Add ``message % args`` to the claim log, after the time it was written. A log that can't be written, for any
    reason, is left as it is and the claim goes on, since _say runs in run_claim's handlers; the process's own log says
    so at debug level. On Mac and Linux the log is its owner's alone: its folder is made 0700, and the file 0600."""
    path = Path(identity.COREFORGED_DIR, *CLAIM_LOG)
    try:
        line = message % args
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > CLAIM_LOG_MAX:
            path.replace(path.with_name(path.name + ".1"))
        # O_BINARY, which open() adds when it opens by name, so the newline is the text layer's whatever the C runtime's
        # default mode is.
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
        with open(os.open(path, flags, 0o600), "a", encoding="utf-8") as kept:
            kept.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {line}\n")
    except Exception as error:
        log.debug("The claim log couldn't be written (%s)", type(error).__name__)


def _slug_shown(slug) -> str:
    """The licence's slug as the claim's lines show it. It's the server's string, so it's shown as it is only when it's
    shaped like a slug, and otherwise by its length alone."""
    if isinstance(slug, str) and _SLUG.fullmatch(slug):
        return repr(slug)
    return f"(an unrecognised slug, {len(slug) if isinstance(slug, str) else 0} characters)"


def run_claim(request: ClaimRequest, steps: Steps, *, dock: Dock | None = None) -> None:
    """The page's pipeline: claim the product that ``request``'s shard is for, reporting through ``steps``.

    ``dock`` docks an installed product by its plugin's name and answers as cfmcp_gateway.dock_installed_product does.
    None, as on the command line, means nothing docks in this process, and the page says Claude docks the product when
    a task needs it. A refusal ends the claim in the page's stop for it, and any other failure in server_error. Either
    way the step it stopped at is marked failed, and the log says why by codes alone, as the claim log does (_say).
    """
    masked, step = None, "identity"
    try:
        steps.step(step, "running")
        claimed = _claim_the_shard(request.shard)
        slug, masked = claimed.get("product"), claimed.get("email_masked")
        steps.step(step, "done")
        step = None
        product = products.product_for(slug)
        if product is None:
            _say(logging.WARNING, "No product has the licence's slug %s", _slug_shown(slug))
            raise _Stop("server_error")
        if product.bundled:
            steps.step("download", "skipped")
            steps.step("guides", "skipped")
            steps.step("tools", "done")
        else:
            with _one_claim_at_a_time(product):
                email = _email_for(request, masked)
                step = "download"
                installed = _download_and_install(request, slug, email, product, steps)
                step = "guides"
                _open_guides(installed, steps)
                _hold_opened_guides(installed, product, (request.shard, slug))
                step = "tools"
                _make_ready(product, steps, dock)
        steps.finish(product.name)
    except _Abandoned as abandoned:
        _say(logging.INFO, "Claim abandoned before %s", abandoned.step)
    except _Stop as stop:
        level = logging.WARNING if stop.state in ("server_error", "network_error") else logging.INFO
        _say(level, "Claim stopped: %s%s", stop.state, f" ({stop.why})" if stop.why else "")
        if step:
            steps.step(step, "failed")
        if stop.refusal is not None:
            steps.fail(stop.state, refusal=stop.refusal)
        else:
            steps.fail(stop.state, masked_email=masked if stop.state == "email_check" else None)
    except Exception as error:  # its message can quote what it was handed, so only its type and code are logged
        _say(logging.WARNING, "Claim stopped: server_error (%s)", _kind(error))
        if step:
            steps.step(step, "failed")
        steps.fail("server_error")


def _claim_the_shard(shard: str) -> dict:
    """cfmcp_identity.claim, whose refusal becomes the page's stop. claim raises ValueError for verify-shard's refusal
    and for a service it couldn't reach, from inside the handler for the error it met, so that error says which. Any
    other refusal is identity.json's or the KeyRing store's, and server_error."""
    try:
        return identity.claim(shard)
    except ValueError as refused:
        met = refused.__context__
        if isinstance(met, urllib.error.HTTPError):
            raise _Stop(_VERIFY_STOPS.get(met.code, "server_error"), f"HTTP {met.code}") from None
        if isinstance(met, (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)):
            raise _Stop("network_error", type(met).__name__) from None
        raise _Stop("server_error", type(met or refused).__name__) from None


@contextlib.contextmanager
def _one_claim_at_a_time(product: products.Product):
    """Hold ``product``'s claim lock. A claim of it that is still running, such as one whose page has gone and which
    stops at its next check, is waited for up to CLAIM_WAIT_S, and then this claim is refused."""
    with _locks:
        lock = _claim_locks.setdefault(product.plugin, threading.Lock())
    if not lock.acquire(timeout=CLAIM_WAIT_S):
        raise _Stop("server_error", "claim_in_progress")
    try:
        yield
    finally:
        lock.release()


def _email_for(request: ClaimRequest, licence_masked) -> str:
    """The email to download with, normalised: the one the page sent, or else the one on file. Unless the buyer has
    confirmed it, a typed email whose masked form isn't the licence's is questioned with email_check. One on file isn't
    questioned: it was kept only after the download service took it."""
    email = request.email if request.email is not None else _email_on_file()
    if email is None:
        raise _Stop("email_needed")
    try:
        email = email_on_file.normalise_email(email)
    except ValueError:
        raise _Stop("wrong_email") from None
    if (request.email is not None and not request.confirm_email and _is_mask(licence_masked)
            and not email_on_file.looks_like(email, licence_masked)):
        raise _Stop("email_check")
    return email


def _is_mask(masked) -> bool:
    """Is ``masked`` an email masked as the licence service masks one? A licence whose email the service doesn't give
    back that way (an empty field, or a word in its place) leaves nothing to check a typed email against."""
    return isinstance(masked, str) and "@" in masked


def _email_on_file() -> str | None:
    """The email on file, or None when there is none or this computer can't read it, so the buyer is asked."""
    try:
        return email_on_file.load_email()
    except email_on_file.EmailStoreUnavailable:
        return None


def _download_and_install(request: ClaimRequest, slug: str, email: str, product: products.Product,
                          steps: Steps) -> products.Installed:
    """Ask the download service for the package and keep a typed email it took, then fetch the package into a
    temporary folder and install it. The folder and the file in it are removed whatever happens."""
    held = _held_kit(product)  # first, so a record that can't be read or fails stops the claim before it uses a download
    steps.step("download", "running")
    _go_on(steps, "request_download")
    try:
        ticket = download.request_download(request.shard, slug, email)
    except download.DownloadRefused as refused:
        raise _download_stop(refused) from None
    if request.email is not None and email != _email_on_file():
        _go_on(steps, "save_email")
        try:
            email_on_file.save_email(email)
        except email_on_file.EmailStoreUnavailable:  # logged by its reason where it was raised
            steps.notice("email_not_saved")
    folder = tempfile.mkdtemp(prefix="coreforged-download-")
    try:
        try:
            package = str(download.fetch_package(ticket, folder, should_stop=lambda: steps.stopped))
        except download.DownloadRefused as refused:
            if refused.detail == "stopped":
                raise _Abandoned("fetch_package") from None
            raise _download_stop(refused) from None
        _check_package_signature(package, product, (request.shard, slug))
        offered = _offered_version(package, product)
        if held is not None and _is_kept(held, offered):
            installed = _keep_held(held, product, offered, steps)
        else:
            steps.phase("installing")
            _go_on(steps, "install_package")
            try:
                installed = products.install_package(package, product)
            except products.PackageRefused as refused:
                raise _Stop("server_error", f"package {refused.code}") from None
            if held is not None:
                _name_the_replaced(held, product, installed.version, steps)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        if os.path.lexists(folder):
            log.warning("The download's temporary folder could not be removed")
    steps.step("download", "done")
    return installed


@dataclass(frozen=True)
class _Held:
    """The copy of a product already installed, as a claim reads it before it downloads: its folder, its version (a short
    line of printable text, "" when its plugin.json gives none), the fingerprint of the signed record it keeps (None when
    it keeps none) and whether that record verified with the release key and every file is the one it signed (checked)."""
    folder: str
    version: str
    fingerprint: str | None
    checked: bool


@dataclass(frozen=True)
class _KeptKit(products.Installed):
    """The installed copy a claim kept as it stood. Nothing after the install (the guides' hold) removes it."""


def _held_kit(product: products.Product) -> _Held | None:
    """The copy of ``product`` already installed, or None for a computer with none (the claim then installs as it always
    did). A copy with no record folder at all, or with none checked because no release key is pinned, is read as it stands
    and is never kept: the claim installs over it and says so. A copy whose signed record can't be read just now, or fails
    (cfmcp_kit_signature.check_installed), stops the claim in kit_refused with its reason, and nothing is replaced: no
    failing or unreadable record ever makes a replace. A record folder that is there but reads as gone (emptied, its
    manifest missing, a file in its place) fails too: keep_signature makes that folder for a signed package only."""
    folder = os.path.join(products.default_plugins_dir(), product.plugin)
    if not os.path.isdir(folder):
        return None
    version = _installed_version(folder)
    if not kit_signature.enforcing():
        return _Held(folder, version, None, False)
    state, fingerprint = kit_signature.record_reading(folder)
    if state == "gone":
        if os.path.lexists(os.path.join(folder, kit_signature.RECORD_DIR)):  # there, and reads as gone: a record that fails
            raise _Stop("kit_refused", "installed unsigned", _held_refusal(product, "unsigned"))
        return _Held(folder, version, None, False)
    if state == "unreadable":
        raise _Stop("kit_refused", "installed record_unreadable", _held_refusal(product, None))
    try:
        kit_signature.check_installed(folder, product.plugin)
    except kit_signature.KitRefused as refused:
        raise _Stop("kit_refused", f"installed {refused.code}", _held_refusal(product, refused.code)) from None
    return _Held(folder, version, fingerprint, True)


def _installed_version(folder: str) -> str:
    """The version the plugin.json in ``folder`` declares, as a short line of printable text, or "" when it gives none."""
    try:
        with open(os.path.join(folder, "plugin.json"), "rb") as handle:
            data = handle.read(products.MAX_MANIFEST_BYTES + 1)
        version = json.loads(data.decode("utf-8")).get("version") if len(data) <= products.MAX_MANIFEST_BYTES else None
    except (OSError, ValueError, AttributeError):
        return ""
    return version if isinstance(version, str) and len(version) <= 64 and version.isprintable() else ""


def _held_refusal(product: products.Product, code: str | None) -> str:
    """The sentence the page shows when the copy of ``product`` already installed stops the claim. ``code`` is why its
    signed record failed (cfmcp_kit_signature.REASONS), or None for a record that can't be read just now."""
    name = kit_signature.shown(product.plugin)
    if code is None:
        return (f"{name} is already installed, but its signed record can't be read just now: an antivirus scan or a file "
                "sync may be holding it. The claim stopped and changed nothing. Close whatever holds it, then claim again.")
    return (f"{name} is already installed, but it isn't the signed copy: {kit_signature.REASONS.get(code, code)}. The "
            "claim stopped and changed nothing. To go on, install the signed kit again with install-plugin, or remove the "
            f"{product.plugin} folder in your CoreForged plugins folder and claim again.")


def _offered_version(package: str, product: products.Product) -> str:
    """The version of the account's release, which only its package says: plugin.json's, as products.check_package reads it."""
    try:
        return products.check_package(package, product).version
    except products.PackageRefused as refused:
        raise _Stop("server_error", f"package {refused.code}") from None


def _is_kept(held: _Held, offered: str) -> bool:
    """Does ``held`` stay? A checked, signed copy stays unless the account's release is shown to be newer: both versions can
    be read (version_key, which compares by number) and the release's is higher. At one number the installed copy stays,
    since a patch keeps its number under a new signed record. A version that can't be read, on either side ("1.5.3-rc1",
    "v1.5.3", none, a bare number), shows nothing, so it never makes a replace of a checked copy."""
    have, want = version_key({"version": held.version}), version_key({"version": offered})
    return held.checked and not (have is not None and want is not None and want > have)


def _keep_held(held: _Held, product: products.Product, offered: str, steps: Steps) -> products.Installed:
    """Keep ``held`` as it stands and say so, in the claim log and on the page: its version and its signed record's fingerprint."""
    version = held.version or "copy with no readable version"  # a fill can't be empty, and a version that can't be read still stays
    release = offered or "release with no readable version"
    _say(logging.INFO, "Kept signed %s (record %s)", version, held.fingerprint)
    steps.notice("kit_kept", fills={"product": kit_signature.shown(product.plugin), "version": version,
                                    "record": held.fingerprint, "offered": release})
    return _KeptKit(product.plugin, held.version, held.folder, os.path.join(held.folder, products.GUIDE_FOLDER))


def _name_the_replaced(held: _Held, product: products.Product, new_version: str, steps: Steps) -> None:
    """Say what the install replaced, in the claim log and on the page: its version, and its signed record's fingerprint or
    that it had none. The install keeps no backup of it (an earlier copy is removed)."""
    record = f"record {held.fingerprint}" if held.fingerprint else "no signed record"
    old = held.version or "copy with no readable version"
    new = new_version or "a copy with no readable version"
    _say(logging.INFO, "Replaced %s (%s) with %s", old, record, new)
    steps.notice("kit_replaced", fills={"product": kit_signature.shown(product.plugin), "old": old, "record": record,
                                        "offered": new})


def _download_stop(refused: download.DownloadRefused) -> _Stop:
    """The page's stop for a download refusal: its own stop for one the buyer can act on or wait out, and server_error
    for the rest (a request the service refused, a link that isn't its own, a package over the cap, a fault)."""
    state = refused.code if refused.code in _DOWNLOAD_STOPS else "server_error"
    return _Stop(state, " ".join(part for part in (refused.code, refused.detail) if part))


def _check_package_signature(path: str, product: products.Product, record: tuple[str, str] | None = None) -> None:
    """Refuse a downloaded package that the release key didn't sign as it stands, before it is installed, once a key
    is pinned (cfmcp_kit_signature.enforcing). With none pinned, as in a development build, check nothing and leave
    ``path`` untouched. ``record`` is the claim's own (shard, product slug), with which a guide the download sealed for
    this buyer opens to its signed bytes; without it a sealed guide is refused. A refusal is logged and shown on the
    page by the product's name, with the one command that gets the signed copy (menu_refusal), and the claim stops in
    kit_refused."""
    if not kit_signature.enforcing():
        return None
    try:
        kit_signature.check_zip(path, product.plugin, claimed=lambda: [record] if record else [])
    except kit_signature.KitRefused as refused:
        refusal = kit_signature.menu_refusal(product.plugin, refused.code)
        log.warning("%s", refusal)
        raise _Stop("kit_refused", f"package {refused.code}", refusal) from None
    return None


# The menu's notice for each cause a guide of the kit's folder stayed sealed or the folder couldn't be used: the causes the
# command line tells with cfmcp_kit_guides.lines_for, one notice for each, with its count.
# debt: mirrors lines_for's choice of causes, so the menu and the command line can disagree | revisit: when both take one list of causes
_KIT_FOLDER_NOTICE = {"other_code": "guides_other_code", "changed": "guides_changed", "damaged": "guides_unreadable",
                      "write_refused": "guides_write_refused", "cut_short": "guides_cut_short", "network": "guides_network",
                      "link": "guides_link"}
_SEALED_CAUSES = ("other_code", "changed", "damaged", "write_refused")  # why a guide stays sealed, in the order lines_for tells them


def _kit_folder_notices(there: dict) -> list[tuple[str, int]]:
    """(WORDS key, number of guides) for each cause the kit folder's guides stayed sealed or its folder couldn't be used, from
    open_for's answer ``there``, as lines_for chooses its lines. A guide sealed for an unknown cause, or that the counts leave
    out, is guides_sealed, which gives no cause."""
    problem = there.get("problem")
    counts = getattr(problem, "counts", None)
    if counts:
        notices = [(_KIT_FOLDER_NOTICE[cause], counts[cause]) for cause in _SEALED_CAUSES if counts.get(cause)]
        unnamed = max(there.get("sealed") or 0, sum(counts.values())) - sum(counts.get(cause, 0) for cause in _SEALED_CAUSES)
        if unnamed > 0:
            notices.append(("guides_sealed", unnamed))
        return notices
    cause = next((code for code in (problem, there.get("scan")) if code in _KIT_FOLDER_NOTICE), None)
    if cause:
        return [(_KIT_FOLDER_NOTICE[cause], there.get("sealed") or 0)]
    if there.get("sealed"):
        return [("guides_sealed", there["sealed"])]
    return []


def _open_guides(installed: products.Installed, steps: Steps) -> None:
    """Open the installed guides in place. The product is installed either way, so a failure marks the step failed and
    the claim goes on, and guides left locked are noted beside the step."""
    from coreforged_mcp.cfmcp_guidebook_decode import ScanRefused  # where decode_guides finds the decoder, when it runs

    steps.step("guides", "running")
    _go_on(steps, "decode_guides")
    # the guide in the folder the buyer unzipped the kit into opens with this claim too, no decode step, whatever
    # becomes of the installed copy's own. open_for never raises. The step's note is for the installed copy's own locked guides
    # alone (guides_locked); each cause the kit's folder has is a notice of its own, with its count (_kit_folder_notices).
    there = cfmcp_kit_guides.open_for(installed.plugin, installed.path)
    if _kept_without_guides(installed):  # the guides are in the folder the buyer unzipped, and open_for has opened those
        steps.step("guides", "done")
    else:
        try:
            counts = products.decode_guides(installed.guide_path)
        except (ValueError, ScanRefused, OSError) as error:
            log.warning("The guides weren't opened: %s", _kind(error))
            steps.step("guides", "failed", "guides_failed")
            return
        steps.step("guides", "done", "guides_locked" if counts["locked"] else None)
    for key, n in _kit_folder_notices(there):
        steps.notice(key, n)


def _kept_without_guides(installed: products.Installed) -> bool:
    """Is ``installed`` a copy the claim kept that has no guide folder? install-plugin puts a kit's plugin files in the plugin
    folder and leaves its guides in the folder the buyer unzipped it from, so a kit it installed has none to open or hold
    here. Asking for them would stop the claim in a state install-plugin leaves again."""
    return isinstance(installed, _KeptKit) and not os.path.lexists(installed.guide_path)


def _hold_opened_guides(installed: products.Installed, product: products.Product, record: tuple[str, str]) -> None:
    """Once the guides are opened in place, and once a release key is pinned, hold every guide the signed record lists
    to it as it now sits on disk: its signed bytes, or still sealed and opening with the claim's ``record`` to them
    (cfmcp_kit_signature.check_guides). Anything else rolls the install back, so the refusal's "Nothing was installed"
    holds and no guide text the release key didn't sign stays on disk, and the claim stops in kit_refused."""
    if not kit_signature.enforcing() or _kept_without_guides(installed):
        return None
    try:
        kit_signature.check_guides(installed.path, product.plugin, claimed=lambda: [record])
    except kit_signature.KitRefused as refused:
        if isinstance(installed, _KeptKit):  # the buyer's own copy, kept as it stood: the claim stops, and removes nothing
            refusal = (f"{kit_signature.shown(product.plugin)} {installed.version or 'copy with no readable version'} was kept, "
                       "but its guides are not the "
                       f"ones CoreForged signed: {kit_signature.REASONS.get(refused.code, refused.code)}. Nothing was "
                       "removed. Install the signed kit again with install-plugin to restore them.")
            log.warning("%s", refusal)
            raise _Stop("kit_refused", f"guides {refused.code}", refusal) from None
        shutil.rmtree(installed.path, ignore_errors=True)
        if os.path.lexists(installed.path):
            log.warning("The refused install's folder could not be removed")
        refusal = kit_signature.menu_refusal(product.plugin, refused.code)
        log.warning("%s", refusal)
        raise _Stop("kit_refused", f"guides {refused.code}", refusal) from None
    return None


def _make_ready(product: products.Product, steps: Steps, dock: Dock | None) -> None:
    """Add the product to the docked list, then dock it, or, where nothing docks in this process, have the page say
    Claude docks it when a task needs it."""
    steps.step("tools", "running")
    _go_on(steps, "docked.json")
    # debt: written, and read by no start, which docks what is claimed, installed and switched on (S-34) | revisit: when a product uninstalls after its job and leaves its skills behind
    docked.add_docked(product.plugin)
    _keep_the_yes(product)
    _go_on(steps, "dock")
    answer = _NO_DOCK if dock is None else dock(product.plugin)
    if answer.get("restart_needed"):
        steps.notice("restart")
    elif answer.get("reason") == "turned_off":  # a claim never changes the buyer's switch: installed, and off
        steps.notice("turned_off_terminal_notice" if docked.off_via(product.plugin) == "terminal" else "turned_off_notice")
    elif not answer.get("docked"):
        reason = answer.get("reason")
        log.warning("%s wasn't docked: %s", product.plugin, reason if _is_code(reason) else "no reason given")
        steps.step("tools", "failed", "tools_failed")
        return
    steps.step("tools", "done")


def _keep_the_yes(product: products.Product) -> None:
    """Every claim counts as the buyer's yes, so a start docks the product with no record of it. A claim never
    changes the buyer's switch, though: a product turned off stays off until the buyer turns it on in the menu, so a claim
    takes no off away and allow (by "claim") leaves one as it is. It keeps a yes of
    its own when it can (allow, by "claim", with the ledger's line first), which a claim run where no KeyRing is docked
    can't write: that claim stands all the same. The log names the code and nothing else."""
    for step, work in (("kept no standing yes", lambda: docked.allow(product.plugin, "claim")),):
        try:
            work()
        except Exception as error:  # the claim is done: neither is worth failing it for
            say = log.info if getattr(error, "code", None) == "no_ledger" else log.warning  # as on the command line
            say("The claim of %s %s: %s", product.plugin, step, _kind(error))


def _go_on(steps: Steps, step: str) -> None:
    """Stop the claim before ``step`` once its page has gone: no page is left to show what the step does."""
    if steps.stopped:
        raise _Abandoned(step)


def _kind(error: BaseException) -> str:
    """``error`` as the log may name it: its type, and its code where it has one, never its message."""
    for name in ("code", "reason", "errno"):
        value = getattr(error, name, None)
        if _is_code(value):
            return f"{type(error).__name__} {value}"
    return type(error).__name__


def _is_code(value) -> bool:
    """Is ``value`` a status number or a code such as "write_failed", which the log may hold, unlike a message?"""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, str) and bool(_CODE.fullmatch(value)))


# --- The email on file, as the page shows and updates it ------------------------------------------------------------

def email_status() -> dict:
    """The page's status hook for the email on file: cfmcp_email_on_file.status(), which gives the masked form only."""
    return email_on_file.status()


def update_email(email: str, confirm: bool) -> dict:
    """The page's update hook: keep ``email`` as the email on file, and answer {"state", "masked"} for the page.

    An email that isn't one is wrong_email. Unless ``confirm``, an email that looks like none of the masked emails of
    the licences claimed here is email_check, with the masked email of the one claimed last. With no licence claimed
    there is nothing to check it against, so it is kept, and the first download checks it. A store that can't keep it
    is not_saved, and any other failure server_error.
    """
    try:
        email = email_on_file.normalise_email(email)
    except ValueError:
        return {"state": "wrong_email"}
    try:
        masks = [mask for mask in _licence_masks() if _is_mask(mask)]
        if masks and not confirm and not any(email_on_file.looks_like(email, mask) for mask in masks):
            return {"state": "email_check", "masked": masks[-1]}
        return {"state": "saved", "masked": email_on_file.save_email(email)}
    except email_on_file.EmailStoreUnavailable:
        return {"state": "not_saved"}
    except Exception as error:
        log.warning("The email on file wasn't updated: %s", _kind(error))
        return {"state": "server_error"}


def _licence_masks() -> list:
    """The masked email of each licence claimed here, in the order identity.json keeps them, which is the order they
    were claimed in."""
    return [entry.get("email_masked") for entry in identity.load_all_identities(write_back=False).values()
            if isinstance(entry, dict)]


# --- The products the page lists ------------------------------------------------------------------------------------

def owned_products(found: list) -> list:
    """``found``, a products list as the page gets it, cut to what the buyer has: the KeyRing, anything installed on
    this computer (source "user"), and each product a licence claimed here is for. The gateway carries copies of the
    paid products, and a copy the buyer hasn't bought isn't theirs. Claims that can't be read count as none: the list
    then holds the KeyRing and what is installed."""
    claimed = identity.claimed_plugins(report=_claims_unreadable) or set()
    return [item for item in found if isinstance(item, dict)
            and (item.get("name") == _KEYRING or item.get("source") == "user" or item.get("name") in claimed)]


def mark_owned(found: list) -> list:
    """``found``, a products list as the page gets it, with each product marked: every entry that is a dict, in its
    order, as a new dict with "owned" True when owned_products keeps it and False when it doesn't. An entry that
    isn't a dict is left out, as owned_products leaves it out. The page lists them all and greys out the unowned."""
    kept = {id(item) for item in owned_products(found)}  # owned_products keeps the entries themselves, not copies
    return [{**item, "owned": id(item) in kept} for item in found if isinstance(item, dict)]


def _claims_unreadable(error: BaseException) -> None:
    log.warning("The claimed licences couldn't be read: %s", _kind(error))
