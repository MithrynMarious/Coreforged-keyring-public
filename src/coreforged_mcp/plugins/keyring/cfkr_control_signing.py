"""Sign the KeyRing's own control files, so an edit on disk can't redirect a key.

The grants (``permissions.json``), host bindings (``secret_manifest.json``), the caller map
(``caller_aliases.json``) and the CLI adapters (``cli_adapters/*.json``) are plain JSON the KeyRing
re-reads on every call. An edit to any of them -- by a prompt-injected agent's own shell, say --
could send any key to any host and be logged as a normal checkout. This module keys an
HMAC-SHA256 over each control file's exact bytes with a second secret kept in the OS keystore
(its own account, with the file fallback where no keystore exists, as the master key does), and refuses any
control file whose HMAC does not match.

Only an interactive command at a real terminal (``stdin_is_terminal``) may re-sign these files; an
agent's shell cannot. The first run after the upgrade signs the files as they are and reports them;
after that every edit is refused until a person re-signs at a terminal.

No lockout (the hard rule): the one automatic signing is the very first run, when neither the
signing key nor the signature registry exists yet. In every other state a missing or mismatched
signature is refused with the one command that re-signs it -- never re-signed silently. The states:

    registry   key      what a read does
    --------   ----     ----------------------------------------------------------------
    absent     absent   not adopted yet -> read unsigned (fresh install / pre-adoption)
    present    present  steady state -> verify each file; a mismatch or a missing entry is refused
    present    absent   the key was lost -> refuse, name the re-sign command (it re-mints and re-signs)
    absent     present  the registry was removed -> refuse, name the re-sign command

Forcing a re-adoption of tampered files therefore means removing BOTH the registry and the key; on
a machine with an OS keystore the key is not a file a reader of ~/.coreforged can reach. Where no
keystore exists the key is a file beside the store, the same residual accepted for the master
key, and the re-sign command is still terminal-only, so an agent's shell cannot bless an edit.

The registry is checked too. Its envelope carries an HMAC (``mac``) over its signatures, made with the same key, so a
signature taken out of it, a registry emptied or swapped for another, or one whose mac was taken off, is refused as a
changed control file (``control_sigs.json``) whether or not the file the line belonged to is on disk. That matters for a
file whose absence is allowed: the list of removed keys must not read as a ring that never lost a key because its line
was dropped. A registry from before the mac is read as it was until the first time the KeyRing writes one; that write
adds the mac and, where there is an OS keystore, a seal there (``SEAL_ACCOUNT``). From then on a registry with no mac is
refused, because no edit of a file takes the seal out of the keystore. With no keystore there is no seal, the same
residual as the key itself.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import logging
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from cfkr_keystore import get_master_key_store, KeyStoreError  # noqa: E402  (the OS keystore)
from cfkr_keyring_paths import user_keyring_dir  # noqa: E402

log = logging.getLogger("keyring.control_signing")

# The signing key is a second secret beside the master key: the same keystore service, its own
# account, so it never collides with the master key and a self-check's throwaway namespace (set via
# COREFORGED_KEYSTORE_SERVICE) covers it too. Overridable for a test that wants its own account.
SIGN_KEY_ACCOUNT = os.environ.get("COREFORGED_CONTROL_SIGN_ACCOUNT") or "control_sign_key"

_SIGN_KEY_FILENAME = ".control_sign_key"       # the file fallback, beside the .master_key
_REGISTRY_FILENAME = "control_sigs.json"
_REGISTRY_MARKER = "__coreforged_control_sigs__"
_REGISTRY_VERSION = 1

# The registry's own seal: an HMAC in its envelope, and, on a machine with an OS keystore, a marker kept there once the
# KeyRing has written a registry with the mac. A registry whose mac was taken off is told from one that never had it (a
# registry from before the mac) by that marker, which no edit of a file can remove.
SEAL_ACCOUNT = "control_sigs_seal"
_MAC_DOMAIN = b"coreforged control registry mac 1\n"

# The one command that (re-)signs the control files, at a real terminal.
RESIGN_COMMAND = "coreforged-mcp keyring sign-control"

# The control files the server resolves and re-reads on every call. Adapters (cli_adapters/*.json)
# are added to the target list at runtime because there is a file per service.
CONTROL_NAMES = ("permissions.json", "secret_manifest.json", "caller_aliases.json", "callers.json", "held_names.json")

# Control files kept outside the KeyRing's folder, signed with the same key: the gateway registers each one it keeps
# (identity -> a function giving its path), so the KeyRing's own code never names them.
_REGISTERED: dict = {}


def register_target(identity: str, path_of, *, adopt: bool = True) -> None:
    """Sign the file at ``path_of()`` as ``identity``, with the control files: adopted on the first run, re-signed by
    sign-control, and checked by verify. Registered after this process's first run had already adopted the rest, a
    file that is there and not yet signed is adopted now, as part of that same first run. With ``adopt`` False, only
    the file's own writer signs it (record_write): the first run never adopts it as it is, so a file planted before
    then is never signed by it."""
    _REGISTERED[identity] = path_of
    (_WRITER_ONLY.discard if adopt else _WRITER_ONLY.add)(identity)
    if not adopt:  # and a re-sign keeps its signature only while it verifies, never signing it as it stands
        _KEPT[identity] = path_of
    if not adopt or not _ADOPTED_IN_THIS_PROCESS:
        return
    with contextlib.suppress(Exception):
        path, registry, key = path_of(), _load_registry(), signing_key(create=False)
        if os.path.isfile(path) and registry is not None and key is not None and identity not in registry["sigs"]:
            _record(registry, identity, _hmac(key, _read_bytes(path)), template=False)
            log.info("first run: signed %s", identity)


_ADOPTED_IN_THIS_PROCESS = False
_WRITER_ONLY: set = set()  # registered identities that only their own writer signs (register_target's adopt)


def adopted() -> bool:
    """Whether the control files have been signed here (a signing key or a registry exists)."""
    return signing_key(create=False) is not None or _load_registry() is not None


# Files kept outside the KeyRing's folder that only their own writer signs, by identity (keep_on_resign): a re-sign
# never signs one as it stands, and keeps its signature only while the file's bytes still verify against it.
_KEPT: dict = {}


def keep_on_resign(identity: str, path_of) -> None:
    """Keep ``identity``'s signature through a re-sign while the file at ``path_of()`` still verifies against it, and
    drop it once the file is edited or gone, or the signing key is new. A re-sign never signs that file as it stands,
    so only its own writer signs it."""
    _KEPT[identity] = path_of

# The package's own templates (cfkr_keyring_paths.PACKAGED) by identity, with the SHA-256 of the bytes this
# package ships, line endings read as LF so a CRLF checkout builds the same. An upgrade replaces a template;
# when its bytes equal what this package ships, the KeyRing re-signs it, and any other change stays refused.
# A test holds these to the files beside this module.
SHIPPED_DEFAULTS = {
    "permissions.json": ("cfkr_permissions.json",
                         "bcd050e02ceb94ef0a6359387770ded3c529837c8f157cb584eb85552676bb17"),
    "secret_manifest.json": ("cfkr_secret_manifest.json",
                             "a669c387cfe81880503dd91a62c05df25b3c458e7d10fcd1d152cc9d17fdd3d6"),
}


class ControlFileRefused(Exception):
    """A control file's signature did not match, or the signing key is missing, so the KeyRing
    refuses to act on bytes a person did not sign. The message names the file and the one command
    that re-signs it (:data:`RESIGN_COMMAND`); it never names a key or a value."""


# --- locations (all under the keyring state dir, which follows HOME) -------------------------------

def _state_dir() -> str:
    return user_keyring_dir()


def _registry_path() -> str:
    return os.path.join(_state_dir(), _REGISTRY_FILENAME)


def _sign_key_file() -> str:
    return os.path.join(_state_dir(), _SIGN_KEY_FILENAME)


# --- the signing key: the keystore, with the file fallback --------------------------------------

def _new_sign_key() -> bytes:
    """A fresh 32-byte key, URL-safe-base64 like the master key, so it is plain ASCII on disk."""
    return base64.urlsafe_b64encode(os.urandom(32))


def _owner_only(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def _read_sign_key_file() -> bytes | None:
    path = _sign_key_file()
    if not os.path.exists(path):
        return None
    try:
        with open(path, "rb") as f:
            data = f.read().strip()
        return data or None
    except OSError:
        return None


def _write_sign_key_file(key: bytes) -> None:
    path = _sign_key_file()
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(path, "wb", opener=_owner_only) as f:
        f.write(key)


def _remove_sign_key_file() -> None:
    with contextlib.suppress(OSError):
        os.remove(_sign_key_file())


def signing_key(*, create: bool) -> bytes | None:
    """The HMAC signing key, from the OS keystore when there is one, else the file fallback.

    ``create`` mints and persists one when none exists (adoption and re-signing); without it, the
    key is read only, so a verifier can tell "not adopted" (``None``) from a present key. A key left
    in the file by a run before a keystore was reachable is migrated into the keystore, like the
    master key. A keystore that refuses the write keeps the key in the file, so the key always
    persists somewhere and a buyer is never locked out.
    """
    try:
        store = get_master_key_store()
    except Exception:  # a keystore probe should never take the KeyRing down
        store = None

    if store is None:
        key = _read_sign_key_file()
        if key is not None or not create:
            return key
        key = _new_sign_key()
        _write_sign_key_file(key)
        return key

    try:
        key = store.get(SIGN_KEY_ACCOUNT)
    except KeyStoreError:
        key = None  # present but unreadable -> fall through; never destroy the one copy
    if key is not None:
        return key

    legacy = _read_sign_key_file()
    if legacy is not None:
        with contextlib.suppress(KeyStoreError):
            store.set(SIGN_KEY_ACCOUNT, legacy)
            if store.get(SIGN_KEY_ACCOUNT) == legacy:
                _remove_sign_key_file()
        return legacy

    if not create:
        return None

    key = _new_sign_key()
    try:
        store.set(SIGN_KEY_ACCOUNT, key)
        if store.get(SIGN_KEY_ACCOUNT) == key:
            return key
        log.warning("the OS keystore did not return the new control-signing key; keeping it in a file")
    except KeyStoreError as e:
        log.warning("the control-signing key could not be written to the OS keystore (%s); keeping it in a file",
                    type(e).__name__)
    _write_sign_key_file(key)
    return key


# --- the HMAC and the registry ---------------------------------------------------------------------

def _hmac(key: bytes, data: bytes) -> str:
    return hmac.new(key, data, hashlib.sha256).hexdigest()


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _registry_mac(key: bytes, data: dict) -> str:
    """The HMAC over the registry's version, signatures and defaults, as they read back from the file."""
    body = json.dumps({"v": data.get("v"), "sigs": data.get("sigs"), "defaults": data.get("defaults")},
                      sort_keys=True, separators=(",", ":"))
    return hmac.new(key, _MAC_DOMAIN + body.encode("utf-8"), hashlib.sha256).hexdigest()


