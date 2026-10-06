"""The KeyRing's one check on new keys (EPIC-UPGRADEPATH-265 S-01, DEC-005).

A copy of Digital Analytics Manager whose plugin.json doesn't require the KeyRing (DAM 0.1.0 to
0.1.4) opens the KeyRing's store itself and decrypts every key on it. The gateway still docks that
copy (DEC-001), but while one is installed the KeyRing takes no new key: keyring add, keyring oauth,
consolidate and the setup wizard's first key each ask intake_refusal() first and refuse with its
message, which names the free DAM upgrade. Nothing else is gated. Reading, listing and using the
keys already on the ring work as before, and so do the store's own reads and writes, which that
copy's code still calls.

"Installed" means a plugin.json on disk, found the way the gateway's discovery finds it, so the
gateway and a separate `coreforged-mcp keyring add` process give the same answer.
"""
from __future__ import annotations

import json
import os
import re

_DAM = "digital-analytics"
_PRODUCT = "Digital Analytics Manager"
# Only a coreforged.com page, and only a plain version, from a manifest reach the message.
_PAGE = re.compile(r"https://coreforged\.com/[A-Za-z0-9._~/-]*")
_VERSION = re.compile(r"[0-9]+(\.[0-9]+)*")
_BUNDLED = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the gateway's plugins/


def _installed():
    """(folder, manifest) for each plugin the gateway discovers: the bundled plugins, then
    ~/.coreforged/plugins, skipping folders whose names start with '_'."""
    for root in (_BUNDLED, os.path.join(os.path.expanduser("~"), ".coreforged", "plugins")):
        try:
            entries = sorted(os.listdir(root))
        except OSError:
            continue
        for entry in entries:
            if entry.startswith("_"):
                continue
            folder = os.path.join(root, entry)
            try:
                with open(os.path.join(folder, "plugin.json"), encoding="utf-8") as f:
                    manifest = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(manifest, dict):
                yield folder, manifest


def outdated_dam() -> tuple[str, dict] | None:
    """(folder, manifest) of an installed DAM copy whose plugin.json doesn't require the KeyRing,
    or None."""
    for folder, manifest in _installed():
        requires = manifest.get("requires")
        if manifest.get("name", os.path.basename(folder)) == _DAM and not (
                isinstance(requires, list) and "keyring" in requires):
            return folder, manifest
    return None


def intake_refusal() -> str | None:
    """Why the KeyRing takes no new key now, naming the free DAM upgrade; None when it takes them."""
    found = outdated_dam()
    if found is None:
        return None
    folder, manifest = found
    version = manifest.get("version")
    shown = f" ({version})" if isinstance(version, str) and _VERSION.fullmatch(version) else ""
    page = manifest.get("homepage")
    if not (isinstance(page, str) and _PAGE.fullmatch(page)):
        page = f"https://coreforged.com/products/{_DAM}"
    return (f"The KeyRing takes no new keys while an out-of-date copy of {_PRODUCT}{shown} is "
            f"installed at {folder}: that copy unlocks every key on the KeyRing itself. The current "
            f"version is a free download from {page}. Install it with coreforged-mcp install-plugin "
            "<the .zip>, restart Claude Code, then run this again. The keys already on the KeyRing "
            "keep working.")
