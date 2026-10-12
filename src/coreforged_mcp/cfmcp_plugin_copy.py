"""Which copy of a plugin is used when the gateway carries one and the buyer has installed one.

A plugin the gateway ships (src/coreforged_mcp/plugins/<name>/) and a plugin the buyer installed with install-plugin
(~/.coreforged/plugins/<folder>/) can claim the same name in their plugin.json. Two doors have to pick one, and they
pick by different rules, because the product owner ruled it so (2026-10-06: "Higher version wins, but the old one can
continue to work. Setup only should be fine."):

- `coreforged-mcp setup --plugin` (cfmcp_cli._run_plugin_setup) asks choose_copy. The copy whose
  plugin.json version is higher runs its setup: a newer zip beats an older bundled copy, and an older zip never beats a
  newer bundled one, so a wizard is not run in front of code it doesn't belong to. With equal versions the installed
  copy is used, as docking always did. A version that can't be read counts as older than any version that can: a
  readable version is a plain dotted number such as 0.1.4, the only kind the gateway's notices show, and anything else
  (missing, not text, "latest", "0.2.0-beta") can't be compared, so it loses to a copy that has one.
- Docking (cfmcp_gateway._discover_plugins) asks dock_copy: the installed copy docks whatever the versions say, as it
  always did, so a zip the buyer installed keeps running, with its upgrade notice, when the gateway ships a
  newer one. That is what happens to every shipped DAM 0.1.x zip, and to the Paid Media 0.1.0 zip, beside the
  gateway's own 0.2.0 copies.

The two rules differ in one case: the gateway's copy has the higher version. Setup runs the gateway's copy and docking
runs the installed one. The KeyRing is the exception to both: only the KeyRing that ships with the gateway ever runs,
so whatever sits in the buyer's folder under that name is never chosen, whatever its version says.

A status (coreforged_status and `coreforged-mcp status`) asks bundled_note whether the installed copy in use is older than
the gateway's own, and says so. It reports and changes nothing.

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


def dock_copy(name: str, bundled: dict | None, installed: dict | None) -> dict | None:
    """The copy of plugin ``name`` that docks: ``installed`` (the buyer's) whatever the versions say, and ``bundled``
    (the manifest of the one the gateway ships) when the buyer has none, or when ``name`` is the KeyRing. None when
    neither copy exists. Returns one of the two objects it was given."""
    if bundled is None or installed is None:
        return installed if bundled is None else bundled
    return bundled if name == KEYRING else installed


def choose_copy(name: str, bundled: dict | None, installed: dict | None) -> dict | None:
    """The copy of plugin ``name`` whose setup runs: ``bundled`` or ``installed``, whichever is not None when only one
    exists, and None when neither does. When both exist the rule in the module's docstring decides.
    Returns one of the two objects it was given."""
    if bundled is None or installed is None:
        return installed if bundled is None else bundled
    if name == KEYRING:
        return bundled
    ours, theirs = version_key(bundled), version_key(installed)
    if ours is not None and (theirs is None or ours > theirs):
        return bundled
    return installed  # the installed copy is newer, as new, or the bundled version can't be read


# What each door says when the copy the buyer installed is not the one it uses, in the words an owner reads (the gateway's
# log at docking, the terminal at `setup --plugin`): the one place an installed copy's loss is said. The sentence below,
# "The copy of {name} installed at {where} is not used. Only the KeyRing that ships with the gateway runs.", which both
# doors print for the KeyRing, is the product owner's approved wording: approved on 2026-10-07 ("Yes to all 4") and again
# on 2026-10-11 ("approve both"). A change to it goes back to the product owner; tests/test_up265_dec010_which_copy.py
# holds it word for word (test_the_keyring_line_both_doors_print_is_the_approved_sentence_word_for_word).
def dock_note(name: str, bundled: dict | None, installed: dict | None) -> str | None:
    """The sentence the gateway logs when the installed copy of ``name`` does not dock, or None when it does (or there
    is no pair of copies to choose between). The KeyRing's is the only installed copy that loses at docking, and
    `setup --plugin` says it in the same words, because that copy is passed over at both doors."""
    if bundled is None or installed is None or dock_copy(name, bundled, installed) is not bundled:
        return None
    where = installed.get("_plugin_dir", "the buyer's plugins folder")
    return f"The copy of {name} installed at {where} is not used. Only the KeyRing that ships with the gateway runs."


# Setup's note for any other plugin, "Setup runs the copy of {name} that ships with the gateway (version {X}), not the one
# installed at {where} ({version Y, or no version that can be read}), because the gateway's copy has the higher version.
# The gateway still docks the installed copy.", is the product owner's approved wording: approved on 2026-10-07 ("Yes to
# all 4"). A change to it goes back to the product owner; tests/test_up265_dec010_which_copy.py holds it word for word
# (test_setups_note_for_a_lower_installed_copy_is_the_approved_sentence_word_for_word).
def setup_note(name: str, bundled: dict | None, installed: dict | None) -> str | None:
    """The sentence `setup --plugin` prints when it runs the gateway's copy of ``name`` and not the one the buyer
    installed, or None when it runs the installed copy (or there is no pair of copies to choose between). For the
    KeyRing it is docking's sentence. For any other plugin it says the gateway still docks the installed copy, because
    docking doesn't follow the version."""
    if bundled is None or installed is None or choose_copy(name, bundled, installed) is not bundled:
        return None
    if name == KEYRING:
        return dock_note(name, bundled, installed)
    where = installed.get("_plugin_dir", "the buyer's plugins folder")
    mine = version_key(installed)
    shown = "version " + installed["version"] if mine is not None else "no version that can be read"
    return (f"Setup runs the copy of {name} that ships with the gateway (version {bundled['version']}), not the one "
            f"installed at {where} ({shown}), because the gateway's copy has the higher version. The gateway still "
            "docks the installed copy.")


# What a status says (coreforged_status and `coreforged-mcp status`, through cfmcp_gateway._out_of_date) of the copy the
# buyer installed when it is the one in use and the gateway carries a higher version of the plugin: "A user-installed
# {product} {X} is in use; this gateway bundles {Y}." The sentence is new in this release and ships only on the product
# owner's yes. Like dock_note and setup_note it is said here, so neither door reads a version itself.
def bundled_note(name: str, bundled: dict | None, installed: dict | None, shown: str | None = None) -> str | None:
    """The sentence a status gives when the installed copy of ``name`` is the one that docks (dock_copy) and the gateway's
    own copy has the higher version, or None. ``shown`` is how the sentence names the plugin (the product's name where it has
    one, else the plugin's). Both versions have to be ones that can be compared (version_key): a status says only what it can
    check. The caller says whether the installed copy has docked, which is what makes it "in use"."""
    if bundled is None or installed is None or dock_copy(name, bundled, installed) is not installed:
        return None
    ours, theirs = version_key(bundled), version_key(installed)
    if ours is None or theirs is None or ours <= theirs:
        return None
    return f"A user-installed {shown or name} {installed['version']} is in use; this gateway bundles {bundled['version']}."