def _sealed() -> bool:
    """Whether this machine's OS keystore holds the registry's seal: a registry has been written here with its mac. A
    keystore that can't be asked counts as sealed. With no keystore there is no seal to keep out of a file's reach, so
    it is never sealed."""
    try:
        store = get_master_key_store()
    except Exception:  # a keystore probe should never take the KeyRing down
        return False
    if store is None:
        return False
    try:
        return store.get(SEAL_ACCOUNT) is not None
    except KeyStoreError:
        return True


def _seal() -> None:
    """Put the seal in the OS keystore once a registry with its mac has been written. A keystore that refuses leaves the
    registry with its mac and no seal, which is how it was before."""
    try:
        store = get_master_key_store()
    except Exception:
        return
    if store is None:
        return
    with contextlib.suppress(KeyStoreError):
        if store.get(SEAL_ACCOUNT) is None:
            store.set(SEAL_ACCOUNT, b"1")


def _registry_holds(data: dict) -> bool:
    """Whether the registry's envelope passes its own check. With a mac, the mac must match (a missing key is the
    missing-key refusal, not this one). With none, only where no seal was set: a registry from before the mac."""
    mac = data.get("mac")
    if mac is None:
        return not _sealed()
    key = signing_key(create=False)
    return key is None or (isinstance(mac, str) and hmac.compare_digest(mac, _registry_mac(key, data)))


