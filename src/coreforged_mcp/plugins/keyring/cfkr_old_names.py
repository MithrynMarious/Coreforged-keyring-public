"""The names KeyRing files had before they took the cfkr_ prefix, and how those names keep resolving
(EPIC-UPGRADEPATH-265 S-14, DEC-004).

Every file in the KeyRing starts with cfkr_, so none is mistaken for a client's file or for another
plugin's that shares its basename. Code written against the old names keeps working (Invariant 2),
and no file with an old name stays on disk. The shipped DAM 0.1.0 to 0.1.4 and Paid Media 0.1.0
zips reach a KeyRing module three ways, and each is kept:

1. By package path. `python -m coreforged_mcp.plugins.keyring.intake` is the command DAM 0.1.2 and
   0.1.3 print, and the README, the guides and the changelog show it and the hostbind_cli form.
   RENAMED maps each old dotted name to the module that replaced it, and install() adds a finder
   that answers for them: an old name is the renamed module itself, not a second copy of it. (As for
   any module, runpy runs an old name only in a process that hasn't imported it yet, as `python -m`
   does; a process that has imported the old name already holds the renamed module under it.)
2. By bare name, off the KeyRing's own folder on sys.path. DAM 0.1.0 to 0.1.4 read the store with
   `from crypto import decrypt_store, migrate_to_encrypted` (server.py, and ingest.py from 0.1.1).
   Nothing else in the six zips imports a KeyRing module by a bare name. register_bare_names() puts
   that one name back in sys.modules, as the renamed module. The gateway asks for it just before it
   docks such a copy (cfkr_server.keep_old_names), so the shared module namespace holds no KeyRing
   name unless a copy that uses it is in the loadout being docked: an installed copy that isn't
   docked gets nothing.
3. Through the module the gateway registers, sys.modules["_coreforged_plugin_keyring"], which Paid
   Media 0.1.0 reads (keyring_list_available, MANIFEST_PATH, PERMISSIONS_PATH, SECRETS_PATH,
   _resolve_path and _principal_for). The gateway docks cfkr_server under that name, as it docked
   server, so this route needs no alias.

Files on a buyer's machine keep their names, in ~/.coreforged/keyring/ (cfkr_keyring_paths).
"""
from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import logging
import os
import sys

log = logging.getLogger("keyring.old_names")

# Each KeyRing module's old name, below the plugin's package, and the name that replaced it. The
# packages adapters and cli_adapters, their __init__ files and plugin.json kept their names. Only a name
# that existed at 414a86a, the layout S-14 renamed from, or that a shipped zip reaches: an alias for a name
# that never existed is a way in nobody asked for (tests/test_up265_s14_cfkr_prefix.py holds the table to it).
RENAMED = {
    "agent_identity": "cfkr_agent_identity",
    "allowlist": "cfkr_allowlist",
    "cli_bridge": "cfkr_cli_bridge",
    "cli_policy": "cfkr_cli_policy",
    "crypto": "cfkr_crypto",
    "declarations": "cfkr_declarations",
    "hostbind_cli": "cfkr_hostbind_cli",
    "intake": "cfkr_intake",
    "keyring_paths": "cfkr_keyring_paths",
    "notes": "cfkr_notes",
    "oauth_loopback": "cfkr_oauth_loopback",
    "safe_http": "cfkr_safe_http",
    "server": "cfkr_server",
    "adapters.google_ads": "adapters.cfkr_google_ads",
    "adapters.google_analytics": "adapters.cfkr_google_analytics",
    "cli_adapters.cloudsql": "cli_adapters.cfkr_cloudsql",
}

# The old names a pre-contract copy imports bare (2 above), and what each became.
BARE = {"crypto": "cfkr_crypto"}


class _Alias(importlib.abc.Loader):
    """Loads an old dotted name as the module that replaced it."""

    def __init__(self, new: str, path: str):
        self._new = new
        self._path = path

    def _source_loader(self) -> importlib.machinery.SourceFileLoader:
        return importlib.machinery.SourceFileLoader(self._new, self._path)

    def create_module(self, spec):
        return None

    def exec_module(self, module) -> None:
        # The import system returns what sits under the old name once this returns, so the renamed
        # module itself goes there: one module under two names.
        sys.modules[module.__spec__.name] = importlib.import_module(self._new)

    def get_filename(self, fullname: str) -> str:
        return self._path

    def get_code(self, fullname: str):
        # `python -m <old name>` runs the renamed file as __main__.
        return self._source_loader().get_code(self._new)

    def get_source(self, fullname: str):
        return self._source_loader().get_source(self._new)

    def is_package(self, fullname: str) -> bool:
        return False


class _Finder(importlib.abc.MetaPathFinder):
    """Answers for the old dotted names under one package, and for nothing else."""

    def __init__(self, package: str, folder: str):
        self.old_names_of = package
        self._head = package + "."
        self._folder = folder

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(self._head):
            return None
        new = RENAMED.get(fullname[len(self._head):])
        if new is None:
            return None
        file = os.path.join(self._folder, *new.split(".")) + ".py"
        return importlib.machinery.ModuleSpec(fullname, _Alias(self._head + new, file), origin=file)


def install(package: str, folder: str | None = None) -> None:
    """Make the old dotted names under ``package`` resolve to the renamed modules. The finder goes
    last on sys.meta_path, so it is asked only about a name nothing else found. Safe to call again."""
    if any(getattr(f, "old_names_of", None) == package for f in sys.meta_path):
        return
    sys.meta_path.append(_Finder(package, folder or os.path.dirname(os.path.abspath(__file__))))


def register_bare_names(modules=None) -> tuple[str, ...]:
    """Put each BARE old name in ``modules`` (sys.modules) as the renamed module. The gateway asks for
    this just before it docks a pre-contract DAM copy, and at no other time (cfkr_server.keep_old_names).
    Returns the names it registered. A name another module already holds is left alone, and said so."""
    modules = sys.modules if modules is None else modules
    registered = []
    for old, new in BARE.items():
        target = modules.get(new)
        if target is None:
            continue
        if modules.setdefault(old, target) is target:
            registered.append(old)
        else:
            log.warning("the copy of Digital Analytics Manager being docked imports %r by that name, which "
                        "another module already holds, so that copy cannot reach the KeyRing's %s", old, new)
    return tuple(registered)


def taken_bare_names(modules=None) -> tuple[str, ...]:
    """The BARE old names that another module holds in ``modules`` (sys.modules): a pre-contract copy that
    imports one gets that module, never the renamed one, and reads its keys as missing. The gateway asks
    after register_bare_names so that the copy's coreforged_status entry can say so, not only the log."""
    modules = sys.modules if modules is None else modules
    return tuple(old for old, new in BARE.items()
                 if modules.get(new) is not None and old in modules and modules[old] is not modules[new])
