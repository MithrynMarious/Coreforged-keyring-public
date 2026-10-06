"""Where the keyring plugin's state lives (KEYRING-220 S-65 r4).

The server and the binding CLI must read and write the same manifest. A
consolidated install keeps its state in ~/.coreforged/keyring (consolidate.py
writes there); a bare plugin install keeps it beside the code. The user keyring
dir's copy wins when it exists. Both callers resolve through this one function,
so they cannot drift apart again — before, the CLI always edited the plugin-dir
manifest, which a consolidated server never read.
"""
from __future__ import annotations

import json
import os


def user_keyring_dir() -> str:
    """~/.coreforged/keyring, resolved when called (so a moved HOME is honoured)."""
    return os.path.join(os.path.expanduser("~"), ".coreforged", "keyring")


# The two files the package ships as templates carry the product prefix (EPIC-UPGRADEPATH-265 S-14),
# and the copies a buyer keeps (in ~/.coreforged/keyring/, or beside the code in a bare install) keep
# their names, so a rollback finds them and an install upgraded in place keeps its manifest and
# grants. Callers name a file as the buyer's machine does; only the template is looked up by its
# packaged name.
PACKAGED = {
    "secret_manifest.json": "cfkr_secret_manifest.json",
    "permissions.json": "cfkr_permissions.json",
}


def resolve_path(filename: str, plugin_dir: str) -> str:
    """The user keyring dir's copy of ``filename`` if it exists, else the copy in
    ``plugin_dir`` (the calling module's own directory) under the buyer's name, else the
    package's template under its packaged name. A file the package doesn't ship (the store,
    caller_aliases.json) has the same name everywhere."""
    user = os.path.join(user_keyring_dir(), filename)
    if os.path.exists(user):
        return user
    beside = os.path.join(plugin_dir, filename)
    if os.path.exists(beside):
        return beside
    return os.path.join(plugin_dir, PACKAGED.get(filename, filename))


def principal_for(name: str | None, aliases_path: str) -> str:
    """Map a launch name (or a claimed inbox/DID) to a permissions principal through the
    alias map at ``aliases_path``, case-insensitively. An unlisted name passes through
    unchanged. The server and the intake command both resolve callers here (S-44), so a
    grant lands on the principal the server checks."""
    if not name:
        return ""
    aliases = {}
    if os.path.exists(aliases_path):
        with open(aliases_path, encoding="utf-8") as f:
            aliases = json.load(f).get("aliases", {})
    if isinstance(aliases, dict):
        for k, v in aliases.items():
            if isinstance(k, str) and k.lower() == name.lower():
                return v
    return name