def _tampered_registry() -> dict:
    """A registry that fails its check reads as one with no signatures, and says so (``tampered``)."""
    return {"sigs": {}, "defaults": set(), "tampered": True}


def _load_registry() -> dict | None:
    """The signature registry, or ``None`` when there is none. A registry that is present but unreadable, the wrong
    shape, or failing its own check (:func:`_registry_holds`) is treated as present-and-broken (no ``sigs``, and
    ``tampered`` set), so every file fails to verify and is refused -- never as absent, which would read unsigned."""
    path = _registry_path()
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return _tampered_registry()
    if not isinstance(data, dict) or not data.get(_REGISTRY_MARKER) or not _registry_holds(data):
        return _tampered_registry()
    sigs, defaults = data.get("sigs"), data.get("defaults")
    # "defaults": the identities whose signature is over the package's template, not a buyer's copy.
    return {"sigs": sigs if isinstance(sigs, dict) else {},
            "defaults": {d for d in defaults if isinstance(d, str)} if isinstance(defaults, list) else set()}


def _write_registry(sigs: dict, defaults=()) -> None:
    path = _registry_path()
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    envelope = {_REGISTRY_MARKER: True, "v": _REGISTRY_VERSION, "sigs": sigs, "defaults": sorted(defaults)}
    key = signing_key(create=False)
    if key is not None:  # signed with the files' key; with no key it is written as it was, and read as refused
        envelope["mac"] = _registry_mac(key, envelope)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", opener=_owner_only) as f:
        f.write(json.dumps(envelope, indent=2))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    if key is not None:
        _seal()  # after the file landed: a seal with no registry carrying the mac would refuse the ring


