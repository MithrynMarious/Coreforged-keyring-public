"""Which copy of a plugin is used when the gateway carries one and the buyer has installed one
(EPIC-UPGRADEPATH-265 DEC-010).

A plugin the gateway ships (src/coreforged_mcp/plugins/<name>/) and a plugin the buyer installed with install-plugin
(~/.coreforged/plugins/<folder>/) can claim the same name in their plugin.json. Two doors have to pick one, docking
(cfmcp_gateway._discover_plugins) and `coreforged-mcp setup --plugin` (cfmcp_cli._run_plugin_setup), and both ask
choose_copy, so they can't disagree about it. The rule is the Magistrate's (DEC-010, 2026-10-06):

- The copy whose plugin.json version is higher is used. A newer zip beats an older bundled copy, and an older zip
  never beats a newer bundled one, so nothing downgrades by accident.
- With equal versions the installed copy is used, as docking always did.
- A version that can't be read counts as older than any version that can. A readable version is a plain dotted
  number such as 0.1.4, the only kind the gateway's notices show; anything else (missing, not text, "latest",
  "0.2.0-beta") can't be compared, so it loses to a copy that has one.
- The KeyRing is exempt. Only the KeyRing that ships with the gateway ever runs, so whatever sits in the buyer's
  folder under that name is never chosen, whatever its version says.

This module imports nothing of the gateway's: importing cfmcp_gateway.py docks every plugin, which `setup` must not do.
"""
import re

# The one plugin a plugin.json may require, and the one this module never lets an installed copy replace.
KEYRING = "keyring"

# A version the gateway can compare: digits and dots, as in the notice's display of it (cfmcp_gateway._PLAIN_VERSION).
# Text longer than any version is not one, so a plugin.json can't make the comparison turn a run of digits into a
# number past the limit Python puts on that.
_PLAIN_VERSION = re.compile(r"[0-9]+(\.[0-9]+)*")
_LONGEST_VERSION = 100


def version_key(manifest) -> tuple[int, ...] | None:
    """The version ``manifest`` declares, as a key that compares by number (0.1.10 is above 0.1.9), or None when
    it can't be read. Trailing zeros don't count, so 1.0 and 1.0.0 are one version."""
    version = manifest.get("version") if isinstance(manifest, dict) else None
    if not isinstance(version, str) or len(version) > _LONGEST_VERSION or not _PLAIN_VERSION.fullmatch(version):
        return None
    parts = [int(part) for part in version.split(".")]
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def choose_copy(name: str, bundled: dict | None, installed: dict | None) -> dict | None:
    """The copy of plugin ``name`` that is used: ``bundled`` (the manifest of the one the gateway ships) or
    ``installed`` (the buyer's), whichever is not None when only one exists, and None when neither does.
    When both exist the rule in the module's docstring decides. Returns one of the two objects it was given."""
    if bundled is None or installed is None:
        return installed if bundled is None else bundled
    if name == KEYRING:
        return bundled
    ours, theirs = version_key(bundled), version_key(installed)
    if ours is not None and (theirs is None or ours > theirs):
        return bundled
    return installed  # the installed copy is newer, as new, or the bundled version can't be read


# What both doors say when the copy the buyer installed is not the one used, in the words an owner reads (the gateway's log
# at docking, the terminal at `setup --plugin`). DRAFT: the Magistrate approves this wording before release (EPIC-
# UPGRADEPATH-265 bullet 4c), because it is the one place an installed copy's loss is said, and nothing else tells a buyer
# the zip they installed isn't running.
def why_not_installed(name: str, bundled: dict | None, installed: dict | None) -> str | None:
    """A sentence saying why the installed copy of ``name`` is not the one used, or None when it is (or there is no
    pair of copies to choose between)."""
    if bundled is None or installed is None or choose_copy(name, bundled, installed) is not bundled:
        return None
    where = installed.get("_plugin_dir", "the buyer's plugins folder")
    if name == KEYRING:
        return f"The copy of {name} installed at {where} is not used. Only the KeyRing that ships with the gateway runs."
    mine = version_key(installed)
    shown = "version " + installed["version"] if mine is not None else "no version that can be read"
    return (f"The copy of {name} installed at {where} ({shown}) is not used, because the copy that ships with the "
            f"gateway has the higher version ({bundled['version']}).")