# --- verification (on the read path) ---------------------------------------------------------------

def _missing_key_message() -> str:
    return ("the KeyRing's control files are signed, but the signing key is missing, so they can't "
            f"be checked and are refused. Re-sign them at a terminal: {RESIGN_COMMAND}")


def _missing_registry_message() -> str:
    return ("the KeyRing's control-file signatures are missing, so the files are refused. Re-sign "
            f"them at a terminal: {RESIGN_COMMAND}")


def _unsigned_file_message(identity: str) -> str:
    return (f"'{identity}' is not signed, so the KeyRing refuses to use it. Re-sign the control "
            f"files at a terminal: {RESIGN_COMMAND}")


def _tampered_message(identity: str) -> str:
    return (f"'{identity}' has changed since it was signed, so the KeyRing refuses to use it. If you "
            f"meant to change it, re-sign it at a terminal: {RESIGN_COMMAND}")


def _registry_changed_message() -> str:
    return ("the file that holds the KeyRing's control-file signatures (control_sigs.json) has changed since it was "
            "signed, so the KeyRing refuses all its control files. Re-signing accepts them as they are now, and if the "
            "list of removed keys is gone, it starts again, empty, so any key removed earlier can then be added back "
            "without the KeyRing asking you. If you didn't change it, close your AI apps first. Then run this yourself "
            f"at a terminal:\n    {RESIGN_COMMAND}")


def require_whole() -> dict | None:
    """Refuse (:class:`ControlFileRefused`) when the KeyRing's signing is set up but its registry or its key is gone, or
    the registry fails its own check. :func:`verify` leaves a file that is not on disk to its caller; this is for a file
    whose absence is allowed and grants more than the file would (the list of removed keys, the caller files), which may
    read as absent only while the signatures that would name it are whole. Returns the registry that holds, so the
    caller can ask what it names; ``None`` before adoption, when there is nothing to ask."""
    registry, key = _load_registry(), signing_key(create=False)
    if registry is not None and registry.get("tampered"):
        raise ControlFileRefused(_registry_changed_message())
    if registry is None and key is None:
        return None  # not adopted yet
    if key is None:
        raise ControlFileRefused(_missing_key_message())
    if registry is None:
        raise ControlFileRefused(_missing_registry_message())
    return registry


def require_present(path: str, identity: str) -> None:
    """Refuse (:class:`ControlFileRefused`) a control file that is gone but was signed. A file the KeyRing never wrote
    may be absent, and its reader starts as it always did; one the registry names, or one the signatures can't speak
    for (the registry or the key is gone), may not read as absent, because deleting it would then act like a change a
    person made at a terminal. Nothing when the file is on disk (:func:`verify` checks that), before adoption, or when
    the signatures are whole and don't name it. The way back is the same re-sign, which signs what is there."""
    if os.path.exists(path):
        return
    registry = require_whole()
    if registry is not None and identity in registry["sigs"]:
        raise ControlFileRefused(_tampered_message(identity))


def verify(path: str, identity: str) -> None:
    """Refuse (:class:`ControlFileRefused`) when the control file at ``path`` is not validly signed.

    A no-op in the pre-adoption state -- no signing key AND no registry -- so a fresh install and the
    whole existing behaviour read unsigned exactly as before. Once either the key or the registry
    exists, every control file must verify. A file that is not on disk has nothing to redirect, so
    its absence is left to the caller, unless the registry itself is refused.
    """
    registry = _load_registry()
    if registry is not None and registry.get("tampered"):
        # The list of signatures fails its check, so nothing in it counts -- and a file that is not on disk is no
        # exception: an absence that is allowed (the list of removed keys) must not read as new because its line is gone.
        raise ControlFileRefused(_registry_changed_message())
    if not os.path.exists(path):
        return
    key = signing_key(create=False)
    if registry is None and key is None:
        return  # not adopted yet; legacy unsigned read
    if key is None:
        raise ControlFileRefused(_missing_key_message())
    if registry is None:
        raise ControlFileRefused(_missing_registry_message())
    data = _read_bytes(path)
    have = _hmac(key, data)
    want = registry["sigs"].get(identity)
    if want is not None and hmac.compare_digest(str(want), have):
        return
    if _shipped_default(path, identity, data):
        # The package's own template, byte for byte what this package ships: an upgrade replaced it.
        # Re-sign it, unless the signature is a buyer's own copy's (a server started before that copy
        # existed still reads the template), which re-signing here would refuse on the next start.
        if want is None or identity in registry["defaults"]:
            _record(registry, identity, have, template=True)
            log.info("re-signed the package's new default %s", identity)
        return
    if want is None:
        raise ControlFileRefused(_unsigned_file_message(identity))
    raise ControlFileRefused(_tampered_message(identity))


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _is_template(path: str, identity: str) -> bool:
    entry = SHIPPED_DEFAULTS.get(identity)
    return bool(entry) and _same_path(path, os.path.join(_HERE, entry[0]))


def _shipped_default(path: str, identity: str, data: bytes) -> bool:
    """True when ``path`` is the package's template for ``identity`` and holds exactly the bytes it ships."""
    return (_is_template(path, identity)
            and hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest() == SHIPPED_DEFAULTS[identity][1])


def _record(registry: dict, identity: str, sig: str, *, template: bool) -> None:
    if registry.get("tampered"):  # a writer never rebuilds, and so never blesses, a registry that fails its check
        raise ControlFileRefused(_registry_changed_message())
    sigs = dict(registry["sigs"])
    sigs[identity] = sig
    defaults = set(registry["defaults"])
    (defaults.add if template else defaults.discard)(identity)
    _write_registry(sigs, defaults)


# --- the target list, adoption and re-signing ------------------------------------------------------

def default_targets() -> list[tuple[str, str]]:
    """``(identity, absolute path)`` for every control file that currently exists: the three JSON
    files the server resolves, plus one per adapter JSON under the user adapter directory."""
    from cfkr_keyring_paths import resolve_path  # local: keep import order simple
    targets: list[tuple[str, str]] = []
    for name in CONTROL_NAMES:
        path = resolve_path(name, _HERE)
        if os.path.exists(path):
            targets.append((name, path))
    try:
        import cli_adapters
        adir = cli_adapters.user_adapter_dir()
    except Exception:
        adir = None
    if adir and os.path.isdir(adir):
        for entry in sorted(os.listdir(adir)):
            full = os.path.join(adir, entry)
            if entry.endswith(".json") and os.path.isfile(full):
                targets.append((f"cli_adapters/{entry}", full))
    for identity, path_of in _REGISTERED.items():
        with contextlib.suppress(Exception):
            if os.path.isfile(path_of()):
                targets.append((identity, path_of()))
    return targets


def _sign(targets: list[tuple[str, str]]) -> list[str]:
    key = signing_key(create=True)
    if key is None:  # pragma: no cover - signing_key(create=True) always returns a key or writes a file
        raise ControlFileRefused("the KeyRing could not obtain a control-signing key, so nothing was signed.")
    sigs: dict[str, str] = {}
    defaults = set()
    for identity, path in targets:
        if identity not in _KEPT and os.path.exists(path):
            sigs[identity] = _hmac(key, _read_bytes(path))
            if _is_template(path, identity):
                defaults.add(identity)
    signed = sorted(sigs)
    sigs.update(_still_verified(key))
    _write_registry(sigs, defaults)
    return signed


def _still_verified(key: bytes) -> dict[str, str]:
    """The kept files' signatures (keep_on_resign) that the registry holds now and that each file's bytes still verify
    against with ``key``. An edited or missing file's signature is dropped, and so is every one when the key is new,
    so an entry is never carried forward unchecked."""
    registry, kept = _load_registry(), {}
    for identity, path_of in _KEPT.items():
        want = registry["sigs"].get(identity) if registry is not None else None
        with contextlib.suppress(Exception):
            if want is not None and hmac.compare_digest(str(want), _hmac(key, _read_bytes(path_of()))):
                kept[identity] = want
    return kept


def adopt_if_fresh(targets: list[tuple[str, str]] | None = None) -> list[str] | None:
    """The first-run adoption: only when neither the signing key nor the registry exists
    yet, sign every control file that is present, as it is, and return the list signed. In any other
    state return ``None`` and leave the files to :func:`verify`, so a removed registry or a lost key
    is refused, never silently re-adopted."""
    if signing_key(create=False) is not None or _load_registry() is not None:
        return None
    global _ADOPTED_IN_THIS_PROCESS
    signed = _sign([target for target in default_targets() if target[0] not in _WRITER_ONLY]
                   if targets is None else targets)
    _ADOPTED_IN_THIS_PROCESS = targets is None
    log.info("first run: signed %d KeyRing control file(s)", len(signed))
    return signed


def resign(targets: list[tuple[str, str]] | None = None, *, require_terminal: bool = True,
           is_terminal=None) -> list[str]:
    """(Re-)sign every control file that is present -- the one way to bless an edit and the way back
    from a refusal. At a real terminal only: an agent's shell cannot run it. ``is_terminal`` is the
    terminal test (defaults to the CLI's :func:`stdin_is_terminal`), a seam for tests."""
    if require_terminal:
        if is_terminal is None:
            from coreforged_mcp.cfmcp_cli import stdin_is_terminal as is_terminal
        if not is_terminal():
            raise ControlFileRefused(
                "re-signing the KeyRing's control files needs a person at a real terminal, and stdin "
                "here is not one (a pipe, a file, NUL or an agent shell). Open PowerShell, cmd or "
                "macOS Terminal yourself and run the same command there. Nothing was signed.")
    return _sign(default_targets() if targets is None else targets)


# --- the KeyRing's own writers ----------------------------------------------------------------------
# intake, hostbind bind and remove are terminal-gated, so a write of theirs is a person's change: it is signed
# as it lands and reads back fine. Before it writes, the file it read (and the one it replaces) must verify,
# so a writer can never bless an edit made on disk.

def identity_for(path: str) -> str | None:
    """The signed-control identity of the file at ``path``, or None for any other file."""
    name = os.path.basename(path)
    try:
        import cli_adapters
        if name.endswith(".json") and _same_path(os.path.dirname(os.path.abspath(path)),
                                                 cli_adapters.user_adapter_dir()):
            return f"cli_adapters/{name}"
    except ImportError:
        pass
    for identity, path_of in _REGISTERED.items():
        with contextlib.suppress(Exception):
            if _same_path(path, path_of()):
                return identity
    for identity in CONTROL_NAMES:
        if name in (identity, SHIPPED_DEFAULTS.get(identity, ("",))[0]):
            return identity
    return None


def check_before_write(path: str) -> None:
    """Refuse (:class:`ControlFileRefused`) a write over a control file, or from the copy the KeyRing reads,
    that does not verify. A no-op for any other file and before adoption."""
    identity = identity_for(path)
    if identity is None:
        return
    verify(path, identity)
    if identity in CONTROL_NAMES:
        from cfkr_keyring_paths import resolve_path
        source = resolve_path(identity, _HERE)
        if not _same_path(source, path):
            verify(source, identity)


def retire(identity: str) -> bool:
    """Take ``identity``'s signature out of the registry, so no copy of its file signed before verifies again: what a
    writer does when it meets its file there but not verifying, or takes the file away. Returns whether there was one.
    With no registry nothing verifies, so there is nothing to retire; with no key it is taken out all the same, so a key
    put back can't make an old copy verify. Raises OSError when the registry can't be written."""
    registry = _load_registry()
    if registry is None or registry.get("tampered") or identity not in registry["sigs"]:
        return False  # a registry that fails its check verifies nothing, so there is nothing to retire (and it stays so)
    _write_registry({name: sig for name, sig in registry["sigs"].items() if name != identity},
                    set(registry["defaults"]) - {identity})
    return True


class ChangedWhileWritten(ControlFileRefused):
    """A writer's file changed on disk between its replace and its signing: what the writer wrote is signed, so nothing
    signed before verifies, and the file on disk, which isn't it, is refused."""


def record_write(path: str, data: bytes | None = None) -> None:
    """Sign the bytes a KeyRing writer just wrote. Nothing before adoption (the first run signs it), nor when
    the key or the registry is lost: that state is refused until sign-control mends it. A writer that gives ``data``,
    the bytes it wrote, gets those signed first, whatever is on disk, so nothing signed before verifies from now on;
    then a file on disk that isn't exactly them (another program swapped it in, put an old copy back, or took it away
    after the writer's replace) raises ControlFileRefused."""
    identity = identity_for(path)
    if identity is None or (data is None and not os.path.exists(path)):
        return
    registry = _load_registry()
    key = signing_key(create=False)
    if registry is None or key is None:
        return
    _record(registry, identity, _hmac(key, _read_bytes(path) if data is None else data),
            template=_is_template(path, identity))
    if data is not None:
        try:
            on_disk = _read_bytes(path)
        except OSError:
            on_disk = None
        if on_disk != data:
            raise ChangedWhileWritten(f"'{identity}' changed on disk while it was being written, so it wasn't signed "
                                      "and nothing in it counts. Look at it, put it right, and re-sign it at a "
                                      f"terminal: {RESIGN_COMMAND}")
