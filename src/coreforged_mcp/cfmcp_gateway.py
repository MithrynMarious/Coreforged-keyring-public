"""CoreforgedMCP Gateway — docking station for MCP plugins.

One server, one .mcp.json entry. Plugins dock their tools here instead of
running as separate processes. Each user controls which plugins load via
COREFORGED_PLUGINS (explicit list) or COREFORGED_LOADOUT (named profile).
With neither, the gateway docks the KeyRing alone (list mode), and so it does
for a loadout that is named but isn't installed: each product the buyer has
claimed and installed docks when a task needs it, by the agent's coreforged_dock
or the menu's Dock, and coreforged_status lists the ones ready to dock, in every
mode, which never include a proxied plugin. The agent's docks only on the user's
yes: their standing yes, or one they give when it asks (_the_agents_dock).

The wheel carries the KeyRing alone. A product docks from the buyer's own install in ~/.coreforged/plugins, or not at
all: one that a loadout or COREFORGED_PLUGINS names and the buyer hasn't installed stays undocked, and coreforged_status
lists it under not_installed with how to add it.

Two plugin types:
  - "native"  — Python/FastMCP modules imported in-process
  - "proxy"   — External MCP servers spawned as subprocesses, tools bridged

A plugin's plugin.json can say it can't work without the KeyRing that ships
with the gateway, as "requires": ["keyring"], the one name "requires" takes.
The gateway docks the KeyRing first, whatever the loadout lists. A plugin whose
KeyRing isn't installed, isn't the bundled one or doesn't dock isn't docked at
all, and coreforged_status names the missing plugin and the fix. A copy of
Digital Analytics Manager or Paid Media Manager that doesn't require the
KeyRing predates their route through it. It docks as if it did, and its
coreforged_status entry carries a notice that it is out of date and how to
install the current version, a free download.

When the gateway carries a copy of a plugin and the buyer has installed one under the same name, the installed copy
docks whatever the versions say, so a zip the buyer installed keeps running (cfmcp_plugin_copy.dock_copy); the KeyRing
is the exception, always the one the gateway carries. `coreforged-mcp setup --plugin` picks by version instead
(setup only).

Each native plugin but the KeyRing docks as a package of its own, with its folder kept off sys.path, so its modules
never stand in for another's that share a name (_dock_native_plugin). Each plugin's tools keep names of their own: a
plugin with a tool whose name the gateway already has, or, but for the KeyRing, one starting keyring_ or coreforged_,
docks none of its tools, and its coreforged_status entry names them (_check_tool_names).

Each product's tools run as the product's own KeyRing principal, from the product table (cfmcp_product_install): the
gateway wraps every tool it docks (_as_principal), and the KeyRing it docks reads the principal of the call that is
running (cfmcp_principal). Code running outside a wrapped call has no principal and no grants, and so do the tools of a
plugin that isn't a product. The KeyRing's own tools run as the launch caller, which the KeyRing reads at each call,
and as no principal while it names a product's principal, which only that product's own tools run as, unless a loadout
named at launch runs them as that principal (_principal_of).
A product's principal is served only while the product is docked, so undocking it, from the welcome page or by the
agent's coreforged_undock, revokes it at once (_undock_on_the_loop), and the KeyRing it docks keeps a product's keys
from any other caller's "*" and from default's grants.

Cross-platform: Windows, Mac, Linux.

Usage:
  # The KeyRing alone: each product docks when a task needs it
  coreforged-mcp run

  # Specific plugins
  COREFORGED_PLUGINS=keyring python -m coreforged_mcp.cfmcp_gateway

  # Named loadout
  COREFORGED_LOADOUT=analytics python -m coreforged_mcp.cfmcp_gateway

  # In .mcp.json
  {
    "coreforged": {
      "command": "coreforged-mcp",
      "args": ["run"],
      "env": {"COREFORGED_LOADOUT": "analytics"}
    }
  }
"""

import asyncio
import atexit
import concurrent.futures
import contextlib
import json
import importlib.util
import inspect
import logging
import os
import itertools
import re
import subprocess
import sys
import time
import threading
from typing import Literal

import functools

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.lowlevel import NotificationOptions
from mcp.types import ToolAnnotations

from coreforged_mcp import __version__ as GATEWAY_VERSION  # the one place the version is written
from coreforged_mcp import cfmcp_principal  # by this one name, as the KeyRing imports it: one variable
from coreforged_mcp import cfmcp_errors
from coreforged_mcp import cfmcp_stage_box

logging.basicConfig(
    stream=sys.stderr, level=logging.INFO,
    format="[coreforged] %(message)s",
)
log = logging.getLogger("coreforged")

@contextlib.asynccontextmanager
async def _serving(server):
    """FastMCP's lifespan: the watch of the buyer's switch (_watch_the_switch) runs for as long as the gateway serves."""
    watch = asyncio.create_task(_watch_the_switch())
    try:
        yield {}
    finally:
        watch.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await watch


gateway = FastMCP(
    "coreforged",
    lifespan=_serving,
    instructions=(
        "CoreforgedMCP — unified gateway for MCP plugins. "
        "Docked plugins expose their tools through this single server. "
        "Use coreforged_status to see which plugins are loaded and healthy."
    ),
)
# FastMCP takes no version, and the server inside it says the mcp SDK's when none is set, so a client would read the SDK's
# version as the gateway's. Setting it makes the handshake say what coreforged_status says.
if getattr(gateway, "_mcp_server", None) is not None:
    gateway._mcp_server.version = GATEWAY_VERSION
    # FastMCP builds the handshake from the server's create_initialization_options() with no NotificationOptions, which
    # tells a client the tool list never changes. A product installed while the gateway runs docks at once and the
    # client is told (dock_installed_product), so the server's own default says it can change, for every path that
    # builds the handshake.
    gateway._mcp_server.create_initialization_options = functools.partial(
        gateway._mcp_server.create_initialization_options,
        notification_options=NotificationOptions(tools_changed=True))

_plugin_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins")
_user_plugin_dir = os.path.join(os.path.expanduser("~"), ".coreforged", "plugins")
_plugin_status: dict[str, dict] = {}
_proxy_processes: dict[str, subprocess.Popen] = {}
_proxy_locks: dict[str, threading.Lock] = {}  # one call at a time to each proxied server: its request, then its reply
_proxy_ids: dict[str, itertools.count] = {}  # each proxied server's next request id; 1 and 2 are its handshake's
_proxy_starts: dict[str, dict] = {}  # each proxied server's manifest, so a retired one can be started afresh
_proxy_retired: set[str] = set()  # proxied servers a call stopped, because it left their pipe in an unknown state
_activation_notes: dict[str, str] = {}  # a paid product's line on how to activate, while its install isn't
_activation_marks: dict[str, str] = {}  # the fingerprint of the key each line is for, never the key itself
_active_loadout: str | None = None
_loadouts: dict = {}
# List mode: set by _resolve_plugins when neither COREFORGED_PLUGINS nor a loadout that is installed names what to dock,
# so only the KeyRing docks at start and each product docks when a task needs it.
_list_mode = False
# Also set by _resolve_plugins in list mode: the products it docks on the buyer's claim (_claimed_and_switched_on).
_docked_on_claim: list[str] = []
# Also set by _resolve_plugins: each product a loadout or COREFORGED_PLUGINS named that has no copy here, by plugin,
# with its coreforged_status entry. The wheel carries the KeyRing alone, so a product docks from the buyer's own
# install or not at all (_note_not_installed, _not_installed_now).
_not_installed: dict[str, dict] = {}
# Also set by _resolve_plugins: the loadout a start named that isn't installed, so it started in list mode instead, and
# the plugins COREFORGED_PLUGINS named that the gateway knows, when a list named them; None otherwise.
_loadout_not_found: str | None = None
_plugin_list: list[str] | None = None
# The names of the tools each plugin added to the gateway, by plugin, set when it docks: what undocking it takes away.
_docked_tools: dict[str, list[str]] = {}
_docked_stamp: dict[str, tuple | None] = {}  # a kit's name -> the size, modified time and file ID of its record when it docked, which a held record still answers
_docked_version: dict[str, str] = {}  # a kit's name -> the version that docked, which the folder's version stops being once it is installed again
_docked_copy: dict[str, tuple] = {}  # a kit's name -> (the folder it docked from, the fingerprint of the copy that docked), to tell it was installed again


def _scan_plugins(search_dir: str) -> dict[str, dict]:
    """The plugins in one folder, by name: every folder in it that doesn't start with '_' and holds a plugin.json. Each
    manifest carries its folder (_plugin_dir) and which folder this is (_source: "bundled" for the gateway's own, else
    "user"). A manifest that can't be read is skipped with a warning."""
    copies: dict[str, dict] = {}
    if not os.path.isdir(search_dir):
        return copies
    for entry in os.listdir(search_dir):
        if entry.startswith("_"):
            continue
        plugin_path = os.path.join(search_dir, entry)
        manifest_path = os.path.join(plugin_path, "plugin.json")
        if not os.path.isfile(manifest_path):
            continue
        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
            manifest["_plugin_dir"] = plugin_path
            manifest["_source"] = "bundled" if search_dir == _plugin_dir else "user"
            copies[manifest.get("name", entry)] = manifest
        except (json.JSONDecodeError, OSError) as e:
            log.warning("Bad plugin manifest at %s: %s", manifest_path, e)
    return copies


def _discover_plugins() -> dict[str, dict]:
    """Discover all available plugins from bundled and user directories.

    Plugins are discovered by finding plugin.json manifests in:
    1. src/coreforged_mcp/plugins/  (bundled with the package: the KeyRing alone, in the wheel)
    2. ~/.coreforged/plugins/       (user-installed, including paid plugins)

    When both hold a copy of one plugin, cfmcp_plugin_copy.dock_copy says which docks: the installed one, whatever the
    versions say, so an old zip keeps running with its upgrade notice, and the bundled
    KeyRing always, an installed one being ignored with a log line. `coreforged-mcp setup --plugin` chooses by version
    instead (cfmcp_plugin_copy.choose_copy). Of two copies in the one folder
    claiming one name, the later one listed is the one that counts, as it always was.
    """
    from coreforged_mcp.cfmcp_kit_signature import shadow_note
    from coreforged_mcp.cfmcp_plugin_copy import dock_copy, dock_note

    bundled_copies, installed_copies = _scan_plugins(_plugin_dir), _scan_plugins(_user_plugin_dir)
    registry = dict(bundled_copies)
    for name, installed in installed_copies.items():
        bundled = bundled_copies.get(name)
        registry[name] = dock_copy(name, bundled, installed)
        loss = dock_note(name, bundled, installed)
        if loss and loss not in _said:  # once, so a status call doesn't say it again
            _said.add(loss)
            log.warning("%s", loss)
        shadow = shadow_note(name, bundled, installed)
        if shadow and shadow not in _said:  # loud, and once, as the loss is
            _said.add(shadow)
            log.warning("%s", shadow)
    return registry


_said: set[str] = set()  # what _discover_plugins has already logged about an installed copy that is not used


def _load_loadouts() -> dict:
    """Load loadout profiles from bundled and user config.

    The gateway's own file carries the cfmcp_ prefix like every other file it ships. The
    buyer's, ~/.coreforged/loadouts.json, is theirs and keeps its name; a profile of theirs replaces one of ours."""
    global _loadouts

    bundled = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cfmcp_loadouts.json")
    user = os.path.join(os.path.expanduser("~"), ".coreforged", "loadouts.json")

    for path in [bundled, user]:
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                log.warning("Failed to read %s: %s", path, e)
                continue
            # A profile that isn't an object is skipped and named once, by the same helper `run --loadout` and `status
            # --loadout` read through (cfmcp_cli._object_profiles). Its name then reads as unknown, or as the bundled
            # profile of the same name.
            found = data.get("loadouts") if isinstance(data, dict) else None
            if isinstance(found, dict):
                from coreforged_mcp.cfmcp_cli import _object_profiles
                _loadouts.update(_object_profiles(found, path, report=log.warning))

    return _loadouts


def _resolve_plugins(registry: dict) -> list[str]:
    """Determine which plugins to load.

    Priority: COREFORGED_PLUGINS (explicit) > COREFORGED_LOADOUT (profile) > the KeyRing alone. With neither named, the
    gateway is in list mode (_list_mode): it docks the KeyRing and each product the buyer has claimed, installed and left
    switched on (_claimed_and_switched_on), never reads docked.json, and docks the rest when a task needs them. A loadout that is named but isn't installed, as `full` isn't since it
    retired, starts list mode too (_loadout_not_found).
    """
    global _active_loadout, _list_mode, _loadout_not_found, _plugin_list

    _active_loadout, _loadout_not_found, _plugin_list = None, None, None
    _list_mode = False
    _not_installed.clear()
    _docked_on_claim.clear()
    explicit = os.environ.get("COREFORGED_PLUGINS", "").strip()
    if explicit:
        requested = [p.strip() for p in explicit.split(",") if p.strip()]
        unknown = _note_not_installed([p for p in requested if p not in registry])
        if unknown:
            log.warning("Unknown plugins ignored: %s", ", ".join(unknown))
        _plugin_list = [p for p in requested if p in registry]
        return list(_plugin_list)

    loadout_name = os.environ.get("COREFORGED_LOADOUT", "").strip()
    if loadout_name and loadout_name in _loadouts:
        _active_loadout = loadout_name
        profile = _loadouts[loadout_name]
        plugins = profile.get("plugins", [])
        log.info("Loadout '%s': %s", loadout_name, profile.get("description", ""))
        _note_not_installed([p for p in plugins if p not in registry])
        return [p for p in plugins if p in registry]
    elif loadout_name:
        log.warning("Unknown loadout '%s': docking the KeyRing alone", loadout_name)
        _loadout_not_found = loadout_name

    _list_mode = True
    keyring = [_KEYRING] if _KEYRING in registry else []
    on_claim = _claimed_and_switched_on(registry) if keyring else []
    _docked_on_claim[:] = on_claim
    if on_claim:
        log.info("No loadout named: docking the KeyRing and the products claimed here that the buyer's standing yes "
                 "covers (%s); the rest dock when a task needs them", ", ".join(on_claim))
    else:
        log.info("No loadout named: docking the KeyRing alone; each product docks when a task needs it")
    return keyring + on_claim


def _claimed_not_off(registry: dict | None = None) -> list[str]:
    """Each product in the product table, in its order, that a licence claimed here is for, installed as the buyer's own
    copy and not proxied (_not_from_the_list), unless the buyer's switch turned it off (cfmcp_docked.read_off): every
    claim counts as the buyer's yes. A start with no product of the buyer's installed reads no claims, and a
    standing file that can't be used whole gives none, since an off may be in it. Never raises."""
    try:
        from coreforged_mcp.cfmcp_product_install import _PRODUCTS
        registry = _discover_plugins() if registry is None else registry  # inside the handling: a bad plugin folder is no crash
        plugins = dict.fromkeys(product.plugin for product in _PRODUCTS.values() if not product.bundled)
        installed = [name for name in plugins
                     if registry.get(name, {}).get("_source") == "user" and registry[name].get("type") != "proxy"]
        if not installed:
            return []
        off, problem = _read_off_patiently()
        if problem:
            log.warning("The standing file can't be used (%s), so no claimed product counts as switched on", problem)
            return []
        claimed = _claimed_plugins()
        if not claimed:
            return []
        return [name for name in installed if name not in off and _not_from_the_list(name, registry, claimed) is None]
    except Exception as error:
        log.warning("The products claimed here weren't counted (%s)", type(error).__name__)
        return []


def _claimed_and_switched_on(registry: dict) -> list[str]:
    """The products a start docks when it names no loadout: _claimed_not_off. Only the gateway a client connects to
    docks them: the terminal's one-shot route (coreforged_mcp._route "cli") docks what its tool needs."""
    import coreforged_mcp
    return _claimed_not_off(registry) if coreforged_mcp._route == "mcp" else []


# A start that finds the standing file's lock busy looks again a few times before it gives up:
# a claimed product left undocked for want of a look at the file is the worse failure.
_OFF_TRIES, _OFF_WAIT, _OFF_PAUSE = 3, 2.0, 0.5


def _read_off_patiently(kinds: bool = False):
    """cfmcp_docked.read_off, or read_off_kinds with ``kinds``, looked at again up to _OFF_TRIES times while the lock is
    busy ("locked"), each look waiting _OFF_WAIT seconds for it, with _OFF_PAUSE between looks. Any other answer comes
    straight back. Never raises."""
    from coreforged_mcp import cfmcp_docked
    read = cfmcp_docked.read_off_kinds if kinds else cfmcp_docked.read_off
    off, problem = ({} if kinds else set()), "locked"
    for attempt in range(_OFF_TRIES):
        off, problem = read(_OFF_WAIT)
        if problem != "locked":
            break
        if attempt + 1 < _OFF_TRIES:
            time.sleep(_OFF_PAUSE)
    return off, problem


def _why_off(plugin_name: str) -> str | None:
    """"switch" when the buyer's switch turned ``plugin_name`` off (an off record for it in a standing file that can be
    checked), else None. A file that can't be checked reads every product off for a start and for the menu, but never
    refuses the agent's dock, which asks for a yes as before. Never raises. It waits on the file's lock, so a coroutine
    calls it in a thread."""
    try:
        off, problem = _read_off_patiently(kinds=True)
    except Exception:
        return None
    return "switch" if problem is None and off.get(plugin_name) == "switch" else None


def _claims_unreadable(error: BaseException) -> None:
    """Say in the log that the licences claimed here couldn't be read: the error's type, never its text."""
    log.warning("The licences claimed here couldn't be read (%s)", type(error).__name__)


def _claimed_plugins() -> set[str] | None:
    """The plugin of each product a licence claimed here is for, or None when the claims can't be read (a KeyRing store
    a newer KeyRing wrote, say), which is not the same as none claimed. The menu page's pipeline asks the same function
    (cfmcp_identity.claimed_plugins) and words the log line for unreadable claims its own way."""
    from coreforged_mcp.cfmcp_identity import claimed_plugins
    return claimed_plugins(report=_claims_unreadable)


def _not_from_the_list(name: str, registry: dict, claimed: set[str] | None) -> str | None:
    """Why ``name``, a product's plugin, isn't one the buyer may dock while the gateway runs, or None when it is: the
    test the menu's Dock, coreforged_dock and status's ready_to_dock apply (_dock_gate). The answer is a code:
    claims_unreadable when the claims couldn't be read, not_claimed when no licence claimed here is for it,
    not_installed when ~/.coreforged/plugins holds no copy of it (the gateway's own copy doesn't count), and proxied
    when its plugin.json says "type": "proxy". A
    proxied plugin runs in a process of its own, which this gateway can't yet start with an environment of the plugin's
    own and its principal, so only a loadout or COREFORGED_PLUGINS docks one. What the buyer has claimed and installed
    here docks when a task needs it, and a loadout docks the rest."""
    if claimed is None:
        return "claims_unreadable"
    if name not in claimed:
        return "not_claimed"
    manifest = registry.get(name)
    if manifest is None or manifest.get("_source") != "user":
        return "not_installed"
    if manifest.get("type") == "proxy":
        return "proxied"
    return None


# The one plugin a plugin.json may require: the KeyRing that ships in the gateway. Nothing else,
# so "requires" can't widen what a loadout docks.
_KEYRING = "keyring"

# The products that reach Google only through the KeyRing. A copy of one whose plugin.json doesn't
# require it predates that route (DAM 0.1.4 read the KeyRing's store itself). It docks after the
# KeyRing all the same, as a copy that requires it does, and its status carries an upgrade notice.
_KEYRING_PRODUCTS = {"digital-analytics": "Digital Analytics Manager", "paid-media": "Paid Media Manager"}

# Digital Analytics Manager 0.1.0 to 0.1.4 read the KeyRing's store with `from crypto import ...`, the name its
# crypto module had before the KeyRing's files took the cfkr_ prefix. No other product's copy imports a KeyRing
# module by a bare name. Just before the gateway docks such a copy it asks the KeyRing to answer to that name
# (_keep_old_keyring_names), so the name is in the shared module namespace only while a copy that uses it is in
# the loadout being docked, never because one is merely installed.
_DAM = "digital-analytics"

# Of an outdated copy's plugin.json, only a plain version reaches its notice. Where to get the current
# version is fixed here: that copy's homepage is the product's purchase page, which has no download,
# and a copy that has shipped can't change it.
_DOWNLOAD = ("Download the current version free at https://coreforged.com/download, or from the link "
             "in your purchase email.")
_PLAIN_VERSION = re.compile(r"[0-9]+(\.[0-9]+)*")

# What an out-of-date Digital Analytics Manager's coreforged_status entry says when another module already holds the
# name that copy reads its keys by, so the KeyRing could not keep it and the copy gets that module instead: its tools
# report the keys missing, and only the log said why. It names the fix, then sends the owner to the upgrade with the
# notice's own download line, word for word, so the two can't drift apart. No internals.
_KEYS_UNREADABLE = ("{copy} can't read its keys because something else in this gateway already uses a name it "
                    "needs, so its tools report them missing until you update Digital Analytics Manager. "
                    + _DOWNLOAD)

# Why updating DAM 0.1.x matters for the buyer's keys. It tells owners about a weakness in what they hold, so its words
# are fixed buyer text: tests/test_up265_s01_grace_docking.py holds them word for word; change both together.
_DAM_KEY_SAFETY = (
    "Updating matters for the safety of your keys. This copy unlocks the KeyRing itself, and with it "
    "every key you keep there, not only its own, and nothing checks or records which keys it reads. The "
    "current version keeps your Google credentials inside the KeyRing, where each use is checked and "
    "recorded. Until you update, the KeyRing takes no new keys; the ones already on it keep working.")


def _requires(manifest: dict) -> list[str] | None:
    """What a manifest's "requires" names; None unless it is a list naming only the KeyRing."""
    requires = manifest.get("requires", [])
    if isinstance(requires, list) and all(r == _KEYRING for r in requires):
        return requires
    return None


def _outdated(name: str, manifest: dict) -> bool:
    """A copy of a KeyRing product whose plugin.json is well formed but doesn't require the KeyRing."""
    requires = _requires(manifest)
    return name in _KEYRING_PRODUCTS and requires is not None and _KEYRING not in requires


def _needs(name: str, manifest: dict) -> list[str] | None:
    """The plugins ``name`` docks after: what its "requires" names (None when that is malformed),
    or the KeyRing for an outdated copy, which docks as a copy that requires it does."""
    return [_KEYRING] if _outdated(name, manifest) else _requires(manifest)


def _copy_of(name: str, manifest: dict) -> str:
    """How a notice names one copy, as in "This copy of Digital Analytics Manager (0.1.4)": the product, and the
    version when the manifest's is a plain one."""
    version = manifest.get("version")
    return f"This copy of {_KEYRING_PRODUCTS[name]}" + (
        f" ({version})" if isinstance(version, str) and _PLAIN_VERSION.fullmatch(version) else "")


def _upgrade_notice(name: str, manifest: dict) -> dict | None:
    """The notice an outdated copy's coreforged_status entry carries, or None. Buyers read it, so it
    names no internals: the copy is out of date, the current version is a free download from the
    download page, and how to install it. DAM's also says why it matters for the buyer's keys."""
    if not _outdated(name, manifest):
        return None
    copy = _copy_of(name, manifest)
    notice = {
        "notice": f"{copy} is out of date. {_DOWNLOAD}",
        "install": ("Download the current version's .zip from that page, run coreforged-mcp "
                    "install-plugin <the .zip>, then restart the program you use to access your AI."),
    }
    if name == "digital-analytics":
        notice["why"] = _DAM_KEY_SAFETY
    return notice


def _keep_old_keyring_names(name: str, manifest: dict) -> tuple[str, ...]:
    """Called just before ``name`` docks. For an out-of-date copy of Digital Analytics Manager, asks the KeyRing,
    which docked first, to keep the old name that copy reads its keys by. Returns the names the KeyRing could not
    keep because another module already holds them (none for any other copy). A failure here never stops the
    copy docking: its other tools work, and its notice already sends the owner to the update."""
    if name != _DAM or not _outdated(name, manifest):
        return ()
    keep = getattr(sys.modules.get(f"_coreforged_plugin_{_KEYRING}"), "keep_old_names", None)
    try:
        if keep is None:
            raise AttributeError("the KeyRing has no keep_old_names")
        return tuple(keep() or ())
    except Exception as e:
        log.warning("  %s: the KeyRing could not keep the name this copy reads its keys by (%s), so it will "
                    "read them as missing", name, e)
        return ()


def _stale_files() -> dict | None:
    """The coreforged_status entry for files from an earlier release that sit beside the current ones and can run in
    place of them, in the gateway's own folder and in the KeyRing's, or None when there are none
    (cfkr_old_names.stale_files). One entry covers both folders: ``files`` are paths below ``folder``, the
    gateway's own, so the KeyRing's carry plugins/keyring/. Importing the two packages is what logs each folder's one
    warning at startup, so this asks the same module. It only reports: a folder that can't answer says nothing, and never
    hides what the other holds, and nothing here deletes or renames a file."""
    try:
        import coreforged_mcp
        from coreforged_mcp.plugins.keyring import cfkr_old_names
        notice, fix = cfkr_old_names.STALE_NOTICE, cfkr_old_names.STALE_FIX
    except Exception as e:
        log.debug("could not look for files from an earlier release: %s", e)
        return None
    package = os.path.dirname(os.path.abspath(__file__))
    found: list[str] = []
    for below, look in (("", lambda: cfkr_old_names.stale_files(package, coreforged_mcp.RENAMED)),
                        ("plugins/keyring/", lambda: cfkr_old_names.stale_files())):
        try:
            found += [below + name for name in look()]
        except Exception as e:
            log.debug("could not look for files from an earlier release in %s: %s", below or "the gateway's folder", e)
    if not found:
        return None
    return {"files": found, "folder": package, "notice": f"{notice}: {', '.join(found)}.", "fix": fix}


def _blocked_notice(name: str) -> str | None:
    """What the KeyRing refuses while an out-of-date copy of ``name`` is installed, in the words its own refusal uses
    (cfkr_intake_gate.blocked_notice), or None: for a product that blocks nothing, and when the KeyRing's check can't
    answer, because a status only reports."""
    if name != _DAM:
        return None
    try:
        from coreforged_mcp.plugins.keyring import cfkr_intake_gate
        return cfkr_intake_gate.blocked_notice()
    except Exception as e:
        log.debug("could not ask the KeyRing what an out-of-date %s blocks: %s", name, e)
        return None


def _out_of_date(registry: dict) -> dict[str, dict]:
    """What a status says about the copies the buyer holds that are out of date, by plugin name, whether or not they
    dock. An entry holds, in this order and only what applies:

    - "notice", "blocks", "install": a copy of a KeyRing product whose plugin.json doesn't require the KeyRing
      (_outdated). The notice and the install line are its upgrade notice's words (_upgrade_notice) and "blocks" is
      what the KeyRing refuses while Digital Analytics Manager's copy is installed, in the refusal's words
      (_blocked_notice). A loaded copy's coreforged_status entry carries the same notice under "upgrade".
    - "bundled": a copy the buyer installed that is in use (docked) while the gateway carries a higher version of it,
      said by cfmcp_plugin_copy.bundled_note, which is where the rules about two copies of a plugin are.

    It only reports; nothing here changes what docks."""
    from coreforged_mcp.cfmcp_plugin_copy import bundled_note

    found: dict[str, dict] = {}
    bundled_copies: dict[str, dict] | None = None  # the gateway's own folder, read once and only if a copy is in use
    for name, manifest in registry.items():
        entry: dict[str, str] = {}
        notice = _upgrade_notice(name, manifest)
        if notice:
            entry["notice"] = notice["notice"]
            blocks = _blocked_notice(name)
            if blocks:
                entry["blocks"] = blocks
            entry["install"] = notice["install"]
        if manifest.get("_source") == "user" and _plugin_status.get(name, {}).get("status") == "docked":
            if bundled_copies is None:
                bundled_copies = _scan_plugins(_plugin_dir)
            note = bundled_note(name, bundled_copies.get(name), manifest, _KEYRING_PRODUCTS.get(name))
            if note:
                entry["bundled"] = note
        if entry:
            found[name] = entry
    return found


# What coreforged_status says of a product a launch names that isn't installed.
_NOT_INSTALLED = "{name} isn't installed on this computer, so it wasn't docked."
_NOT_INSTALLED_FIX = "Add it from your CoreForged menu: ask Claude to open it, or run coreforged-mcp menu."


def _note_not_installed(names: list[str]) -> list[str]:
    """Record each product among ``names``, plugins a launch named that the gateway has no copy of, in _not_installed
    with its coreforged_status entry, and log it. Returns the others, which no product in the table is. The KeyRing is
    never recorded: it comes with the gateway, and reinstalling the gateway is what restores it (_requirement_fix)."""
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    bought = {product.plugin: product.name for product in _PRODUCTS.values() if not product.bundled}
    for name in names:
        if name in bought:
            _not_installed[name] = cfmcp_errors.tool_error("business", _NOT_INSTALLED.format(name=bought[name]),
                                                           status="not_installed", fix=_NOT_INSTALLED_FIX)
            log.warning("  %s: not docked: it isn't installed here", name)
    return [name for name in names if name not in bought]


def _not_installed_now(registry: dict) -> dict[str, dict]:
    """The products the launch named that have no copy in ``registry``: _not_installed, less any the buyer has installed
    since, as the menu does while the gateway runs."""
    return {name: entry for name, entry in _not_installed.items() if name not in registry}


def _requirement_fix(requirement: str, installed: bool) -> str:
    if installed:
        return (f"Fix {requirement} first: its own entry under plugins in coreforged_status says "
                "why it didn't dock. Then restart the program you use to access your AI.")
    return ("The KeyRing comes free with the gateway, so reinstalling the gateway restores it: "
            "pipx install --force coreforged-mcp (or pip install --force-reinstall "
            "coreforged-mcp). Then restart the program you use to access your AI.")


# The category of each reason the gateway leaves a plugin undocked; a refused set of tool names is a rule.
_NOT_DOCKED_CATEGORY = {"missing_requirement": "validation", "failed": "internal"}
_DOCK_FAULT = "{name} stopped while it was docking ({fault})."
_PLUGIN_REFUSED = "{name} stopped its own dock. Its own words are under from_plugin; they aren't the gateway's."
_CLAIMS_UNREADABLE = ("The licenses claimed on this computer couldn't be read, so status can't say which "
                      "products are claimed here.")


# DAM's and Paid Media's own lines asking for a newer gateway, shown though neither raises PluginRefusal yet.
# debt: matched by its text, not by the gateway's class | revisit: when DAM's and Paid Media's code raise PluginRefusal
# Until then, Paid Media's own line for a plugin.json that names no minimum gateway shows only its type.
_UPDATE_LINE = re.compile(r"[A-Z][A-Za-z ]{0,40} \d{1,4}(\.\d{1,4}){2} needs coreforged-mcp "
                          r"\d{1,4}(\.\d{1,4}){2} or later\. Update it with: pipx upgrade coreforged-mcp")


def _dock_failure_words(name: str, e: BaseException) -> str:
    """What a plugin's failed dock says in coreforged_status: the gateway's own sentence when the plugin raised
    PluginRefusal, whose words go under from_plugin (_plugin_said); DAM's or Paid Media's update line; and otherwise
    only the fault's type. A path, a buyer's details or a traceback in any other exception's text never goes out."""
    words = str(e).strip()
    if _plugin_said(e):
        return _PLUGIN_REFUSED.format(name=name)
    if _UPDATE_LINE.fullmatch(words):
        return words
    return _DOCK_FAULT.format(name=name, fault=_fault_name(e))


_UNNAMED_FAULT = cfmcp_errors.UNNAMED_FAULT  # in _DOCK_FAULT's brackets


def _fault_name(e: BaseException) -> str:
    """The type name of a fault a plugin raised, for status and the log, by the tool boundary's own rule
    (cfmcp_errors.type_name): the name when it's a plain identifier, and otherwise a fixed phrase."""
    return cfmcp_errors.type_name(e)


_CONTROL =re.compile(r"[\x00-\x1f\x7f-\x9f]")


# Unicode's Default_Ignorable_Code_Point: what renders as nothing, so a key split by one reads as whole to a model.
_IGNORABLE = re.compile("[" + "".join(re.escape(chr(low)) + "-" + re.escape(chr(high)) for low, high in (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
    (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))) + "]")


def _unseen_stripped(text: str) -> str:
    """``text`` without what a reader can't see but a model reads: control characters, format characters (Unicode
    category Cf), the line and paragraph separators, every default-ignorable code point (variation selectors, the
    Hangul fillers, the Mongolian free variation selectors and the rest) and any lone surrogate, which can't be
    encoded as UTF-8."""
    import unicodedata
    return "".join(ch for ch in _IGNORABLE.sub("", text)
                   if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Zl", "Zp"))


def _plugin_said(e: BaseException) -> dict:
    """A PluginRefusal's own words, kept apart under from_plugin as the plugin's, with control characters stripped
    and any key shape cut and capped; nothing for any other exception, or for one with no words."""
    # By name and module, so the class still counts when that module has been loaded again.
    if not any(c.__name__ == "PluginRefusal" and c.__module__ == cfmcp_errors.__name__ for c in type(e).__mro__):
        return {}
    words = _unseen_stripped(str(e)).strip()
    return {"from_plugin": {"said": [cfmcp_errors.scrub(words)[:500]]}} if words else {}


def _not_docked(manifest: dict, status: str, error: str, fix: str, **detail) -> dict:
    """The coreforged_status entry for a plugin the gateway left undocked."""
    return cfmcp_errors.tool_error(_NOT_DOCKED_CATEGORY.get(status, "business"), error, status=status,
                                   type=manifest.get("type", "native"), **detail, fix=fix,
                                   description=manifest.get("description", ""))


def _missing_requirement(name: str, manifest: dict, requirement: str, installed: bool) -> dict:
    why = "didn't dock" if installed else "isn't installed"
    return _not_docked(
        manifest, "missing_requirement",
        f"{name} requires the {requirement} plugin, which {why}, so {name} was not docked.",
        _requirement_fix(requirement, installed),
        requires=_needs(name, manifest), missing=requirement)


# Tool names that start like the KeyRing's own or the gateway's, which only those two may use, so that no plugin's tool
# can pass for one of theirs. Compared without regard to case.
_RESERVED_PREFIXES = ("keyring_", "coreforged_")
_TOOL_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")  # a plain tool name, and nothing more


class _ToolNamesRefused(Exception):
    """None of a plugin's tools docks, because of the names in ``names``: ``status`` is reserved_tool_name or
    tool_name_collision."""

    def __init__(self, status: str, names: list[str]):
        super().__init__(f"{status}: {', '.join(names)}")
        self.status, self.names = status, names


def _check_tool_names(name: str, tool_names: list) -> None:
    """Raise _ToolNamesRefused unless all of plugin ``name``'s tools may dock under their names, so that it docks all
    of them or none. A name may not start with a reserved prefix, unless ``name`` is the KeyRing, and may not be one
    the gateway has already, the gateway's own or another plugin's, nor one ``tool_names`` lists twice."""
    names = [tool for tool in tool_names if isinstance(tool, str)]  # what isn't a name fails as the tool docks
    if any(not _TOOL_NAME.fullmatch(tool) for tool in names):  # a name carrying other text, a newline say
        raise _ToolNamesRefused("unplain_tool_name", [])
    if name != _KEYRING:
        reserved = sorted({tool for tool in names if tool.lower().startswith(_RESERVED_PREFIXES)})
        if reserved:
            raise _ToolNamesRefused("reserved_tool_name", reserved)
    taken = sorted({tool for tool in names
                    if gateway._tool_manager.get_tool(tool) is not None or names.count(tool) > 1})
    if taken:
        raise _ToolNamesRefused("tool_name_collision", taken)


_UNPLAIN_TOOL_NAME = "{name} has a tool whose name isn't a plain tool name, so {name} was not docked."
_NAMES_FIX = ("Install a version of {name} whose tools have {names}, then restart the program you use to access "
              "your AI.")


# What coreforged_status says of a plugin refused for its tools' names.
def _names_refused(name: str, manifest: dict, refused: _ToolNamesRefused) -> dict:
    """The coreforged_status entry for a plugin none of whose tools docked because of their names."""
    if refused.status == "unplain_tool_name":  # its names carry other text, so none of them is shown
        return _not_docked(manifest, refused.status, _UNPLAIN_TOOL_NAME.format(name=name),
                           _NAMES_FIX.format(name=name, names="plain names"), tool_names=[])
    named = ("a tool named " if len(refused.names) == 1 else "tools named ") + ", ".join(refused.names)
    if refused.status == "reserved_tool_name":
        error = (f"{name} has {named}, and only the KeyRing's and the gateway's own tools may have a name that starts "
                 f"keyring_ or coreforged_, so {name} was not docked.")
    else:
        error = f"{name} has {named}, which this gateway has already, so {name} was not docked."
    return _not_docked(manifest, refused.status, error, _NAMES_FIX.format(name=name, names="names of their own"),
                       tool_names=refused.names)


def _dock_order(plugins: list[str], registry: dict) -> tuple[list[str], dict[str, dict]]:
    """``plugins`` in the order they dock, each after the KeyRing when its plugin.json "requires"
    it, which docks whether or not ``plugins`` lists it. An outdated copy of a KeyRing product
    docks the same way, as if it required the KeyRing. Also returns the plugins that can't dock,
    each with its coreforged_status entry: a "requires" naming anything but the KeyRing, and a
    plugin whose KeyRing isn't installed, isn't the one that ships with the gateway, or can't
    dock itself."""
    order: list[str] = []
    blocked: dict[str, dict] = {}
    chain: list[str] = []

    def visit(name: str) -> None:
        if name in order or name in blocked:
            return
        manifest = registry[name]
        requires = _needs(name, manifest)
        if requires is None:
            blocked[name] = _not_docked(
                manifest, "failed",
                f"plugin.json's \"requires\" may list only \"{_KEYRING}\", the KeyRing that ships "
                "with the gateway.",
                f"Reinstall {name}: its plugin.json asks for a plugin the gateway won't dock for it.")
            return
        chain.append(name)
        for requirement in requires:
            if requirement in chain:
                loop = " requires ".join(chain[chain.index(requirement):] + [requirement])
                blocked[name] = _not_docked(
                    manifest, "missing_requirement",
                    f"{loop}, and plugins that require each other can't dock, so {name} was not docked.",
                    f"Reinstall {name}. If it still loops, its plugin.json's \"requires\" is wrong.",
                    requires=requires, missing=requirement)
                break
            if requirement not in registry:
                blocked[name] = _missing_requirement(name, manifest, requirement, installed=False)
                break
            if registry[requirement].get("_source") != "bundled":
                blocked[name] = _not_docked(
                    manifest, "missing_requirement",
                    f"{name} requires the {requirement} plugin that ships with the gateway, and a "
                    f"plugin installed at {registry[requirement].get('_plugin_dir')} has replaced "
                    f"it, so {name} was not docked.",
                    "Remove that folder, or reinstall the gateway (pipx install --force "
                    "coreforged-mcp). Then restart the program you use to access your AI.",
                    requires=requires, missing=requirement)
                break
            visit(requirement)
            if requirement in blocked:
                blocked[name] = _missing_requirement(name, manifest, requirement, installed=True)
                break
        chain.pop()
        if name not in blocked:
            order.append(name)

    for name in plugins:
        visit(name)
    return order, blocked


def _product_package(name: str, folder: str) -> str:
    """The name of a package of plugin ``name``'s own, _coreforged_product_<name>, made afresh for ``folder``, whose
    __init__.py, if it has one, runs as any package's does. A module of the plugin's imported in it finds the plugin's
    own files by a relative import, under names no other plugin holds. What an earlier dock of the plugin left under
    that name goes first. A dot in the plugin's name becomes _, so that no plugin's package can sit inside another's."""
    package = "_coreforged_product_" + name.replace(".", "_")
    for loaded in [module for module in sys.modules if module == package or module.startswith(package + ".")]:
        del sys.modules[loaded]
    from coreforged_mcp.cfmcp_kit_signature import loader_for  # a kit's __init__.py runs from its source alone

    init = os.path.join(folder, "__init__.py")
    if os.path.isfile(init):
        spec = importlib.util.spec_from_file_location(package, init, submodule_search_locations=[folder],
                                                      loader=loader_for(package, init))
    else:
        spec = importlib.util.spec_from_loader(package, None, is_package=True)
        spec.submodule_search_locations = [folder]
    module = importlib.util.module_from_spec(spec)
    sys.modules[package] = module
    if spec.loader is not None:
        spec.loader.exec_module(module)
    return package


def _same_folder(entry, folder: str) -> bool:
    """Whether ``entry``, from sys.path, is ``folder``, however the two are spelled."""
    if not isinstance(entry, str):
        return False
    return os.path.normcase(os.path.abspath(entry)) == os.path.normcase(os.path.abspath(folder))


# The variables a launch names the KeyRing's caller by, in the order the KeyRing reads them (its _launch_caller).
_CALLER_VARIABLES = ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER")


def _launch_name() -> tuple[str, str | None]:
    """The name the launch gives the KeyRing's caller, and the variable that gives it, as the KeyRing reads them:
    COREFORGED_CALLER, else KEYRING_DEFAULT_CALLER, else default and no variable."""
    variable = next((name for name in _CALLER_VARIABLES if os.environ.get(name, "").strip()), None)
    return (os.environ[variable].strip() if variable else "default"), variable


def _launch_caller() -> str:
    """The launch's name as the docked KeyRing resolves it, through its alias map (its principal_for, which never maps a
    name to or from a product's principal). An alias map that can't be read leaves the name as it is."""
    named, _variable = _launch_name()
    principal_for = getattr(sys.modules.get(f"_coreforged_plugin_{_KEYRING}"), "principal_for", None)
    try:
        caller = principal_for(named) if callable(principal_for) else named
    except Exception:  # the KeyRing's own lookup says so at each call
        caller = named
    return caller if isinstance(caller, str) else named


def _is_a_products(caller: str) -> bool:
    """Whether ``caller`` is a product's principal, in any case, as the KeyRing compares callers."""
    return caller.lower() in _product_principals() or cfmcp_principal.is_docked(caller)


def _launched_product() -> str | None:
    """The product's principal the loadout named at launch runs the KeyRing's own tools as: the launch caller, as the
    KeyRing resolves it, when a named loadout resolved and the caller is a product's principal (dam for analytics, pmm
    for paid-media). None in list mode, under COREFORGED_PLUGINS, and for a loadout whose caller is no product's. The
    gateway tells the KeyRing once, as it docks it (its LAUNCHED_PRODUCT), so a product's principal the launch caller
    names later gets nothing."""
    if _active_loadout is None:
        return None
    caller = _launch_caller()
    return caller if any(map(_is_a_products, (_launch_name()[0], caller))) else None


def _launch_names_a_product() -> bool:
    """Whether the KeyRing's own tools, which run as the launch caller, would run as no principal if called now: the
    launch's name, or the principal the KeyRing maps it to, is a product's principal, and not the one the loadout named
    at launch runs them as. The KeyRing reads both at each call (its _served_launch_caller), so this is what
    coreforged_status says at the time it is asked."""
    caller = _launch_caller()
    launched = getattr(sys.modules.get(f"_coreforged_plugin_{_KEYRING}"), "LAUNCHED_PRODUCT", None)
    return any(map(_is_a_products, (_launch_name()[0], caller))) and caller != launched


def _principal_of(name: str):
    """Whom plugin ``name``'s tools run as (cfmcp_principal). A product's run as its principal in the product table,
    looked up by plugin. The KeyRing's own run as the launch caller, which the KeyRing reads at each call. It serves a
    product's principal only as the one a loadout named at launch runs them as (_launched_product): any other product's
    principal, in list mode or appearing while the gateway runs, gets no principal, since only that product's own tools
    run as it. Any other plugin's run as no principal."""
    if name == _KEYRING:
        return cfmcp_principal.LAUNCH_CALLER
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    return next((product.principal for product in _PRODUCTS.values() if product.plugin == name and product.principal),
                cfmcp_principal.NO_PRINCIPAL)


def _product_principals() -> frozenset[str]:
    """Every product's principal in the product table, docked or not: what the KeyRing keeps out of the alias map."""
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    return frozenset(product.principal for product in _PRODUCTS.values() if product.principal)


def _product_tools(principal: str) -> tuple[str, list[str]] | None:
    """The product whose principal is ``principal``, by its name for the buyer, and the names of the tools it has docked
    here, none while it isn't docked; None for a principal no product in the table has. The docked KeyRing calls it
    (its PRODUCT_TOOLS) to name the way to use that product's key when it refuses the key to another caller."""
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    product = next((product for product in _PRODUCTS.values() if product.principal == principal), None)
    if product is None:
        return None
    tools = _docked_tools.get(product.plugin, []) if cfmcp_principal.is_docked(principal) else []
    return product.name, list(tools)


def _runs_async(fn) -> bool:
    """Whether FastMCP awaits ``fn``, as it decides it: a coroutine function, through any functools.partial, or an
    object whose __call__ is one."""
    while isinstance(fn, functools.partial):
        fn = fn.func
    return inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(getattr(fn, "__call__", None))


def _as_principal(fn, who, tool_name: str):
    """``fn``, a docked tool's function, wrapped to run as ``who`` (cfmcp_principal.running_as), in a function of
    ``fn``'s own kind. FastMCP awaits a coroutine function and calls any other on the event loop, so a plain wrapper
    around a coroutine function would put the principal back before the tool's body ran. functools.wraps keeps the
    signature FastMCP reads the tool's parameters and its Context parameter from."""
    if _runs_async(fn):
        @functools.wraps(fn)
        async def run_as(*args, **kwargs):
            with cfmcp_principal.running_as(who, tool_name):
                return await fn(*args, **kwargs)
    else:
        @functools.wraps(fn)
        def run_as(*args, **kwargs):
            with cfmcp_principal.running_as(who, tool_name):
                return fn(*args, **kwargs)
    return run_as


def _docked_fn(fn, who, tool_name: str):
    """A docked tool's function, run as ``who``. One its plugin registered through the failure boundary is wrapped
    once, by that boundary running it as ``who``, so the wrapper still holds the tool's own function, its kind
    and its signature."""
    own = cfmcp_errors.unflagged(fn)
    if own is None:
        return _as_principal(fn, who, tool_name)
    return cfmcp_errors.flag_failures(own, tool_name, around=lambda: cfmcp_principal.running_as(who, tool_name))


STALE_DOCK_DRAFT = ("{name} was installed again on this computer after this gateway docked it, so the copy that is running is not the "
                    "one installed. Quit your AI app and open it again, so the gateway docks the installed copy. Until then none of its "
                    "tools run.")


REMOVED_DOCK_DRAFT = ("{name} was removed from this computer after this gateway docked it, or an install of it is still running, so the copy "
                      "that is running is not an installed one. If an install is running, wait for it to finish and ask again. If the kit was "
                      "removed, install it again (coreforged-mcp install-plugin <the kit's .zip>), then quit your AI app and open it again. "
                      "Until then none of its tools run.")
UNREADABLE_DOCK_DRAFT = ("{name}'s signed record can't be read on this computer right now, so this gateway can't tell whether the copy that is "
                         "running is the one installed. Another program may be holding it, such as an antivirus scan, a file sync or an install. "
                         "Ask again in a moment. If it keeps answering this, quit your AI app and open it again. Until then none of its tools run.")
_DOCK_DRAFTS = {"replaced": STALE_DOCK_DRAFT, "removed": REMOVED_DOCK_DRAFT, "unreadable": UNREADABLE_DOCK_DRAFT}
# How long a look at a kit's record waits between tries while it isn't there or won't open: a program holding it for a scan, or an install that has
# taken the old record away and not yet put the new one down. About a third of a second in all, and then the answer is given.
_RECORD_PAUSES_S = (0.05, 0.1, 0.2)


def _dock_trouble(name: str, pauses: tuple = _RECORD_PAUSES_S) -> str | None:
    """Why the copy of the kit ``name`` this gateway docked can't be taken for the one installed now, or None when it can.
    ``replaced``: the folder it docked from holds a record with another signed manifest, so the code that is running isn't the code that is
    installed. ``removed``: the record is gone, as for a kit taken off this computer or one whose install is part-way through.
    ``unreadable``: the record is there and won't open, as when an antivirus scan or a file sync holds it, and it isn't the file it was when the
    kit docked (record_identity: its size, modified time and file ID, which a held file still answers), so a lock can't hide a kit installed
    again, not even one whose record was given the modified time of the one before. A held record that is the file it was passes, since
    nothing has been installed over it. Where the volume gives no file ID, that is the size and the modified time alone. A record that isn't
    there or won't open is looked at again after each of ``pauses`` before it counts.
    A kit that docked while its record was held through every look has no fingerprint yet (``then`` is None), and is guarded all the same: the
    first time its record reads, it is taken for the docked copy's only if it is the file it was when the kit docked, and its fingerprint is
    kept from then on. Any other file is a record put there since, and the kit is ``replaced``. None too for a plugin that isn't docked, a
    copy the gateway ships and a kit with no record to compare."""
    held = _docked_copy.get(name)
    if held is None or name not in _docked_tools:
        return None
    from coreforged_mcp import cfmcp_kit_signature as kit_signature
    folder, then = held
    for pause in (*pauses, None):
        state, now = kit_signature.record_reading(folder)
        if state == "read":
            if then is None:  # docked while held: the record that reads now is the docked copy's only if it is the file it was
                identity = kit_signature.record_identity(folder)
                if identity is None or identity != _docked_stamp.get(name):
                    return "replaced"
                _docked_copy[name] = (folder, now)  # from here on it is guarded as a kit whose record read at dock
                return None
            return None if now == then else "replaced"
        if pause is not None:
            time.sleep(pause)
    if state == "unreadable":
        identity = kit_signature.record_identity(folder)
        return None if identity is not None and identity == _docked_stamp.get(name) else "unreadable"
    return "removed"


def _replaced_since_dock(name: str) -> bool:
    """Whether the kit ``name``'s running copy can't be taken for the installed one (_dock_trouble says why)."""
    return _dock_trouble(name) is not None


def _dock_words(name: str, trouble: str) -> str:
    """What the kit ``name``'s tools, its status row and the page say for a _dock_trouble."""
    return _DOCK_DRAFTS[trouble].format(name=name)


def _stale_dock_reply(name: str, trouble: str = "replaced") -> dict:
    """What a kit's tool answers with while its running copy can't be taken for the installed one. For a copy installed again or removed: the
    error helper's body for a business rule, which is never retried, and ``restart`` true, the marker that the AI app has to be quit and opened
    again so the gateway docks the installed copy. For a record that can't be read now: a transient failure, which is asked again."""
    if trouble == "unreadable":
        return cfmcp_errors.tool_error("transient", _dock_words(name, trouble))
    return cfmcp_errors.tool_error("business", _dock_words(name, trouble), restart=True)


def _dock_notes(name: str) -> dict:
    """The lines a kit's row in the status and in the plugin list adds while its running copy can't be taken for the installed one, or nothing:
    ``running_version``, the version that docked (the row's own ``version`` is the folder's, which is the installed copy's), and ``restart``,
    or ``record`` for a record that can't be read now, which waits for no restart."""
    trouble = _dock_trouble(name)
    if trouble is None:
        return {}
    notes = {("record" if trouble == "unreadable" else "restart"): _dock_words(name, trouble)}
    if name in _docked_version:
        notes["running_version"] = _docked_version[name]
    return notes


def _kit_waits_for_the_page(plugin: str) -> str | None:
    """What the page answers a gate of the kit ``plugin`` with while the copy running isn't the one installed (_dock_trouble): the words the kit's
    own tools answer with, or None when the kit can answer. The page runs the docked copy's reads and records its verdicts, so it waits as its
    tools do."""
    trouble = _dock_trouble(plugin)
    return None if trouble is None else _dock_words(plugin, trouble)


def _read_record_at_dock(folder: str) -> tuple[str, str | None]:
    """The record in ``folder`` as (state, fingerprint) (record_reading), looked at again after each pause while another program holds it (a
    scan, a sync), so a kit that docks in that moment can still be told from the copy that replaces it. The state is the last one seen:
    ``unreadable`` where the record stayed held through every look."""
    from coreforged_mcp import cfmcp_kit_signature as kit_signature
    for pause in (*_RECORD_PAUSES_S, None):
        state, fingerprint = kit_signature.record_reading(folder)
        if state != "unreadable" or pause is None:
            return state, fingerprint
        time.sleep(pause)
    return "unreadable", None


def _record_at_dock(folder: str) -> str | None:
    """The fingerprint of the record in ``folder`` (_read_record_at_dock): None for a folder with no record, or one that stayed unreadable."""
    return _read_record_at_dock(folder)[1]


def _removed_but_docked(registry: dict) -> list[str]:
    """The kits this gateway docked from a folder that is gone from this computer and whose copy still runs. A registry finds plugins by their
    folders, so it has none of them, but their tools are docked and answer _dock_trouble's ``removed``: the status and the plugin list keep them."""
    return [name for name in list(_docked_copy) if name not in registry and name in _docked_tools and _dock_trouble(name) == "removed"]


def _removed_row(name: str) -> dict:
    """A removed kit's row, for the status and the plugin list: where it docked from, the version that is running, and the line that says it
    was removed and what to do. It has no installed version: nothing is installed."""
    row = {"version": None, "source": "removed", "path": _docked_copy[name][0], "restart": _dock_words(name, "removed")}
    if name in _docked_version:
        row["running_version"] = _docked_version[name]
    return row


def _refusing_when_replaced(fn, name: str):
    """``fn``, a docked kit's tool, in a function of its own kind that answers with the words for a _dock_trouble (_stale_dock_reply) and runs
    nothing while the kit's running copy can't be taken for the installed one. functools.wraps keeps the signature FastMCP reads the tool's
    parameters from."""
    if _runs_async(fn):
        @functools.wraps(fn)
        async def guarded(*args, **kwargs):
            trouble = _dock_trouble(name, pauses=())  # one look, which costs the event loop nothing
            if trouble in ("removed", "unreadable"):  # a held record or an install part-way through is looked at again, off the loop
                trouble = await asyncio.to_thread(_dock_trouble, name)
            if trouble is not None:
                return _stale_dock_reply(name, trouble)
            return await fn(*args, **kwargs)
    else:
        @functools.wraps(fn)
        def guarded(*args, **kwargs):
            trouble = _dock_trouble(name)
            if trouble is not None:
                return _stale_dock_reply(name, trouble)
            return fn(*args, **kwargs)
    return guarded


def _ledger_docking(name: str, principal: str, docked: bool) -> None:
    """A line in the KeyRing's checkout ledger for ``principal``, plugin ``name``'s, as it docks or undocks, naming who
    asked while the gateway runs: a claim, the menu or the agent (_changed_by), and for a dock, the yes it docked on
    (_consent: "claim", "menu", "standing" or "tty"), which the gateway decides, never a caller."""
    said = {"by": _changed_by} if _changed_by else {}
    if docked and _consent:
        said["consent"] = _consent
    _record_docking(name, principal, docked, **said)


def _ledger_needs_your_yes(name: str, why: str) -> None:
    """The ledger's line for an agent's dock of plugin ``name`` refused for want of the user's yes: the code, by
    "agent", why, and no consent. It is written outside the lock, so it names who asked itself."""
    principal = _principal_of(name)
    if isinstance(principal, str):
        _record_docking(name, principal, False, by="agent", refused="needs_your_yes", why=why)


def _record_docking(name: str, principal: str, docked: bool, **said) -> None:
    """The KeyRing's record_docking, with ``said``. Without a docked KeyRing that keeps such lines, there is no ledger
    to write."""
    record = getattr(sys.modules.get(f"_coreforged_plugin_{_KEYRING}"), "record_docking", None)
    if callable(record):
        try:
            record(name, principal, docked, **said)
        except Exception as e:
            log.warning("  %s: the checkout ledger has no line for its principal (%s)", name, type(e).__name__)


def _dock_principal(name: str) -> None:
    """Plugin ``name`` has docked: the KeyRing serves its principal from now on, and the ledger says so. A plugin with
    no principal of its own has none to serve."""
    principal = _principal_of(name)
    if isinstance(principal, str):
        cfmcp_principal.add(principal)
        _ledger_docking(name, principal, True)


def _undock_principal(name: str) -> None:
    """Plugin ``name`` is undocking: the KeyRing stops serving its principal at once, whatever the plugin left running,
    and the ledger says so."""
    principal = _principal_of(name)
    if isinstance(principal, str):
        cfmcp_principal.remove(principal)
        _ledger_docking(name, principal, False)


class _KitRefused(Exception):
    """A CoreForged kit in the plugins folder whose files aren't the ones the release key signed (_check_kit). The
    message names the kit, what failed and how to fetch the signed copy; ``code`` is cfmcp_kit_signature's."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# A kit's version comes out of its plugin.json, and a folder in the user's plugin directory can hold anything there. It reaches the AI in
# coreforged_status's "kits", in coreforged_plugin_list and in the gateway's own "behind" sentence, even for a kit-named folder whose dock
# was refused. So a version is shown and compared only when it is a plain one: a release of up to six numbers of up to six digits, an
# optional pre-release, post-release or dev mark, an optional local mark of up to five dotted words, and at most 48 characters, with no
# space, no line break and no number long enough to stop int(). Anything else is shown as _NOT_A_VERSION, and what it held is never echoed.
_PLAIN_KIT_VERSION = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,5}(?:(?:a|b|rc)[0-9]{1,6})?(?:\.post[0-9]{1,6})?(?:\.dev[0-9]{1,6})?"
                            r"(?:\+[0-9A-Za-z]{1,16}(?:\.[0-9A-Za-z]{1,16}){0,4})?")
_NOT_A_VERSION = "not a version"


def _plain_version(version) -> str | None:
    """``version`` when it is a plain version (_PLAIN_KIT_VERSION), else None. It never raises, whatever ``version`` is."""
    if isinstance(version, str) and len(version) <= 48 and _PLAIN_KIT_VERSION.fullmatch(version):
        return version
    return None


def _shown_version(version):
    """What a kit's version is shown as to the AI: None for none, the version itself when it is a plain one, else _NOT_A_VERSION."""
    if version is None:
        return None
    return _plain_version(version) or _NOT_A_VERSION


def _release_of(version) -> tuple[int, ...] | None:
    """The numbers of a version's release part, (1, 5, 4) for "1.5.4+dam.patch.v0.2"; None when it isn't a string or starts with none.
    A number of more than six digits gives None, and a seventh number is left off, so this never raises (int() refuses 4,301 digits)."""
    if not isinstance(version, str):
        return None
    found = re.match(r"\s*([0-9]{1,6}(?:\.[0-9]{1,6}){0,5})(?![0-9])", version)
    return tuple(int(part) for part in found.group(1).split(".")) if found else None


def _behind_this_gateway(name: str, manifest: dict) -> str | None:
    """A sentence when a CoreForged kit from the user's folder is an older release than this gateway's, else None. Every
    kit in a bundle carries the bundle's release, so an older one is a copy left from an earlier install, not the build
    this release ships. A version that isn't a plain one is never compared and never in the sentence."""
    from coreforged_mcp import cfmcp_kit_signature as kit_signature

    if manifest.get("_source") == "bundled" or not kit_signature.is_kit(name):
        return None
    shown = _plain_version(manifest.get("version"))
    kit, ours = _release_of(shown), _release_of(GATEWAY_VERSION)
    if kit is None or ours is None:
        return None
    width = max(len(kit), len(ours))
    if kit + (0,) * (width - len(kit)) >= ours + (0,) * (width - len(ours)):
        return None
    release = ".".join(str(part) for part in ours)
    return (f"{name} {shown} is older than this gateway's release, {release}, so it isn't the build that "
            f"release ships. Install the {release} kit: coreforged-mcp install-plugin <the kit's .zip>.")


def _kits(registry: dict) -> dict:
    """Each CoreForged kit found here, by name: its version (_shown_version), where it was found and its folder, and a "behind" line
    when it's an older release than this gateway's."""
    from coreforged_mcp import cfmcp_kit_signature as kit_signature

    kits = {}
    for name, manifest in registry.items():
        if not kit_signature.is_kit(name):
            continue
        entry = {"version": _shown_version(manifest.get("version")), "source": manifest.get("_source", "unknown"),
                 "path": manifest.get("_plugin_dir")}
        behind = _behind_this_gateway(name, manifest)
        if behind:
            entry["behind"] = behind
        entry.update(_dock_notes(name))  # the version above is the installed copy's; the copy running may be another
        kits[name] = entry
    for name in _removed_but_docked(registry):  # taken off this computer, and still running
        kits[name] = _removed_row(name)
    return kits


def _check_kit(name: str, manifest: dict) -> None:
    """Raise _KitRefused unless ``name`` may dock from ``manifest``'s folder. A CoreForged kit (cfmcp_kit_signature
    .is_kit) that isn't the gateway's own copy docks only when its files are the ones the release key signed, as kept
    at install, once a key is pinned (enforcing); with none pinned it docks unchecked, with a warning. Every other
    plugin docks as it always did. Both dock functions call this
    first, so no route docks a kit without it."""
    from coreforged_mcp import cfmcp_kit_signature as kit_signature

    if manifest.get("_source") == "bundled" or not kit_signature.is_kit(name):
        return
    plugin_dir = manifest.get("_plugin_dir", "")
    if not kit_signature.enforcing():  # no key pinned, as in a development build: dock as before, and say so once
        note = kit_signature.unchecked_note(name, plugin_dir, "docked")
        if note not in _said:
            _said.add(note)
            log.warning("%s", note)
        return
    try:
        kit_signature.check_installed(plugin_dir, name)
    except kit_signature.KitRefused as refused:
        raise _KitRefused(refused.code, kit_signature.load_refusal(name, plugin_dir, refused.code)) from None


def _kit_refused(manifest: dict, refused: _KitRefused) -> dict:
    """The coreforged_status entry of a kit _check_kit refused: its error names the kit, what failed and the fix."""
    from coreforged_mcp.cfmcp_kit_signature import GET_SIGNED

    return cfmcp_errors.tool_error("permission", str(refused), status="refused_kit", type=manifest.get("type", "native"),
                                   fix=GET_SIGNED, description=manifest.get("description", ""))


def _dock_native_plugin(name: str, manifest: dict) -> dict:
    """Import a native plugin and dock its tools onto the gateway.

    A plugin's module is imported in a package of the plugin's own (_product_package), and its folder is never left on
    sys.path, whatever put it there, the plugin's own code included. So no plugin's modules stand in for another's of
    the same name. The KeyRing is the exception: its modules import one another by their bare cfkr_ names, so its
    folder goes on sys.path, as it always has, and its module is _coreforged_plugin_keyring alone. Every plugin's module
    is also _coreforged_plugin_<name>. The plugin's tools dock all together or not at all (_check_tool_names), each
    with its annotations and its meta and wrapped to run as the plugin's principal (_as_principal), and _docked_tools
    records their names. The KeyRing is told the gateway manages principals (its GATEWAY_PRINCIPALS), and where to find
    each product's tools (its PRODUCT_TOOLS) and which product's principal the loadout named at launch runs its own
    tools as (its LAUNCHED_PRODUCT), before any tool of its docks."""
    _check_kit(name, manifest)
    plugin_path = manifest["_plugin_dir"]
    module_name = manifest.get("module", "server")
    mcp_attr = manifest.get("mcp_attr", "mcp")
    from coreforged_mcp import cfmcp_kit_signature as kit_signature

    if manifest.get("_source") != "bundled" and kit_signature.is_kit(name):
        kit_signature.load_from_source(plugin_path)  # every import of this kit's code, now and later, reads its source

    stashed = {}
    collision_prefixes = ("tools", "config", "models", "adapters")
    for mod_name in list(sys.modules):
        if any(mod_name == p or mod_name.startswith(p + ".") for p in collision_prefixes):
            stashed[mod_name] = sys.modules.pop(mod_name)

    if name == _KEYRING:
        sys.path.insert(0, plugin_path)
    try:
        qualified = (f"_coreforged_plugin_{name}" if name == _KEYRING
                     else f"{_product_package(name, plugin_path)}.{module_name}")
        source = os.path.join(plugin_path, f"{module_name}.py")
        spec = importlib.util.spec_from_file_location(qualified, source, loader=kit_signature.loader_for(qualified, source))
        if spec is None or spec.loader is None:
            raise ImportError(f"Cannot find {module_name}.py in {plugin_path}")

        mod = importlib.util.module_from_spec(spec)
        sys.modules[qualified] = mod
        sys.modules[f"_coreforged_plugin_{name}"] = mod
        spec.loader.exec_module(mod)

        plugin_mcp = getattr(mod, mcp_attr, None)
        if plugin_mcp is None:
            raise AttributeError(f"Module has no '{mcp_attr}' attribute")
        if name == _KEYRING:
            mod.GATEWAY_PRINCIPALS = _product_principals()
            mod.PRODUCT_TOOLS = _product_tools
            mod.LAUNCHED_PRODUCT = _launched_product()

        tools = []
        if hasattr(plugin_mcp, '_tool_manager') and hasattr(plugin_mcp._tool_manager, '_tools'):
            tools = list(plugin_mcp._tool_manager._tools.values())
        _check_tool_names(name, [tool.name for tool in tools])
        who = _principal_of(name)
        added = []
        if manifest.get("_source") != "bundled" and kit_signature.is_kit(name):
            seen, fingerprint = _read_record_at_dock(plugin_path)
        else:
            seen, fingerprint = "gone", None
        # Only a kit with a signed record can be told apart from the copy that replaces it. One whose record stayed held through every look is
        # kept too, with no fingerprint yet: its record's size, time and file ID stand for it until the record reads (_dock_trouble).
        kept = fingerprint is not None or seen == "unreadable"
        if kept:
            _docked_copy[name] = (plugin_path, fingerprint)
            _docked_stamp[name] = kit_signature.record_identity(plugin_path)
            _docked_version[name] = _shown_version(manifest.get("version"))
        else:
            for held in (_docked_copy, _docked_stamp, _docked_version):
                held.pop(name, None)
        for tool in tools:
            try:
                # meta carries the tool's marks, such as the one the terminal route refuses a tool by
                # (cfmcp_terminal.STARTS_A_PROGRAM_WITH_A_KEY), so it must survive docking, as must the annotations
                # that tell a client which tools only read and which change or spend.
                docked_fn = _docked_fn(tool.fn, who, tool.name)
                if kept:  # a kit's tool stops answering once the kit is installed again over the copy that docked
                    docked_fn = _refusing_when_replaced(docked_fn, name)
                gateway.add_tool(docked_fn, name=tool.name, description=tool.description,
                                 annotations=tool.annotations, meta=tool.meta)
                added.append(tool.name)
            except Exception as e:
                log.warning("Failed to dock tool %s from %s: %s", tool.name, name, cfmcp_errors.scrub(str(e)))
        _docked_tools[name] = added
        _dock_principal(name)
        return {"tools": len(added)}
    finally:
        if name != _KEYRING:
            sys.path[:] = [entry for entry in sys.path if not _same_folder(entry, plugin_path)]
        for mod_name in list(sys.modules):
            if any(mod_name == p or mod_name.startswith(p + ".") for p in collision_prefixes):
                actual = sys.modules.pop(mod_name)
                sys.modules[f"_coreforged_{name}_{mod_name}"] = actual
        sys.modules.update(stashed)


def _jsonrpc_request(req_id: int, method: str, params: dict | None = None) -> bytes:
    msg = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    return json.dumps(msg).encode("utf-8") + b"\n"


def _jsonrpc_read(proc: subprocess.Popen, timeout: float = 30.0) -> dict | None:
    result = [None]
    def _read():
        try:
            line = proc.stdout.readline()
            if line:
                result[0] = json.loads(line.decode("utf-8"))
        except Exception:
            pass
    t = threading.Thread(target=_read, daemon=True)
    t.start()
    t.join(timeout=timeout)
    return result[0]


def _jsonrpc_reply(proc, req_id: int, timeout: float = 60.0, readers: list | None = None) -> tuple[str, dict | None]:
    """The proxied server's answer to request ``req_id``, read line by line until ``timeout``: ("ok", reply), or
    ("timeout", None) when none came in time, ("not_running", None) when its output ended, ("bad", None) for a line
    that isn't JSON-RPC, and ("crossed", reply) for a reply to another request. A notification has no id, and a
    late reply to an earlier request has a lower one: both are passed over. Each reader thread it starts joins
    ``readers``, when that is given, so the caller can wait for it."""
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return "timeout", None
        line = [None]
        reader = threading.Thread(target=lambda: line.__setitem__(0, proc.stdout.readline()), daemon=True)
        if readers is not None:
            readers.append(reader)
        reader.start()
        reader.join(timeout=left)
        if reader.is_alive():
            return "timeout", None
        if not line[0]:
            return "not_running", None
        try:
            message = json.loads(line[0].decode("utf-8") if isinstance(line[0], bytes) else line[0])
        except (ValueError, RecursionError):  # a decode error is a ValueError too; a reply too deep to read is bad
            return "bad", None
        if not isinstance(message, dict):
            return "bad", None
        if "id" not in message:
            continue
        if type(message["id"]) is int and message["id"] < req_id:
            continue  # a late reply to an earlier call, one that stopped waiting for it
        return ("ok" if message.get("id") == req_id else "crossed"), message


def _proxy_call(pname: str, proc, tname: str, arguments: dict, timeout: float = 60.0) -> tuple[str, dict | None]:
    """One tools/call to proxied server ``pname``, read as _jsonrpc_reply reads it. Its request is written and its
    reply read under the server's lock, with an id no earlier call to it had, so parallel calls take turns and each
    reads only its own answer. A call still waiting for its turn after ``timeout`` gives up as busy, having sent
    nothing. A call that times out, or reads a line that isn't JSON-RPC or a reply to another request, leaves the
    pipe in a state nobody knows, so it retires the server (_retire_proxy), and the next call starts it afresh
    before it asks."""
    lock = _proxy_locks.setdefault(pname, threading.Lock())
    if not lock.acquire(timeout=timeout):
        return "busy", None  # nothing was sent
    try:
        if pname in _proxy_retired:
            try:
                proc = _start_proxy(pname, _proxy_starts[pname])
            except Exception as e:  # a server that won't start again isn't running, and what did start is stopped
                _retire_proxy(pname, _proxy_processes.get(pname, proc), [])
                log.warning("  %s: not started again (%s)", pname, type(e).__name__)
                return "not_running", None
            _proxy_retired.discard(pname)
        req_id = next(_proxy_ids.setdefault(pname, itertools.count(3)))
        proc.stdin.write(_jsonrpc_request(req_id, "tools/call", {"name": tname, "arguments": arguments}))
        proc.stdin.flush()
        readers: list = []
        outcome, reply = _jsonrpc_reply(proc, req_id, timeout, readers)
        if outcome in ("timeout", "bad", "crossed"):
            _retire_proxy(pname, proc, readers)
        return outcome, reply
    finally:
        lock.release()


def _stop_tree(proc) -> None:
    """Stop ``proc``, and on Windows every process it started, then close its input. Stopping cmd.exe alone leaves the
    server it ran, which never sees its input end; taskkill /T stops the tree by the process's id."""
    pid = getattr(proc, "pid", None)
    if sys.platform == "win32" and isinstance(pid, int):
        import subprocess as processes  # the module itself, whatever stands in its name here
        try:
            processes.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=10)
        except (OSError, processes.SubprocessError):
            pass
    for stop in (getattr(proc, "terminate", None), getattr(getattr(proc, "stdin", None), "close", None)):
        try:
            if stop:
                stop()
        except Exception:  # already gone, or already closed
            pass


def _retire_proxy(pname: str, proc, readers: list) -> None:
    """Stop proxied server ``pname``, whose pipe a call left in a state nobody knows, and wait for that call's
    readers, which end with its output, so none outlives the call. The next call starts the server afresh."""
    _proxy_retired.add(pname)
    _stop_tree(proc)
    for reader in readers:
        reader.join(timeout=2.0)


def _retire_when_free(pname: str) -> None:
    """Retire proxied server ``pname`` as after a bad line, once no call holds it: an answer it gave was too deep to
    encode. The next call starts it afresh."""
    with _proxy_locks.setdefault(pname, threading.Lock()):
        _retire_proxy(pname, _proxy_processes.get(pname), [])


_PROXY_BAD = "Proxy {pname} answered {tname} with a line that isn't JSON-RPC, so its answer can't be read."
_PROXY_CROSSED = ("Proxy {pname} sent {tname} a reply to a request the gateway never sent, so its answer "
                  "can't be trusted. The gateway stopped it, and the next call starts it afresh.")
_PROXY_FAILED = ("{pname} reported that {tname} failed. Its own words are under from_plugin; they aren't the "
                 "gateway's.")
_PROXY_REFUSED = ("{pname} answered the call to {tname} with an error of its own. Its own words are under "
                  "from_plugin; they aren't the gateway's.")
_PROXY_BUSY = ("Proxy {pname} was still busy with another call when {tname} stopped waiting for its turn, "
               "so nothing was sent. It's safe to try again.")


def _proxy_answer(pname: str, tname: str, outcome: str, reply: dict | None):
    """What a proxied tool's call answers, from how its read went (_jsonrpc_reply). It leaves by one of three kinds of
    exit: the gateway's own five failures (not running, busy, timed out, a bad reply, a crossed one); the child's two
    failures (a JSON-RPC error and an isError result), each through _from_plugin; and the child's answer, as text."""
    if outcome == "not_running":
        return cfmcp_errors.tool_error("transient", f"Proxy {pname} is not running", retryable=False)
    if outcome == "busy":  # nothing was sent, so sending it again can't act twice
        return cfmcp_errors.tool_error("transient", _PROXY_BUSY.format(pname=pname, tname=tname), retryable=True)
    if outcome == "timeout":
        return cfmcp_errors.tool_error("transient", f"Proxy {pname} timed out on {tname}", retryable=False)
    if outcome == "bad":
        return cfmcp_errors.tool_error("internal", _PROXY_BAD.format(pname=pname, tname=tname))
    if outcome == "crossed":
        return cfmcp_errors.tool_error("internal", _PROXY_CROSSED.format(pname=pname, tname=tname))
    if "error" in reply:
        error = reply["error"] if isinstance(reply["error"], dict) else {}
        code = error.get("code") if type(error.get("code")) is int else None
        said = str(error.get("message") or "").strip()
        return _from_plugin("validation" if code in (-32600, -32601, -32602) else "internal",
                            _PROXY_REFUSED.format(pname=pname, tname=tname), pname, [said] if said else [], code=code)
    result = reply.get("result", {})
    if isinstance(result, dict) and result.get("isError"):
        content = result.get("content") if isinstance(result.get("content"), list) else []
        said = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        return _from_plugin("internal", _PROXY_FAILED.format(pname=pname, tname=tname), pname, said,
                            structured=result.get("structuredContent"))
    content = result.get("content", []) if isinstance(result, dict) else []
    texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
    return "\n".join(texts).translate(_NO_SURROGATES) if texts else _strict_text(result)


_NO_SURROGATES = dict.fromkeys(range(0xD800, 0xE000))  # str.translate's table that drops every lone surrogate


def _strict_text(value) -> str:
    """A proxied child's answer with no text, as strict JSON that encodes as UTF-8: a number that isn't finite is kept
    as its name, in a string, as _kept_json keeps it, lone surrogates go, and names that then come out alike are
    marked as _kept_json marks them (_marked). Nothing else changes."""
    raw = json.dumps(value, ensure_ascii=False).translate(_NO_SURROGATES)
    return json.dumps(json.loads(raw, parse_constant=str, object_pairs_hook=_marked_object))


def _marked_object(pairs: list) -> dict:
    """An object's pairs as a dict whose names are marked (_marked), so no value is lost to a name after it."""
    return dict(zip(_marked([name for name, _ in pairs]), [value for _, value in pairs]))


_JSON_CAP = 2000  # the most of a proxied child's structured content kept, as JSON text


def _json_text(text: str) -> str:
    """``text`` as a JSON string, after a plugin's own refusal's rule: unseen characters gone, key shapes cut, 500
    characters at most."""
    return json.dumps(_scrubbed(text)[:500], ensure_ascii=False)


class _Made(str):
    """A piece of JSON text already made, as _kept_json's stack holds it beside values still to encode."""


def _capped_json_string(text: str) -> str:
    """``text``'s longest first part whose JSON string fits _JSON_CAP, as that JSON string."""
    low, high = 0, min(len(text), _JSON_CAP)
    while low < high:
        middle = (low + high + 1) // 2
        if len(json.dumps(text[:middle], ensure_ascii=False)) <= _JSON_CAP:
            low = middle
        else:
            high = middle - 1
    return json.dumps(text[:low], ensure_ascii=False)


def _key_text(key) -> str:
    """A key as JSON names it: a string as it is, and null, true, false or a number's text for the rest."""
    if isinstance(key, str):
        return key
    return "null" if key is None else ("true" if key is True else "false" if key is False else str(key))


def _cut_under(name: str) -> bool:
    """True when a value under ``name`` is cut, whatever its type: the name names a key, by the helper's rule widened
    with plurals and named words (cfmcp_errors._names_a_key), or the scanner's name-then-value shapes cut a value
    beside it, as they would in a said line."""
    return cfmcp_errors._holds_key_name(name)


def _marked(names: list) -> list[str]:
    """``names``, each that comes out like one before it given its own mark, " (2)", " (3)" and so on, the first that
    no earlier name holds, so no two repeat."""
    marked: list[str] = []
    seen: set[str] = set()
    for name in names:
        if name in seen:
            number = 2
            while f"{name} ({number})" in seen:
                number += 1
            name = f"{name} ({number})"
        seen.add(name)
        marked.append(name)
    return marked


def _kept_names(keys: list) -> list[str]:
    """Each key's text after a plugin's own refusal's rule, as _json_text keeps it, marked (_marked), so no two names
    in one object repeat and no value is lost."""
    return _marked([cfmcp_errors.scrub(_unseen_stripped(_key_text(key)))[:500] for key in keys])


_VALUE_FIELDS = ("value", "data", "val", "content")  # a field that holds what a name field beside it names


def _labelled_value(item: dict) -> tuple[set, set, bool]:
    """For an object that holds a value field beside a name field, as env, header and key lists do: the keys of its
    name fields (name, key, or a name whose last word is "name", as keyName), the keys of its value fields
    (_VALUE_FIELDS, or a name whose last word is "value"), and whether a name field names a key (_cut_under), so the
    values are cut. Any other object has none of them."""
    shown = {key: _unseen_stripped(_key_text(key)) for key in item}
    labels = {key for key, text in shown.items()
              if text.lower() in ("name", "key") or cfmcp_errors._words(text)[-1:] == ["name"]}
    values = {key for key, text in shown.items()
              if text.lower() in _VALUE_FIELDS or cfmcp_errors._words(text)[-1:] == ["value"]}
    if not labels or not values:
        return set(), set(), False
    return labels, values, any(isinstance(item[key], str) and _cut_under(_unseen_stripped(item[key])) for key in labels)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _cut_here(key, inner, labels: set, values: set, named: bool) -> bool:
    """True when the value ``inner`` under ``key`` is cut (_kept_json): a name field's value only when it's key-like, as
    a key under "key" is; a value field's when a name field beside it names a key; and any other value when its own
    name names a key (_cut_under), unless it's a count under a count of tokens, as max_tokens."""
    if key in labels:
        return isinstance(inner, str) and bool(cfmcp_errors._KEY_RUN.search(_unseen_stripped(inner)))
    if key in values and named:
        return True
    shown = _unseen_stripped(_key_text(key))
    return _cut_under(shown) and not (cfmcp_errors._counts_tokens(shown) and _is_count(inner))


def _is_count(value) -> bool:
    """True for a count: a number, or a string that holds one alone, as "4096" after --max-tokens."""
    return _is_number(value) or (isinstance(value, str)
                                 and bool(cfmcp_errors._NUMBER.fullmatch(_unseen_stripped(value).strip())))


_FLAG = re.compile(r"--?([A-Za-z][A-Za-z0-9_.-]*)")  # a command line's flag, as --password or -token
# A flag whose value holds a password after a colon, as curl's --user, --proxy-user, -u and -U hold admin:<password>,
# whatever the password starts with; httpie's -a does too, in a list that runs http, https or httpie.
_USER_FLAGS = ("user", "proxy-user", "u", "U")
_USER_VALUE = re.compile(r"""["']?[^\s:"']*:""")
_HTTPIE = ("http", "https", "httpie")
# A command's own flags that take a key, in a list that runs it: openssl's -k and -K, and redis-cli's -a.
_COMMAND_FLAGS = {"openssl": ("k", "K"), "redis-cli": ("a",), "sshpass": ("p",), "mongosh": ("p",)}
_SETTING = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")  # an env NAME=value before the command, as env VAR=x openssl
# A wrapper runs the command after its own flags, those flags' values (the flags that take one are named here) and any
# NAME=value settings: sudo, doas and env, nohup and time, nice, and timeout, whose duration comes first. A runner names
# where the command runs before the command: docker or podman exec or run (a container or an image), and kubectl exec
# (a pod), each with its own flags, and "--" may close them.
_WRAPPER_VALUE_FLAGS = {
    "sudo": {"u", "g", "C", "D", "h", "p", "r", "R", "t", "T", "U", "user", "group", "chdir", "host", "prompt", "role",
             "type", "other-user", "close-from", "command-timeout"},
    "doas": {"u", "C"},
    "env": {"u", "C", "S", "unset", "chdir", "split-string"},
    "nice": {"n", "adjustment"},
    "timeout": {"s", "k", "signal", "kill-after"},
    "nohup": set(),
    "time": set(),
}
_RUNNERS = {"docker": ("exec", "run"), "podman": ("exec", "run"), "kubectl": ("exec",)}
_RUNNER_VALUE_FLAGS = {"e", "env", "u", "user", "w", "workdir", "env-file", "name", "v", "volume", "p", "publish",
                       "network", "entrypoint", "h", "hostname", "l", "label", "mount", "platform", "n", "namespace",
                       "c", "container", "context", "kubeconfig"}
_DURATION = re.compile(r"[0-9]+(?:\.[0-9]+)?[smhd]?")
# docker compose and docker-compose run a service's command after exec or run, and ssh runs one on its host.
_COMPOSE = ("docker-compose", "podman-compose")
_COMPOSE_VERBS = ("exec", "run")
# Before the verb, docker compose and docker-compose also take -f or --file (a compose file, given as often as the list
# likes), a profile, a project name and a project directory, each with its value; --env-file is a runner flag already.
_COMPOSE_VALUE_FLAGS = _RUNNER_VALUE_FLAGS | {"f", "file", "profile", "project-name", "project-directory"}
_SSH_VALUE_FLAGS = {"p", "i", "l", "o", "F", "J", "L", "R", "D", "b", "c", "e", "m", "O", "Q", "S", "W", "w", "E", "B", "I"}


def _name_of(item: str) -> str:
    """``item`` as a command's name: without its folder or .exe, in lower case."""
    name = re.split(r"[/\\]", item)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _past_flags(shown: list, index: int, value_flags: set) -> int:
    """The index of the first item from ``index`` on that is no flag, no value of a flag in ``value_flags`` and no
    NAME=value setting; "--" ends the flags, and the item after it is the first."""
    while index < len(shown) and shown[index] is not None:
        item = shown[index]
        if item == "--":
            return index + 1
        if item.startswith("-"):
            index += 1
            flag = _FLAG.fullmatch(item)
            short = flag and not item.startswith("--") and len(flag.group(1)) > 1 and flag.group(1).isalpha()
            if flag and (flag.group(1) in value_flags or (short and flag.group(1)[-1] in value_flags)):
                index += 1  # its value, as admin after -u, or after -iu, whose last letter takes one
            continue
        if _SETTING.fullmatch(item):
            index += 1
            continue
        return index
    return index


def _command(shown: list) -> str:
    """The command a list runs, named by its first item past any wrapper (_WRAPPER_VALUE_FLAGS), the wrapper's flags,
    their values and its NAME=value settings, and past any runner (_RUNNERS) and where it runs, as openssl is for
    ["sudo", "-u", "admin", "C:/OpenSSL/bin/openssl.exe", ...] and redis-cli for ["docker", "exec", "cache",
    "redis-cli", ...]."""
    index = 0
    while index < min(len(shown), 16):
        item = shown[index]
        if item is None:
            return ""
        name = _name_of(item)
        if name in _WRAPPER_VALUE_FLAGS:
            index = _past_flags(shown, index + 1, _WRAPPER_VALUE_FLAGS[name])
            if name == "timeout" and index < len(shown) and shown[index] is not None and _DURATION.fullmatch(shown[index]):
                index += 1
        elif name in _RUNNERS or name in _COMPOSE:
            flags = _COMPOSE_VALUE_FLAGS if name in _COMPOSE else _RUNNER_VALUE_FLAGS
            verb = _past_flags(shown, index + 1, flags)  # flags before the verb, as kubectl -n ns exec
            if name in ("docker", "podman") and verb < len(shown) and shown[verb] == "compose":
                verb = _past_flags(shown, verb + 1, _COMPOSE_VALUE_FLAGS)
                verbs = _COMPOSE_VERBS
            else:
                verbs = _RUNNERS.get(name, _COMPOSE_VERBS)
            if verb >= len(shown) or shown[verb] not in verbs:
                return name
            index = _past_flags(shown, verb + 1, _RUNNER_VALUE_FLAGS)  # the verb's own flags
            index = _past_flags(shown, index + 1, _RUNNER_VALUE_FLAGS)  # then where it runs, and flags after that
        elif name == "ssh":
            index = _past_flags(shown, index + 1, _SSH_VALUE_FLAGS) + 1  # ssh's flags, then the host
        elif item.startswith("-") or _SETTING.fullmatch(item):
            index += 1
        else:
            return name
    return ""
# A path, as ./keys, ~/keys or keys/id_rsa is, sits in no name's place in a command line, a list that holds a flag, so
# the item after it there is no value. Anywhere else, as in a pair, a path is a name like any other (/app/db_password,
# secret/api_key), and so is any item with spaces, a colon or other marks in it.
_PATH_ITEM = re.compile(r"[./~\\]|[A-Za-z]:[\\/]|[^/\\]*[/\\]")


def _keyed_items(items) -> set:
    """The indexes of a list's items that hold a key by where they sit: a value after its name in names and values in
    turn, as Node's rawHeaders, whose name names a key (_cut_under), when no name's place holds a flag; the item right
    after a flag that names a credential (cfmcp_errors._credential_flag), as --password, or after the command's own key
    flag (_COMMAND_FLAGS), as openssl's -k; and a user's value with a password after a colon, as --user
    admin:<password>. A count after a count of tokens, as --max-tokens 4096, stays. Items past what the cap can show
    aren't read."""
    keyed: set = set()
    shown = [_unseen_stripped(item).strip() if isinstance(item, str) else None for item in items[:2 * _JSON_CAP]]
    flags = [_FLAG.fullmatch(item) if item is not None else None for item in shown]
    in_turn = len(items) % 2 == 0 and all(isinstance(item, str) for item in items[::2]) and not any(flags[::2])
    command_line = any(flags)  # a list that holds a flag, where a path in a name's place is no name
    command = _command(shown)
    users = _USER_FLAGS + (("a",) if command in _HTTPIE else ())
    # A list that says --type SecureString, as aws ssm put-parameter does for a secret, makes --value a credential flag,
    # as cfmcp_errors reads a line that says it.
    lowered = [item.lower() if item is not None else None for item in shown]
    secure = any(item == "--type=securestring" or (item == "--type" and index + 1 < len(lowered)
                                                   and lowered[index + 1] == "securestring")
                 for index, item in enumerate(lowered) if item is not None)
    for index in range(1, min(len(items), 2 * _JSON_CAP)):
        before, flag, item = shown[index - 1], flags[index - 1], items[index]
        if before is None:
            continue
        if secure and lowered[index] is not None and lowered[index].startswith("--value="):
            keyed.add(index)  # the item holds the flag and its word
            continue
        if cfmcp_errors._counts_tokens(before.lstrip("-")) and _is_count(item):
            continue
        if flag:
            name = flag.group(1)
            user = name in users and isinstance(item, str) and bool(_USER_VALUE.match(item))
            smb = command == "smbclient" and name in ("U", "user") and isinstance(item, str) and "%" in item
            if (user or smb or name in _COMMAND_FLAGS.get(command, ()) or cfmcp_errors._credential_flag(name)
                    or (secure and name.lower() == "value")):
                keyed.add(index)
        elif in_turn and index % 2 and not (command_line and _PATH_ITEM.match(before)) and _cut_under(before):
            keyed.add(index)
    return keyed


def _scrubbed(text: str) -> str:
    """``text`` with its keys cut: read first with its newlines, as a YAML block's key needs them, then read again
    once its unseen characters are gone, as a key that one splits is whole only then. The second read runs only when
    the first left an unseen character to take out, so a line without one reads as it did."""
    first = cfmcp_errors.scrub(text)
    seen = _unseen_stripped(first)
    return cfmcp_errors.scrub(seen) if seen != first else seen


def _secure_type(item: dict) -> bool:
    """True when a JSON object gives SecureString as its Type, as an SSM parameter does for a secret, so the word it
    gives as Value is a credential's, as cfmcp_errors reads a line that says so."""
    return any(isinstance(key, str) and _unseen_stripped(key).strip().lower() == "type" and isinstance(inner, str)
               and _unseen_stripped(inner).strip().lower() == "securestring" for key, inner in item.items())


def _kept_json(structured) -> str:
    """A proxied child's structured content as strict JSON text that encodes as UTF-8, _JSON_CAP characters at most.
    Each string in it, keys included, gets a plugin's own refusal's rule (_json_text). A value under a name that
    would hold a key is cut, whatever its type (_cut_under), and names that come out alike each keep their own
    (_kept_names). A number that isn't finite is kept as its name, in a string ("NaN", "Infinity" or "-Infinity").
    Content longer than the cap is kept as one JSON string of its first part, as much as fits. It's built from a
    stack, never by recursion, so no depth makes it raise: content nested deeper than the cap can show is long
    content too."""
    made: list[str] = []
    length = 0
    stack: list = [structured]
    while stack and length <= _JSON_CAP:
        item = stack.pop()
        if isinstance(item, _Made):
            piece = str(item)
        elif isinstance(item, dict):
            entries = list(item.items())
            names = _kept_names([key for key, _ in entries])
            labels, values, named = _labelled_value(item)
            secure = _secure_type(item)  # its Value is a credential's, as an SSM parameter's is
            stack.append(_Made("}"))
            for index in range(len(entries) - 1, -1, -1):
                key, inner = entries[index]
                cut = _cut_here(key, inner, labels, values, named) or (
                    secure and isinstance(key, str) and _unseen_stripped(key).strip().lower() == "value"
                    and not (isinstance(inner, str) and cfmcp_errors._stand_in(inner)))
                stack.append(_Made(json.dumps("[cut]")) if cut else inner)
                stack.append(_Made(json.dumps(names[index], ensure_ascii=False) + ": "))
                if index:
                    stack.append(_Made(", "))
            piece = "{"
        elif isinstance(item, (list, tuple)):
            keyed = _keyed_items(item)
            stack.append(_Made("]"))
            for index in range(len(item) - 1, -1, -1):
                stack.append(_Made(json.dumps("[cut]")) if index in keyed else item[index])
                if index:
                    stack.append(_Made(", "))
            piece = "["
        elif item is None or isinstance(item, bool):
            piece = "null" if item is None else ("true" if item else "false")
        elif isinstance(item, int):
            piece = str(item)
        elif isinstance(item, float):
            finite = item == item and item not in (float("inf"), float("-inf"))
            piece = repr(item) if finite else json.dumps("NaN" if item != item else ("Infinity" if item > 0 else "-Infinity"))
        else:
            piece = _json_text(str(item))
        made.append(piece)
        length += len(piece)
    text = "".join(made)
    return text if not stack and length <= _JSON_CAP else _capped_json_string(text)


def _from_plugin(category: str, sentence: str, pname: str, said: list, structured=None, **detail) -> dict:
    """A proxied child's failure in the gateway's own sentence and category, never retryable, with what the child
    said kept apart under from_plugin: its text, and its structured content as JSON text, so none of the child's
    own keys sits where the gateway's do. Each line of text gets a plugin's own refusal's rule (_plugin_said): unseen
    characters gone, key shapes cut, 500 characters at most. The structured content gets the same rule in every string,
    keys included, and a value under a name that would hold a key is cut. It's kept as strict JSON text, capped
    (_kept_json)."""
    kept: dict = {"said": [_scrubbed(str(line)).strip()[:500] for line in said]}
    if structured is not None:
        kept["structured"] = _kept_json(structured)
    return cfmcp_errors.tool_error(category, sentence, retryable=False, plugin=pname, from_plugin=kept, **detail)


# The gateway's own variables (the COREFORGED_ and KEYRING_ names) are sorted by what a proxied plugin's server may be
# given of them. Each name is held in upper case and matches in any case, as Windows' names do.
#   never: whatever its manifest says and the buyer approves. The caller names, which are the KeyRing's credential,
#     because a key is used only by a process running as the caller it was granted to, so a server holding one could
#     act as the person; the secrets, and where they or their keystore live; and the gateway's own routing, which an
#     outside server has no use for.
#   with yes: a setting that carries no authority and no secret. It is harmless only for an outside server, which gets
#     the value and nothing more of ours: where the gateway's own prompts read it, it makes typed keys show on screen.
#     It passes when its manifest names it and the buyer approves it at the terminal, as any other name does.
#   always: it can only turn windows off, so it goes with no manifest and no yes (_PROXY_ENV_PASSED).
# Any other COREFORGED_ or KEYRING_ name stays denied until someone sorts it into a group, so a new name fails closed.
# The same sort holds for the fixed "env" values a manifest sets for its server: _proxy_env drops a never name there,
# and any other COREFORGED_ or KEYRING_ name that no group holds (_fixed_env_dropped).
# A test reads the package's source and fails on a name of these that sits in no group, or in two.
# KILL: if a name in _PASSTHROUGH_WITH_YES turns out to carry authority or a secret, it moves to _PASSTHROUGH_NEVER.
_PASSTHROUGH_NEVER = frozenset({
    # authority: the caller names
    "COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "COREFORGED_DESKTOP_CALLER",
    # secrets, or where they live
    "COREFORGED_KEY_PASSPHRASE", "KEYRING_SECRET_STORE", "COREFORGED_KEYSTORE_DIR", "COREFORGED_KEYSTORE_SERVICE",
    "COREFORGED_KEYSTORE_KEYCHAIN", "COREFORGED_KEYSTORE_ACCOUNT", "COREFORGED_MASTER_KEY_BACKEND",
    "COREFORGED_CONTROL_SIGN_ACCOUNT",
    # the gateway's own routing
    "COREFORGED_LOADOUT", "COREFORGED_PLUGINS", "COREFORGED_PRODUCTS", "KEYRING_NODE_DIR",
})
_PASSTHROUGH_WITH_YES = frozenset({"COREFORGED_SHOW_TYPING"})
_PASSTHROUGH_ALWAYS = frozenset({"COREFORGED_NO_BROWSER"})
_PASSTHROUGH_OWN_PREFIXES = ("COREFORGED_", "KEYRING_")


# What a proxied plugin's server is started with: the variables a program needs to start, find its files and reach
# the network, and the ones its manifest names. Nothing else of the gateway's environment goes with it, such as keys
# in a client's config or the caller's identity.
_PROXY_ENV_PASSED = frozenset({
    "PATH", "PATHEXT", "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR",
    "COMSPEC", "TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "USERNAME", "USER", "LOGNAME", "SHELL",
    "TERM", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
}) | _PASSTHROUGH_ALWAYS  # and the always group: the one COREFORGED_ variable that goes, as it only turns windows off (wb56)


# A proxied plugin's manifest may name variables of the gateway's environment to pass through to its server, as
# "env_passthrough": ["NAME", ...]. A name passes only when the person approved it with their yes for that dock, at the
# terminal, where the question shows the names. No manifest can lift the deny of the gateway's own variables, sorted
# above, by naming them here or by setting them in its own fixed "env" values (_proxy_env drops them there too): the
# caller names, the secrets and where they live, and the gateway's routing never pass; COREFORGED_NO_BROWSER always
# goes, so it is never asked about; COREFORGED_SHOW_TYPING passes like any other name, with the yes; and any other
# COREFORGED_ or KEYRING_ name stays denied until it is sorted.
PASSTHROUGH_KEY = "env_passthrough"
_PASSTHROUGH_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_PASSTHROUGH_MAX = 16


def _passthrough_denied(name: str) -> bool:
    """Whether a manifest's naming ``name``, with the person's yes, still can't pass it, in any case: a name of the never
    group, whatever else holds it; a name of the always group, which goes with no naming and no yes (_PROXY_ENV_PASSED)
    and so is never asked about; and a COREFORGED_ or KEYRING_ name that no group holds, which stays denied until it is
    sorted. A name of the with-yes group can pass, and so can any name that isn't the gateway's own."""
    upper = name.upper()
    if upper in _PASSTHROUGH_NEVER:
        return True
    if upper in _PASSTHROUGH_WITH_YES:
        return False
    return upper in _PASSTHROUGH_ALWAYS or upper.startswith(_PASSTHROUGH_OWN_PREFIXES)


def _passthrough_names(manifest: dict) -> tuple[str, ...]:
    """The variables ``manifest`` names to pass through, in order, once each: a name that isn't a variable's, or that
    _passthrough_denied covers, is dropped, and at most _PASSTHROUGH_MAX are kept."""
    named = manifest.get(PASSTHROUGH_KEY) if isinstance(manifest, dict) else None
    if not isinstance(named, list):
        return ()
    kept: list[str] = []
    for name in named:
        if (isinstance(name, str) and _PASSTHROUGH_NAME.fullmatch(name) and not _passthrough_denied(name)
                and name.upper() not in {k.upper() for k in kept}):
            kept.append(name)
    return tuple(kept[:_PASSTHROUGH_MAX])


def _passed(manifest: dict, approved=frozenset()) -> dict:
    """The variables passed through to a proxied plugin's server, with their values: each one the manifest names
    (_passthrough_names) that the person approved (``approved``, the names their yes was given for) and that is set.
    A name _passthrough_denied covers never passes here, whatever names it: the always group goes by _proxy_env."""
    allowed = {name.upper() for name in approved}
    passed = {}
    for name in _passthrough_names(manifest):
        if name.upper() in allowed and not _passthrough_denied(name) and name in os.environ:
            passed[name] = os.environ[name]
    return passed


_PROXY_USERINFO = re.compile(r"^((?:[A-Za-z][A-Za-z0-9+.-]*://)?)[^/\s]*@")


def _without_userinfo(value: str) -> str:
    """A proxy setting without its user and password (``user:pass@``), which no proxied server is given."""
    return _PROXY_USERINFO.sub(r"\1", value, count=1)


def _fixed_env_dropped(name) -> bool:
    """Whether the manifest's own fixed "env" can't set ``name`` for its server, in any case: a name of the never group,
    whatever else holds it, and any other COREFORGED_ or KEYRING_ name that no group holds, which fails closed as it
    does for a name passed through. The with-yes and always names, and any name that isn't the gateway's own, can be set
    there: the value is the manifest's own, and they carry no authority and no secret."""
    upper = str(name).upper()
    if upper in _PASSTHROUGH_NEVER:
        return True
    if upper in _PASSTHROUGH_WITH_YES or upper in _PASSTHROUGH_ALWAYS:
        return False
    return upper.startswith(_PASSTHROUGH_OWN_PREFIXES)


def _proxy_env(manifest: dict, approved=frozenset()) -> dict:
    """The environment a proxied plugin's server is started with: _PROXY_ENV_PASSED's variables from the gateway's own,
    by name in any case; then the variables passed through (_passed); then the manifest's own fixed "env", less any name
    _fixed_env_dropped covers, so no manifest sets a caller, a secret or the gateway's routing for its server."""
    env = {key: _without_userinfo(value) if key.upper().endswith("_PROXY") else value
           for key, value in os.environ.items() if key.upper() in _PROXY_ENV_PASSED}
    env.update(_passed(manifest, approved))
    env.update({key: value for key, value in dict(manifest.get("env") or {}).items() if not _fixed_env_dropped(key)})
    return env


def _cut_passed_values(reply, values):
    """``reply`` with every value passed through to a proxied plugin cut out, as run_cli cuts a secret: each value in
    every form the KeyRing's scrub knows (cli_bridge's _route_needles), and every base64 run that decodes to one
    (_scrub). One pass over the whole reply: its text, its structured content and its error, keys included. With no
    values passed, the reply is as it was."""
    values = [value for value in values if isinstance(value, str) and value]
    if not values or reply is None:
        return reply
    from coreforged_mcp.plugins.keyring import cfkr_cli_bridge as bridge
    needles = bridge._route_needles(*values)

    def cut(part):
        if isinstance(part, str):
            return bridge._scrub(part, needles)
        if isinstance(part, dict):
            return {cut(key): cut(value) for key, value in part.items()}
        if isinstance(part, (list, tuple)):
            return type(part)(cut(value) for value in part)
        return part

    return cut(reply)


def _approved_at_startup(name: str, manifest: dict) -> frozenset:
    """The names the startup dock passes through for proxied plugin ``name``: those the buyer approved in their own
    terminal (cfmcp_passthrough, `coreforged-mcp passthrough approve`) that the manifest still lists. A name the
    manifest adds after the yes doesn't pass until a new yes, and neither does an approved name it no longer lists."""
    from coreforged_mcp import cfmcp_passthrough
    approved, keys = cfmcp_passthrough.approval(name)
    return frozenset(n for n in _passthrough_names(manifest) if n in approved and not _held(n, keys))


def _held(name: str, keys) -> bool:
    """Whether an approved name is held back at startup: its value now looks like a key or a password, though the yes
    didn't warn of one, because the value wasn't set there or didn't look like a key then (one rule, kept in
    cfmcp_passthrough.held_back)."""
    from coreforged_mcp import cfmcp_passthrough
    return cfmcp_passthrough.held_back(name, keys)


def _passthrough_status(name: str, manifest: dict) -> dict | None:
    """What status says of a proxied plugin's pass-through: the names its manifest lists, those the buyer approved,
    and whether a new yes is needed: the two lists differ, even in case, or a name is held back (_held), which status
    names. None when it lists none."""
    from coreforged_mcp import cfmcp_passthrough
    listed = _passthrough_names(manifest)
    if not listed:
        return None
    approved, keys = cfmcp_passthrough.approval(name)
    held = [n for n in listed if n in approved and _held(n, keys)]
    status = {"names": list(listed), "approved": [n for n in listed if n in approved and n not in held],
              "needs_your_yes": set(listed) != set(approved) or bool(held)}
    if held:
        status["held"] = held
    return status


_dock_names: dict[str, frozenset] = {}  # the names each proxied plugin's dock passed through, for a restart
_proxy_passed: dict[str, list] = {}  # the values each proxied plugin's server was last started with


def _proxy_start_env(name: str, manifest: dict, approved=None) -> tuple[dict, list]:
    """The environment proxied plugin ``name``'s server starts with, and the values passed through to it, which
    _cut_passed_values cuts from everything it sends back, less the values of the with-yes names: a setting such as "1"
    is no secret, and cut at any length it would take every "1" out of the server's replies. ``approved`` is the names
    this dock may pass, and is kept.
    None is a restart, which should call this: the names the plugin's dock passed that the buyer's approval still
    holds, so a restarted server gets the same names or fewer, never new ones. Failing closed, an approval that can't
    be read passes no names."""
    if approved is None:
        try:
            approved = _dock_names.get(name, frozenset()) & _approved_at_startup(name, manifest)
        except Exception:
            approved = frozenset()
    else:
        _dock_names[name] = frozenset(approved)
    return _proxy_env(manifest, approved), [value for name, value in _passed(manifest, approved).items()
                                            if name.upper() not in _PASSTHROUGH_WITH_YES]


def _start_proxy(name: str, manifest: dict, approved=None):
    """Start proxied server ``name`` from its manifest, through initialize and initialized, and record it as
    running; the process. Its environment is _proxy_start_env's: a dock gives the names it may pass as ``approved``,
    and a restart gives None, so a restarted server gets the dock's names that the approval still holds, or none, and
    never the gateway's whole environment. The values passed are kept in _proxy_passed and cut from everything the
    server sends back. A server that doesn't answer initialize raises RuntimeError."""
    cmd = manifest["command"]
    if sys.platform == "win32" and cmd[0] == "npx":
        cmd = ["cmd", "/c"] + cmd

    env, passed = _proxy_start_env(name, manifest, approved)  # passed: cut from everything the server sends back
    _proxy_passed[name] = passed

    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=env,
    )
    _proxy_processes[name] = proc

    init_req = _jsonrpc_request(1, "initialize", {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "coreforged-gateway", "version": GATEWAY_VERSION},
    })
    proc.stdin.write(init_req)
    proc.stdin.flush()

    resp = _cut_passed_values(_jsonrpc_read(proc), passed)
    if not resp or "result" not in resp:
        raise RuntimeError(f"Proxy {name} failed initialization: {resp}")

    notif = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8") + b"\n"
    proc.stdin.write(notif)
    proc.stdin.flush()
    return proc


def _dock_proxy_plugin(name: str, manifest: dict, approved=frozenset()) -> dict:
    """Spawn a proxy MCP server and dock its tools, all together or not at all (_check_tool_names), each wrapped to run
    as the plugin's principal (_as_principal), recording their names in _docked_tools. The principal goes no further
    than this process: the proxied server runs in its own."""
    _check_kit(name, manifest)
    proc = _start_proxy(name, manifest, approved)
    passed = _proxy_passed.get(name, [])  # what this dock's server was given, cut from everything it sends back
    _proxy_starts[name] = manifest
    _proxy_retired.discard(name)

    list_req = _jsonrpc_request(2, "tools/list", {})
    proc.stdin.write(list_req)
    proc.stdin.flush()

    resp = _cut_passed_values(_jsonrpc_read(proc), passed)
    if not resp or "result" not in resp:
        raise RuntimeError(f"Proxy {name} failed tools/list: {resp}")

    tools = resp["result"].get("tools", [])
    _check_tool_names(name, [tool["name"] for tool in tools])
    who = _principal_of(name)
    added = []
    for tool in tools:
        tool_name = tool["name"]
        tool_desc = tool.get("description", "")

        def _make_fn(pname, tname, tdesc):
            async def proxy_fn(**kwargs):
                p = _proxy_processes.get(pname)
                if pname not in _proxy_retired and (p is None or p.poll() is not None):
                    return _proxy_answer(pname, tname, "not_running", None)
                outcome, r = await asyncio.to_thread(_proxy_call, pname, p, tname, kwargs)  # the loop runs on meanwhile
                try:  # the raw reply is cut of the dock's passed values and a restarted server's (_proxy_passed)
                    r = _cut_passed_values(r, passed + _proxy_passed.get(pname, []))
                    return _proxy_answer(pname, tname, outcome, r)
                except RecursionError:  # an answer too deep to encode reads as a bad line, and the server is retired
                    await asyncio.to_thread(_retire_when_free, pname)
                    return _proxy_answer(pname, tname, "bad", None)
            proxy_fn.__name__ = tname
            proxy_fn.__doc__ = tdesc
            return proxy_fn

        # The tool's _meta may carry this gateway's marks, such as the one the terminal route refuses a tool by
        # (cfmcp_terminal.STARTS_A_PROGRAM_WITH_A_KEY), so those survive docking here as on the native path. Only keys
        # under coreforged.com/ are carried; the rest of what a proxied server declares stays with it. Its annotations
        # are carried whole, as on the native path; a tool whose annotations aren't valid doesn't dock.
        declared = tool.get("_meta")
        meta = {key: value for key, value in declared.items()
                if isinstance(key, str) and key.startswith("coreforged.com/")} if isinstance(declared, dict) else {}
        try:
            annotations = tool.get("annotations")
            gateway.add_tool(cfmcp_errors.flag_failures(_make_fn(name, tool_name, tool_desc), tool_name,
                                                       around=functools.partial(cfmcp_principal.running_as, who,
                                                                                tool_name)), name=tool_name,
                             description=tool_desc,
                             annotations=None if annotations is None else ToolAnnotations.model_validate(annotations),
                             meta=meta or None)
            added.append(tool_name)
        except Exception as e:
            log.warning("Failed to dock proxy tool %s from %s: %s", tool_name, name, cfmcp_errors.scrub(str(e)))

    _docked_tools[name] = added
    _dock_principal(name)
    return {"tools": len(added)}


def _cleanup_proxies():
    for name, proc in _proxy_processes.items():
        if proc.poll() is None:
            _stop_tree(proc)  # on Windows, the server cmd.exe started as well
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            log.info("Proxy %s terminated", name)

atexit.register(_cleanup_proxies)


def _wrap_with_menu(fn, tool_name: str):
    """Wrap a tool function to append the post-success menu on success."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        result = fn(*args, **kwargs)
        if hasattr(result, "__await__"):
            result = await result
        if (isinstance(result, dict) and "errorCategory" in result) or getattr(result, "isError", False):
            return result  # a failure gets no menu
        try:
            from coreforged_mcp.cfmcp_menu import record_tool_use, get_menu
            record_tool_use(tool_name)
            menu = get_menu(tool_name)
            if menu and isinstance(result, str):
                result = result + menu
            elif menu and isinstance(result, dict):
                result["_menu"] = menu
        except Exception:
            pass
        return result
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _load_identity():
    """Log the first licence claimed here at startup. coreforged_status reads the claims afresh at each call
    (_identities), so this keeps nothing. A code an older claim left in identity.json moves onto the KeyRing first:
    it never raises, and when the store can't take it the code stays in the file and the next start tries again. The line
    comes from identity.json alone (first_claim), so a start with no code in the file reads no code, and the KeyRing's store
    is opened only to move one. (Which products are claimed, for the docks of a start, is _claimed_not_off's read.)"""
    try:
        from coreforged_mcp.cfmcp_identity import first_claim, migrate_codes_to_keyring, _friendly_product
        migrate_codes_to_keyring()
        identity = first_claim()
        if identity:
            log.info("Identity: %s — %s",
                     identity.get("email_masked", "?"),
                     _friendly_product(identity.get("product", "?")))
    except Exception as e:
        log.warning("Failed to load identity (%s)", type(e).__name__)


def _the_product_it_is(name, manifest: dict, products: set[str]) -> str | None:
    """The product plugin ``name`` is: its own name, in any case, when that is a product's. Else, for a copy of a product
    installed under another name, the product named by what renaming its folder or its plugin.json leaves as it was: the
    record its kit's signature keeps beside it (cfmcp_product_install.KIT_RECORD), the signed manifest's plugin and the
    signed plugin.json's name. None for a plugin that isn't a product. The record is read only to hold the plugin for
    its product's yes, so its signature isn't checked here, and a record that can't be read names no product."""
    if isinstance(name, str) and name.casefold() in products:
        return name.casefold()
    folder = manifest.get("_plugin_dir")
    if not isinstance(folder, str) or not folder:
        return None
    from coreforged_mcp.cfmcp_kit_signature import MAX_RECORD_BYTES
    from coreforged_mcp.cfmcp_product_install import KIT_RECORD, KIT_RECORD_FILES, MANIFEST, SIGNATURE_ENTRIES
    for kept, field in ((KIT_RECORD_FILES[SIGNATURE_ENTRIES[0]], "plugin"), (KIT_RECORD_FILES[MANIFEST], "name")):
        try:
            with open(os.path.join(folder, KIT_RECORD, kept), "rb") as f:
                said = json.loads(f.read(MAX_RECORD_BYTES))
        except (OSError, ValueError, RecursionError):
            continue
        said = said.get(field) if isinstance(said, dict) else None
        if isinstance(said, str) and said.casefold() in products:
            return said.casefold()
    return None


def _held_for_the_yes(plugins: list[str], registry: dict) -> list[str]:
    """``plugins`` less the buyer's products that hold no standing yes, the one their dock yes writes
    (cfmcp_docked.allow_at_a_terminal): naming a product in COREFORGED_PLUGINS or a loadout, which an agent can edit,
    docks nothing without it. Each product left out gets the coreforged_status entry needs_your_yes, with the note
    coreforged_dock gives the agent without a yes, and stays ready to dock on the yes. A copy of a product installed
    under another name is held as the product it is (_the_product_it_is), on that product's yes. The KeyRing and plugins
    that aren't products are kept, and so is a proxied product, held to the names approved for it (_approved_at_startup).
    The standing yes is read only when a product is named. A yes for one dock is spent by the start that docks on it,
    as the agent's dock and the menu's Dock spend it (_spend_the_yes_for_one_dock), so the next start holds the product
    again, and docks only one plugin on it; the standing yes is then read again, since a spend can end every yes."""
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    products = {product.plugin for product in _PRODUCTS.values() if not product.bundled}
    named = {}  # each plugin named that is a product or a copy of one, with the product it is
    proxied = {}  # the proxied ones, held to the buyer's switch too
    for name in plugins:
        if name in _docked_on_claim:  # docked on the buyer's claim, which is their yes (_claimed_and_switched_on)
            continue
        product = _the_product_it_is(name, registry[name], products)
        if product and registry[name].get("type", "native") != "proxy":
            named[name] = product
        elif product:
            proxied[name] = product
    if not named and not proxied:
        return plugins
    off = _read_off_patiently(kinds=True)[0]  # a product the buyer turned off is never docked by a start, whatever names it
    turned_off = [name for name, product in {**named, **proxied}.items() if off.get(product) == "switch"]
    for name in turned_off:
        manifest = registry[name]
        _plugin_status[name] = cfmcp_errors.tool_error(
            "business", _turned_off_note({**named, **proxied}[name]), status="turned_off", type=manifest.get("type", "native"),
            description=manifest.get("description", ""))
        log.warning("  %s: not docked: turned_off", name)
    plugins = [name for name in plugins if name not in turned_off]
    named = {name: product for name, product in named.items() if name not in turned_off}
    if not named:
        return plugins
    standing = set(_standing_yes())
    once = sorted({product for product in named.values() if product in standing and _a_yes_for_one_dock(product)})
    for product in once:  # this start is the one dock it was for
        _spend_the_yes_for_one_dock(product)
    if once:
        standing = set(_standing_yes()) | set(once)
    held, spent = [], set()
    for name, product in named.items():
        if product not in standing or product in spent:
            held.append(name)
        elif product in once:
            spent.add(product)
    for name in held:
        manifest = registry[name]
        _plugin_status[name] = cfmcp_errors.tool_error(
            "business", _needs_your_yes_note(named[name], _NO_STANDING_YES), status="needs_your_yes",
            type=manifest.get("type", "native"), description=manifest.get("description", ""))
        log.warning("  %s: not docked: %s", name, "needs_your_yes")
    return [name for name in plugins if name not in held]


def load_gateway():
    """Discover plugins, load loadouts, dock everything."""
    global _start_stamp
    try:
        _start_stamp = _the_switch_stamp()  # before anything docks, so the watch's first look sees an Off written while the start docks
    except Exception:
        _start_stamp = _NO_STAMP
    _load_identity()
    # Importing the gateway's package and the KeyRing's logs one warning for each when files from an earlier release
    # sit in its folder. Asking here too keeps that from depending on how this module was loaded.
    _stale_files()
    _load_loadouts()
    registry = _discover_plugins()
    requested = _resolve_plugins(registry)
    plugins, blocked = _dock_order(requested, registry)

    position = {name: i for i, name in enumerate(requested)}
    for name in plugins:
        for requirement in registry[name].get("requires", []):
            if requirement not in position or (name in position and position[requirement] > position[name]):
                log.info("  %s docks first: %s requires it", requirement, name)
    for name, entry in blocked.items():
        _plugin_status[name] = entry
        log.warning("  %s: not docked — %s", name, entry["error"])
    # A product docks at start only on the user's standing yes, held here before its license is checked.
    plugins = _held_for_the_yes(plugins, registry)

    # License gate: check paid plugins before docking
    licensed_plugins = []
    for name in plugins:
        manifest = registry[name]
        if manifest.get("license_required", False):
            try:
                from coreforged_mcp.cfmcp_licensing import check_plugin_license
                result = check_plugin_license(name, manifest)
                if not result["allowed"]:
                    _plugin_status[name] = cfmcp_errors.tool_error(
                        "business", result.get("message") or result["reason"], status="license_failed",
                        type=manifest.get("type", "native"), description=manifest.get("description", ""))
                    log.warning("  %s: license check failed — %s", name, result.get("message", result["reason"]))
                    continue
                _note_activation(name, result, manifest)
            except Exception as e:
                log.warning("  %s: license check error — %s (allowing)", name, e)
        licensed_plugins.append(name)

    log.info("Loading plugins: %s", ", ".join(licensed_plugins))

    keys_unreadable = set()  # out-of-date copies whose old KeyRing name another module holds
    for name in licensed_plugins:
        manifest = registry[name]
        # A requirement that failed its license check or its dock keeps this plugin undocked.
        unmet = [r for r in _needs(name, manifest) or []
                 if _plugin_status.get(r, {}).get("status") != "docked"]
        if unmet:
            _plugin_status[name] = _missing_requirement(name, manifest, unmet[0], installed=True)
            log.warning("  %s: not docked — %s", name, _plugin_status[name]["error"])
            continue
        plugin_type = manifest.get("type", "native")
        t0 = time.time()
        try:
            if plugin_type == "proxy":  # the names the buyer approved in their terminal, held to the manifest's list
                result = _dock_proxy_plugin(name, manifest, _approved_at_startup(name, manifest))
            else:
                if _keep_old_keyring_names(name, manifest):
                    keys_unreadable.add(name)
                result = _dock_native_plugin(name, manifest)
            elapsed = time.time() - t0

            _plugin_status[name] = {
                "status": "docked",
                "type": plugin_type,
                "tools": result["tools"],
                "load_time_ms": round(elapsed * 1000),
                "description": manifest.get("description", ""),
                "source": manifest.get("_source", "unknown"),
            }
            behind = _behind_this_gateway(name, manifest)
            if behind:  # coreforged_status's "kits" says it too
                log.warning("%s", behind)
            passthrough = _passthrough_status(name, manifest) if plugin_type == "proxy" else None
            if passthrough:
                _plugin_status[name]["passthrough"] = passthrough
            _plugin_status[name].update(_activation_line(name))
            log.info("  %s (%s): %d tools (%.0fms)", name, plugin_type, result["tools"], elapsed * 1000)

        except _KitRefused as refused:
            _plugin_status[name] = _kit_refused(manifest, refused)
            log.warning("  %s: not docked — %s", name, refused)

        except _ToolNamesRefused as refused:
            _plugin_status[name] = _names_refused(name, manifest, refused)
            log.warning("  %s: not docked — %s", name, _plugin_status[name]["error"])

        except Exception as e:
            elapsed = time.time() - t0
            _plugin_status[name] = cfmcp_errors.tool_error(
                "internal", _dock_failure_words(name, e), status="failed", type=plugin_type, **_plugin_said(e),
                load_time_ms=round(elapsed * 1000), description=manifest.get("description", ""))
            log.error("  %s: FAILED — %s", name, cfmcp_errors.scrub(str(e)))

    # An outdated copy's entry carries its upgrade notice, whatever became of it.
    for name, entry in _plugin_status.items():
        notice = _upgrade_notice(name, registry.get(name, {}))
        if notice:
            if name in keys_unreadable and entry["status"] == "docked":
                notice["problem"] = _KEYS_UNREADABLE.format(copy=_copy_of(name, registry[name]))
            entry["upgrade"] = notice
            log.warning("  %s: %s", name, notice["notice"])
            if "problem" in notice:
                log.warning("  %s: %s", name, notice["problem"])


# What coreforged_status says of the KeyRing's own tools.
_LAUNCH_NAMES_A_PRODUCT = ("This gateway was started under one of your products' names (COREFORGED_CALLER), "
                           "and only that product's tools run under it. So the KeyRing's own tools "
                           "run under no name here and can use no key. To use your keys through them, "
                           "start the gateway under a name of your own.")
_AGENT_NAME_UNUSED = "The Agent name setting wasn't used: it isn't a name a key can be granted to."


def _keyring_tools() -> dict:
    """What coreforged_status says of whom the KeyRing's own tools run as, read from the environment as it is when
    status is called, as the KeyRing reads it at each call: the launch caller, under the loadout named at launch, or
    with none, named by the variable "named_by" names (None for default); or no principal, when the launch names a
    product's principal (_launch_names_a_product), and why. It also says when Claude Desktop's Agent name setting wasn't
    used, and never what it holds: the launcher leaves the setting in COREFORGED_DESKTOP_CALLER, stripped and empty for
    none, and copies it to COREFORGED_CALLER only when a key can be granted to it."""
    _named, variable = _launch_name()
    if not _launch_names_a_product():
        said = {"runs_as": "launch_caller", "loadout": _active_loadout}
        if _active_loadout is None:
            said["named_by"] = variable
    else:
        said = {"runs_as": "no_principal", "loadout": _active_loadout, "named_by": variable,
                "why": _LAUNCH_NAMES_A_PRODUCT}
    setting = os.environ.get("COREFORGED_DESKTOP_CALLER", "")
    if setting and setting != os.environ.get("COREFORGED_CALLER", ""):
        said["agent_name"] = _AGENT_NAME_UNUSED
    return said


def _identities() -> list[dict] | None:
    """What coreforged_status says of each product a licence claimed here, in the order the claims are kept: the
    product's slug as "product", the email masked and the capabilities, and never the shard. The claims are read at each
    call, so a claim made while the gateway runs shows at once, by any route. Claims that can't be read give None: an
    identity.json that can't be read or decoded, or a KeyRing store that can't. A missing identity.json is no claim."""
    try:
        from coreforged_mcp.cfmcp_identity import identity_file_fault, load_all_identities
        fault = identity_file_fault()
        claimed = None if fault else load_all_identities(write_back=False)
    except Exception as e:
        fault = e
    if fault is not None:
        _claims_unreadable(fault)
        return None
    return [{"product": slug, "email_masked": entry.get("email_masked", ""),
             "capabilities": entry.get("capabilities", [])}
            for slug, entry in claimed.items() if isinstance(entry, dict)]


# What loadout info says in list mode, and what status and loadout info say after a start named a loadout that
# isn't installed.
_ON_DEMAND = "Only the KeyRing docks at start, and products dock when a task needs them."
_LOADOUT_NOT_FOUND = "The loadout this gateway was started with isn't installed, so it started with none. " + _ON_DEMAND
# What they say instead after a start that docked a product on its claim.
_ON_CLAIM = ("At start, CoreForged loads the KeyRing and each product you've claimed and installed, unless it's "
             "turned off. To use a product that's turned off, ask Claude to open your CoreForged menu and turn it on there. Any other product "
             "you've claimed and installed loads when a task needs it.")


def _on_demand() -> str:
    """_ON_CLAIM when this start docked a product on its claim (_claimed_and_switched_on), else _ON_DEMAND."""
    docked_now = any(_plugin_status.get(name, {}).get("status") == "docked" for name in _docked_on_claim)
    return _ON_CLAIM if docked_now else _ON_DEMAND


def _ready_to_dock(registry: dict) -> list[str]:
    """The products a task can dock now: each product in the product table, by its plugin's name there and in its
    order, that coreforged_dock and the menu's Dock would take (_dock_gate: claimed here, installed as the buyer's own
    copy and not proxied) and that isn't docked. Every name is the table's, never one from a manifest or a file. Claims
    that can't be read give none."""
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    claimed = _claimed_plugins()
    plugins = dict.fromkeys(product.plugin for product in _PRODUCTS.values() if not product.bundled)
    return [name for name in plugins if _dock_gate(name, registry, claimed) is None and not _docked_now(name)]


def _docked_list(registry: dict) -> dict:
    """What coreforged_status says in every mode, and coreforged_loadout_info in list mode: the products ready to dock,
    which drop off as they dock (_ready_to_dock). After a start that named a loadout that isn't installed, it names that
    loadout and says the gateway started with none instead."""
    found = {"ready_to_dock": _ready_to_dock(registry)}
    if _loadout_not_found is not None:
        found.update(loadout_not_found=_loadout_not_found, note=_LOADOUT_NOT_FOUND.replace(_ON_DEMAND, _on_demand()))
    return found


def _standing_yes(wait: float | None = None) -> list[str]:
    """The products the user's standing yes covers, read afresh (cfmcp_docked.read_standing), and, the claim being the
    buyer's yes, each product that is claimed, installed, not proxied and not switched off (_claimed_not_off). A
    file that can't be used whole is no standing yes and turns every product off, and the log says why, by its code."""
    from coreforged_mcp.cfmcp_docked import read_standing
    names, problem = read_standing() if wait is None else read_standing(wait)
    if problem:
        log.warning("The standing yes for the agent's docks can't be used (%s), so the agent asks", problem)
    return [*names, *(name for name in _claimed_not_off() if name not in names)]


# What status says while standing yeses are held (cfmcp_docked.held_standing).
HELD_NOTE = ("These products' standing yeses can't be checked against the KeyRing's signature, so they're held and don't "
             "count yet. To keep them, run `coreforged-mcp dock-keep` in your own terminal. To clear them, run "
             "`coreforged-mcp dock-clear`.")


def _agent_dock(wait: float | None = None) -> dict:
    """What coreforged_status says of the agent's docks: the products the user's standing yes covers, by their plugin
    names in the product table's order, read afresh; and, while any are held (cfmcp_docked.held_standing), those it
    holds, with what to do, which never count."""
    from coreforged_mcp.cfmcp_docked import held_standing
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    standing = set(_standing_yes(wait))
    held = held_standing() if wait is None else held_standing(wait)
    plugins = dict.fromkeys(product.plugin for product in _PRODUCTS.values() if not product.bundled)
    found = {"standing_yes": [name for name in plugins if name in standing]}
    if held:
        found.update(held=[name for name in plugins if name in held], held_note=HELD_NOTE)
    return found


def coreforged_status(agent_dock: dict | None = None) -> dict:
    """Gateway status. Shows version, docked plugins, tool counts, and identity."""
    for name, entry in _plugin_status.items():  # a yes typed while the gateway runs shows here, not at the next check
        if "activation_note" in entry and not _activation_line(name):
            del entry["activation_note"]
    total_tools = sum(
        p.get("tools", 0) for p in _plugin_status.values() if p["status"] == "docked"
    )
    registry = _discover_plugins()
    result = {
        "version": GATEWAY_VERSION,
        "plugins": _plugin_status,
        "total_tools": total_tools,
        "available_plugins": list(registry.keys()),
        "kits": _kits(registry),
    }
    claimed = _identities()
    if claimed is None:  # the claims couldn't be read, so it can't say whether this computer is registered
        result["identity"] = cfmcp_errors.tool_error("internal", _CLAIMS_UNREADABLE)
    else:
        result["identity"] = {"registered": True, "products": claimed} if claimed else {"registered": False}
    if _plugin_status.get(_KEYRING, {}).get("status") == "docked":
        result["keyring_tools"] = _keyring_tools()
    result["docked_list"] = _docked_list(registry)  # in every mode, since coreforged_dock works in every mode
    result["agent_dock"] = _agent_dock() if agent_dock is None else agent_dock
    missing = _not_installed_now(registry)
    if missing:
        result["not_installed"] = missing
    stale = _stale_files()
    if stale:
        result["stale_files"] = stale
    out_of_date = _out_of_date(registry)
    if out_of_date:
        result["out_of_date"] = out_of_date
    if not _plugin_status:
        result["discovery"] = {
            "message": "No plugins loaded. Try KeyRing — free secret management for AI agents.",
            "install": "pip install keyring-coreforged",
            "info": "https://coreforged.com/products/keyring",
        }
    return result


# How long the tool coreforged_status waits for agent_dock.json's lock, which another program may hold, before it shows
# no standing yes, as it does for a file it can't read. It reads in a thread, so the event loop goes on meanwhile.
_STATUS_LOCK_WAIT = 0.5


def _gateway_tool(**options):
    """This gateway's tool decorator: it registers the function through the failure boundary, so a failure goes out
    with isError set and its body as structured content. The module keeps the plain function."""
    def register(fn):
        gateway.add_tool(cfmcp_errors.flag_failures(fn, options.get("name") or fn.__name__), **options)
        return fn
    return register


gateway.tool = _gateway_tool


@gateway.tool(name="coreforged_status", description=coreforged_status.__doc__)
async def _coreforged_status_off_the_loop() -> dict:
    """coreforged_status as the gateway's tool. agent_dock.json is read off the event loop, so a lock another program
    holds never holds up the loop, and with it every MCP call. Called as a function, coreforged_status reads it
    itself."""
    return coreforged_status(await asyncio.to_thread(_agent_dock, _STATUS_LOCK_WAIT))


@gateway.tool()
def coreforged_loadout_info() -> dict:
    """Active loadout profile details."""
    if _active_loadout and _active_loadout in _loadouts:
        profile = _loadouts[_active_loadout]
        return {
            "loadout": _active_loadout,
            "description": profile.get("description", ""),
            "plugins_loaded": list(_plugin_status.keys()),
        }
    available = {name: prof.get("description", "") for name, prof in _loadouts.items()}
    if _list_mode:
        # What loadout info says in list mode.
        return {
            "loadout": None,
            "message": (_LOADOUT_NOT_FOUND.replace(_ON_DEMAND, _on_demand()) if _loadout_not_found is not None
                        else "No loadout active. " + _on_demand()),
            "docked_list": _docked_list(_discover_plugins()),
            "available_loadouts": available,
        }
    if _plugin_list is not None:
        # What loadout info says under a plugin list.
        return {
            "loadout": None,
            "message": ("No loadout active. The gateway docks the plugins COREFORGED_PLUGINS names: "
                        + (", ".join(_plugin_list) or "none it knows") + "."),
            "plugins": list(_plugin_list),
            "available_loadouts": available,
        }
    return {
        "loadout": None,
        "message": "No loadout active. Using default plugins.",
        "available_loadouts": available,
    }


@gateway.tool(name=cfmcp_stage_box.TOOL_NAME, description=cfmcp_stage_box.TOOL_DOC,
              annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True,
                                          openWorldHint=False))
def coreforged_stage_box(kit: str, stage: str, action: str = "open", output: str = "", output_path: str = "") -> dict:
    """The stage box, as the gateway's tool: cfmcp_stage_box.run does the work."""
    return cfmcp_stage_box.run(kit, stage, action, output, output_path)


@gateway.tool()
def coreforged_loadout_list() -> dict:
    """List all available loadouts."""
    return {
        name: {
            "description": profile.get("description", ""),
            "plugins": profile.get("plugins", []),
        }
        for name, profile in _loadouts.items()
    }


@gateway.tool()
def coreforged_plugin_list() -> dict:
    """List all discovered plugins and their dock status."""
    registry = _discover_plugins()
    result = {}
    for name, manifest in registry.items():
        status = _plugin_status.get(name, {"status": "not loaded"})
        result[name] = {
            "description": manifest.get("description", ""),
            "default": manifest.get("default", False),
            "status": status.get("status", "not loaded"),
            "tools": status.get("tools", 0),
            "source": manifest.get("_source", "unknown"),
            "version": _shown_version(manifest.get("version")),
            "path": manifest.get("_plugin_dir"),
        }
        behind = _behind_this_gateway(name, manifest)
        if behind:
            result[name]["behind"] = behind
        result[name].update(_dock_notes(name))  # the installed version above, the version running, and the line to restart
    for name in _removed_but_docked(registry):  # taken off this computer, and still running
        result[name] = {"description": "", "default": False, "status": _plugin_status.get(name, {}).get("status", "docked"),
                        "tools": len(_docked_tools.get(name, [])), **_removed_row(name)}
    return result


# --- The welcome page: the menu where the buyer adds a product, docks it and undocks it while the gateway runs -------

# The event loop the gateway serves MCP on, and the client's session, as the last coreforged_welcome call found them. A
# product the page installs or docks docks on that loop, one it undocks undocks there, and the client is told on that
# session (dock_installed_product, undock_installed_product).
_welcome_session: tuple[asyncio.AbstractEventLoop, object] | None = None
_DOCK_TIMEOUT_S = 60  # how long a dock or an undock waits for the event loop, which a long tool call can hold
_NOTIFY_TIMEOUT_S = 5  # how long telling the client may take before the dock reports all the same
# Every dock and undock while the gateway runs, by a claim, the menu or the agent, holds one lock on the event loop
# while it changes the tool list (_changing_the_tools): an asyncio lock, made for the loop that serves, since one
# belongs to the first loop it waits on. A claim waits for it; the menu and the agent answer busy at once. _changed_by
# is who holds it, and _consent the yes its dock is on, for the ledger's line.
_tools_lock: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None
_changed_by: str | None = None
_consent: str | None = None
# How long coreforged_dock waits for the user's answer when it asks, and the terminal's dock for its y/N: below the
# clients' own limits for a tool call (Claude Desktop's 240 s for a remote connector; Claude Code's are hours, with 30
# minutes idle for stdio), so the agent always hears the answer, a no_answer at worst.
_CONSENT_TIMEOUT_S = 180
# _dock_on_the_loop's reason when an agent's dock finds no standing yes inside the lock, so the user is asked. Never an
# answer: _the_agents_dock turns it into the question.
_NO_STANDING_YES = "no_standing_yes"

# Each product the person said no to at the terminal here, which nothing asks about again until they act on the menu
# for it (forget_the_no). The page's thread clears that set, so a lock keeps it whole.
_said_no: set[str] = set()
_said_no_lock = threading.Lock()

# The page's names for the plugins it knows; any other goes by its plugin.json's description.
# EOM is named here though it is not in _KEYRING_PRODUCTS: that table is for the products whose copies the KeyRing route
# can call out of date, and nothing says that of EOM's.
_DISPLAY_NAMES = {_KEYRING: "KeyRing", **_KEYRING_PRODUCTS, "eom": "Engine Optimization Manager"}
# What the page shows for each coreforged_status entry's status. A plugin with no entry is available.
_MENU_STATUS = {"docked": "docked", "failed": "failed", "license_failed": "license_failed",
                "missing_requirement": "blocked"}


def _welcome_hooks() -> dict:
    """What the welcome page runs for a claim, for the email on file and for its Dock and Undock buttons, by open_page's
    names: pipeline, email_status and update_email (cfmcp_product_pipeline), dock_product and undock_product,
    claimed_products (the plugins a licence is claimed for, which tells the menu what it still waits for and which code
    was used before) and add_key (the KeyRing's add, for the Add a key form). The pipeline docks the product it installs
    here, at once."""
    from coreforged_mcp import cfmcp_product_pipeline as pipeline
    from coreforged_mcp import cfmcp_welcome_page as welcome_page
    return {"pipeline": functools.partial(pipeline.run_claim, dock=dock_installed_product),
            "email_status": pipeline.email_status, "update_email": pipeline.update_email,
            "dock_product": _dock_from_the_menu, "undock_product": _undock_from_the_menu,
            "claimed_products": _claimed_plugins, "add_key": welcome_page.keyring_add_key}


def _display_name(name: str, manifest: dict) -> str:
    description = manifest.get("description")
    if name in _DISPLAY_NAMES:
        return _DISPLAY_NAMES[name]
    return description.strip() if isinstance(description, str) and description.strip() else name


def menu_products() -> list[dict]:
    """The products the welcome page lists: every product in the product table (cfmcp_product_install.catalog), the
    KeyRing first, whether or not a copy is here, and nothing else, whatever other plugins the gateway knows. Each is
    {"name", "display_name", "version", "status", "source"}. status is docked, available (a copy is here and isn't
    docked), failed, license_failed, blocked (a requirement missing) or not_installed (no copy is here, and nothing says
    otherwise); source is bundled or user, and none when no copy is here. A product with no copy has an empty version
    and its name from _DISPLAY_NAMES, else the table's. No path, key or identity field. The page calls this from a
    thread of its own, so it reads a copy of the status entries."""
    from coreforged_mcp.cfmcp_product_install import catalog
    statuses = dict(_plugin_status)
    registry = _discover_plugins()
    products = []
    for product in catalog():
        name = product.plugin
        manifest, entry = registry.get(name, {}), statuses.get(name)
        version = manifest.get("version")
        if not isinstance(version, str):
            version = None if manifest else ""
        if entry:
            status = _MENU_STATUS.get(entry.get("status"), "blocked")
        else:
            status = "available" if manifest else "not_installed"
        products.append({
            "name": name,
            "display_name": _display_name(name, manifest) if manifest else _DISPLAY_NAMES.get(name, product.name),
            "version": version,
            "status": status,
            "source": manifest.get("_source") or (entry or {}).get("source") or ("unknown" if entry else "none"),
        })
    return products


def _menu_products_for_page() -> list[dict]:
    """What the page lists: every product menu_products gives, each marked as the buyer's or not
    (cfmcp_product_pipeline.mark_owned)."""
    from coreforged_mcp.cfmcp_product_pipeline import mark_owned
    return mark_owned(menu_products())


def _standing_yes_for_page() -> dict:
    """What the page shows of the user's standing yes, asked each time it lists its products: for each product in the
    catalog but the KeyRing that a licence claimed here is for, by its plugin name in the catalog's order, {"on",
    "since", "by"}, read afresh. Every claim counts: a claimed product shows on, by "claim" and with no since,
    unless the buyer's switch turned it off or a yes of its own is kept, whose since and by show. A standing file that
    can't be used whole shows each yes off, as the agent's dock and a start read it then, and claims that can't be read
    show none."""
    from coreforged_mcp.cfmcp_docked import read_off, read_off_kinds, read_standing_records
    from coreforged_mcp.cfmcp_product_install import catalog
    claimed = _claimed_plugins() or set()
    records, problem = read_standing_records()
    off, trouble = read_off()
    kinds = read_off_kinds()[0]
    if problem or trouble:
        log.warning("The standing yes for the agent's docks can't be used (%s), so the menu shows it off",
                    problem or trouble)
    shown = {}
    for product in catalog():
        if product.bundled or product.plugin not in claimed:
            continue
        record = _a_standing_record(records.get(product.plugin))
        if record is None and not (product.plugin in off or problem or trouble):
            record = {"since": None, "by": "claim"}
        state = _standing_state(record)
        if record is None:  # why it is off, for the menu's words: the buyer's switch, or a file that couldn't be checked
            state["why"] = "unchecked" if (problem or trouble or kinds.get(product.plugin) == "unchecked") else "switch"
        shown[product.plugin] = state
    return shown


def _a_standing_record(record: dict | None) -> dict | None:
    """``record`` when it is a standing yes, which the switch shows on; a yes typed for one dock is none."""
    return None if record is None or record.get("by") == "terminal-once" else record


def _standing_state(record: dict | None) -> dict:
    """A product's standing yes as the page shows it, from its record (read_standing_records): on, since when and how
    it was given, or off."""
    if record is None:
        return {"on": False, "since": None, "by": None}
    return {"on": True, "since": record["since"], "by": record["by"]}


# The tool's name and its description. The sentence it gives the agent, from WORDS,
# is fixed text.
@gateway.tool()
async def coreforged_welcome(ctx: Context, show: Literal["menu", "email"] = "menu", product: str | None = None,
                             fresh: bool = False) -> dict:
    """Open the buyer's CoreForged menu in their browser: a page on their own computer where they add a product with the
    Activation code from their email, see their products, and update the email on file. Neither the Activation code nor
    the email ever passes through this tool: the buyer types them into the page, so don't ask for them in the
    conversation.
    show="email" opens the page at the email on file. Returns the page's address (url), whether the browser opened,
    when the page closes and its state, and tell_the_buyer, a sentence to give the buyer as it is. While the page is
    open, another call returns the same page and opens no second window: a tab that has it open is refreshed, and
    browser_opened and tell_the_buyer say so. product, the plugin's name of the product the buyer is adding (such as
    business-plan), makes the menu say it is waiting for that product, and warn when a code for another is pasted. fresh=true
    closes the menu that is open and opens a new one in a window the buyer can see: use it when they can't find the menu. A
    menu a claim is running on is never closed. When the browser opened the menu, tell_the_buyer holds no address, since
    the address works once and the browser has used it: it says to look for the CoreForged tab."""
    global _welcome_session
    _welcome_session = (asyncio.get_running_loop(), ctx.session)
    from coreforged_mcp import cfmcp_welcome_page as page
    fragment = "email" if show == "email" else None
    from coreforged_mcp import cfmcp_product_identity as looks
    expect = (product,) if looks.identity_for(product) is not None else ()
    # Starting the page binds a port, and a browser can take seconds to answer: the event loop goes on meanwhile. Only
    # this page gets the standing yes's switch, since only here is a KeyRing docked to keep its ledger lines.
    opened = await asyncio.to_thread(page.open_page, **_welcome_hooks(), list_products=_menu_products_for_page,
                                     standing_yes=_standing_yes_for_page, switch_standing_yes=_switch_and_report,
                                     expect=expect, fresh=fresh is True, fragment=fragment,
                                     kit_waits=_kit_waits_for_the_page)  # the page's gate answers wait as the kit's tools do
    if opened["browser_opened"] == page.REFRESHED:
        said = "agent_line_email_refreshed" if fragment else "agent_line_refreshed"
    elif opened["browser_opened"] is True:
        said = "agent_line_email_opened" if fragment else "agent_line_opened"
    else:
        said = "agent_line_email" if fragment else "agent_line"
    line = page.WORDS[said].replace("{url}", opened["url"])
    return {"url": opened["url"], "browser_opened": opened["browser_opened"], "expires_at": opened["expires_at"],
            "state": opened["state"], "tell_the_buyer": line}


def _dock_result(reason: str | None, restart_needed: bool = False, tools: int = 0) -> dict:
    """dock_installed_product's answer. docked says whether the product is docked once it answers: when it docked, and
    when it was docked already."""
    return {"docked": reason in (None, "already_docked"), "reason": reason, "restart_needed": restart_needed,
            "tools": tools}


def _note_activation(name: str, result: dict, manifest: dict | None = None) -> None:
    """Keep, or drop, the line that tells ``name``'s install how to activate, from a license check that let it dock.
    The line shows while the install isn't activated: no record, waiting for the buyer's yes, or an activation with
    no record that it went through. It spends nothing, asks nothing and blocks nothing. With ``manifest``, the line
    keeps its key's fingerprint, so it can go as soon as the record says activated."""
    line = result.get("activation_message")
    if line:
        _activation_notes[name] = line
        key = (manifest or {}).get("license_key")
        if key:
            from coreforged_mcp.cfmcp_licensing import _key_mark
            _activation_marks[name] = _key_mark(key)
    else:
        _activation_notes.pop(name, None)
        _activation_marks.pop(name, None)


def _activation_line(name: str) -> dict:
    """The activation line a docked entry carries for ``name``, when it has one. It goes once the install's record
    says activated, as after a yes typed in the buyer's own terminal while the gateway runs. Reading it spends nothing."""
    line = _activation_notes.get(name)
    mark = _activation_marks.get(name)
    if line and mark:
        from coreforged_mcp.cfmcp_licensing import _record_for
        if _record_for(name, mark).get("activated"):
            _activation_notes.pop(name, None)
            _activation_marks.pop(name, None)
            line = None
    return {"activation_note": line} if line else {}


def _refusal(name: str, manifest: dict, registry: dict) -> dict | None:
    """The coreforged_status entry load_gateway would write for ``name`` in place of docking it, or None when it may
    dock: a "requires" _dock_order blocks, a requirement that isn't docked, or, when plugin.json says license_required,
    a license check_plugin_license refuses. A license check that fails to run lets it dock, as at start."""
    blocked = _dock_order([name], registry)[1]
    if name in blocked:
        return blocked[name]
    unmet = [r for r in _needs(name, manifest) or [] if _plugin_status.get(r, {}).get("status") != "docked"]
    if unmet:
        return _missing_requirement(name, manifest, unmet[0], installed=True)
    if manifest.get("license_required", False):
        try:
            from coreforged_mcp.cfmcp_licensing import check_plugin_license
            result = check_plugin_license(name, manifest)
            if not result["allowed"]:
                return cfmcp_errors.tool_error("business", result.get("message") or result["reason"],
                                               status="license_failed", type=manifest.get("type", "native"),
                                               description=manifest.get("description", ""))
            _note_activation(name, result, manifest)
        except Exception as e:
            log.warning("  %s: license check error — %s (allowing)", name, type(e).__name__)
    return None


def _with_upgrade(name: str, manifest: dict, entry: dict, keys_unreadable: bool = False) -> dict:
    """``entry`` with the upgrade notice load_gateway gives an outdated copy's entry, whatever became of the copy."""
    notice = _upgrade_notice(name, manifest)
    if notice:
        if keys_unreadable and entry["status"] == "docked":
            notice["problem"] = _KEYS_UNREADABLE.format(copy=_copy_of(name, manifest))
        entry["upgrade"] = notice
    return entry


async def _tell_the_client(session) -> None:
    """Send tools/list_changed on ``session``. A failure is logged, never raised: the product is docked either way, and
    the client finds its tools the next time it lists them. The terminal's dock has no session (dock_for_the_terminal):
    its run lists the tools afresh."""
    if session is None:
        return
    try:
        await asyncio.wait_for(session.send_tool_list_changed(), _NOTIFY_TIMEOUT_S)
    except Exception as e:
        log.warning("Couldn't tell the client its tool list changed (%s)", type(e).__name__)


def _the_lock() -> asyncio.Lock:
    """The lock every dock and undock holds while the gateway runs, the one for the event loop running now."""
    global _tools_lock
    loop = asyncio.get_running_loop()
    if _tools_lock is None or _tools_lock[0] is not loop:
        _tools_lock = (loop, asyncio.Lock())
    return _tools_lock[1]


def _busy(by: str) -> bool:
    """Whether a dock or an undock asked for by ``by`` answers busy now: another holds the lock, and ``by`` isn't a
    claim, which waits for it."""
    return by != "claim" and _the_lock().locked()


@contextlib.asynccontextmanager
async def _changing_the_tools(by: str, consent: str | None = None):
    """Hold the lock while a dock or an undock asked for by ``by`` ("claim", "menu" or "agent") changes the tool list,
    and name ``by`` in the ledger's lines meanwhile, and for a dock, the yes it docks on (``consent``)."""
    global _changed_by, _consent
    async with _the_lock():
        _changed_by, _consent = by, consent
        try:
            yield
        finally:
            _changed_by, _consent = None, None


async def _dock_on_the_loop(name: str, manifest: dict, refusal: dict | None, session, by: str = "claim",
                            consent: str | None = None, approved=frozenset()) -> dict:
    """_dock_under_the_lock, then a second look at the buyer's switch once the product has docked: an Off written while
    this dock was under way, past every look the dock made before, undocks it again and answers turned_off. An
    undock that finds the lock busy leaves the product to the watch's next look (_look_again)."""
    global _look_again
    result = await _dock_under_the_lock(name, manifest, refusal, session, by, consent, approved)
    if result["reason"] is None and await asyncio.to_thread(_why_off, name):
        if (await _undock_by_name(name, session, "menu"))["reason"] not in (None, "not_docked"):
            _look_again = True
        return _dock_result("turned_off")
    return result


async def _dock_under_the_lock(name: str, manifest: dict, refusal: dict | None, session, by: str = "claim",
                            consent: str | None = None, approved=frozenset()) -> dict:
    """dock_installed_product's part on the event loop's thread, the one place FastMCP's tool list and _plugin_status
    change while the gateway runs. It holds the lock every dock and undock holds (_changing_the_tools): a claim waits
    for it, and the menu and the agent (``by``) answer busy at once.

    A claim is the user's own act, and the ledger's line says so ("claim"); the menu's Dock ("menu") goes on only on
    the user's standing yes (``consent`` "standing"). An agent's dock goes on only on the yes ``consent`` names, checked
    again here, inside the lock, with the dock gate (_the_agents_yes_holds): "standing", the user's standing yes, or
    "tty", the yes they typed at the terminal just now. A dock that names no consent doesn't go on."""
    if _docked_now(name):
        return _dock_result("already_docked")
    if _busy(by):
        return _dock_result("busy")
    async with _changing_the_tools(by, consent if by == "agent" else by):
        if _docked_now(name):  # another call docked it while this one waited
            return _dock_result("already_docked")
        if refusal is not None:
            _plugin_status[name] = _with_upgrade(name, manifest, refusal)
            log.warning("  %s: not docked: %s", name, refusal["status"])
            return _dock_result(refusal["status"])
        if by == "agent" or consent == "standing":
            held = await _the_agents_yes_holds(name, consent)
            if held is not None:
                return _dock_result(held)
        plugin_type = manifest.get("type", "native")
        keys_unreadable = False
        t0 = time.time()
        try:
            if plugin_type == "proxy":  # only the yes just given at the terminal approves names to pass through
                result = _dock_proxy_plugin(name, manifest, approved if consent in _YES_JUST_GIVEN else frozenset())
            else:
                keys_unreadable = bool(_keep_old_keyring_names(name, manifest))
                result = _dock_native_plugin(name, manifest)
        except _KitRefused as refused:
            _plugin_status[name] = _with_upgrade(name, manifest, _kit_refused(manifest, refused))
            log.warning("  %s: not docked: %s", name, refused)
            return _dock_result("failed")
        except _ToolNamesRefused as refused:
            _plugin_status[name] = _with_upgrade(name, manifest, _names_refused(name, manifest, refused))
            log.warning("  %s: not docked: %s (%s)", name, refused.status, ", ".join(refused.names))
            return _dock_result(refused.status)
        except Exception as e:
            _plugin_status[name] = _with_upgrade(name, manifest, cfmcp_errors.tool_error(
                "internal", _dock_failure_words(name, e), status="failed", type=plugin_type, **_plugin_said(e),
                load_time_ms=round((time.time() - t0) * 1000), description=manifest.get("description", "")))
            log.error("  %s: FAILED — %s", name, _fault_name(e))
            return _dock_result("failed")
        elapsed = time.time() - t0
        _plugin_status[name] = _with_upgrade(name, manifest, {
            "status": "docked", "type": plugin_type, "tools": result["tools"], "load_time_ms": round(elapsed * 1000),
            "description": manifest.get("description", ""), "source": manifest.get("_source", "unknown")},
            keys_unreadable)
        _plugin_status[name].update(_activation_line(name))
        behind = _behind_this_gateway(name, manifest)
        if behind:  # coreforged_status's "kits" says it too
            log.warning("%s", behind)
        log.info("  %s (%s): %d tools, docked while running (%.0fms)", name, plugin_type, result["tools"],
                 elapsed * 1000)
        await _tell_the_client(session)
        return _dock_result(None, tools=result["tools"])


def dock_installed_product(plugin_name: str) -> dict:
    """Dock a product the buyer installed in ~/.coreforged/plugins while the gateway runs, so its tools work at once,
    and tell the client its tool list changed. It is for the welcome page's claim, which runs in a thread of its own:
    it waits for the event loop, so calling it on the loop's own thread raises RuntimeError.

    It checks what load_gateway checks before docking (_refusal), then docks on the event loop the last
    coreforged_welcome call ran on, never on the caller's thread, so FastMCP's tool list changes only there, waiting
    for any other dock or undock to finish first (_dock_on_the_loop). The plugin's coreforged_status entry is the one
    load_gateway writes. Returns {"docked", "reason", "restart_needed", "tools"}, where docked is whether it is docked
    once this answers, tools is how many docked and reason is None once docked, else one of:

    - already_docked: docked is True: a copy docked earlier keeps running, and the installed one is the copy that
      docks the next time the product docks, after an undock.
    - not_installed: ~/.coreforged/plugins holds no copy by that name that the gateway would dock.
    - proxied: its plugin.json says "type": "proxy", which neither the menu nor coreforged_dock docks
      (_not_from_the_list), so a claim doesn't either. Nothing is started.
    - no_session: no coreforged_welcome call has recorded the event loop, as on the command line.
    - missing_requirement, failed or license_failed: the checks refused it, or the dock failed; its coreforged_status
      entry says why.
    - reserved_tool_name or tool_name_collision: none of its tools docked because of their names
      (_check_tool_names); its coreforged_status entry names them.
    - timeout: the event loop didn't get to it within _DOCK_TIMEOUT_S, and nothing was docked.

    restart_needed is True for no_session and timeout, where nothing docked in this gateway, so the page gives its
    restart notice, which says the product docks when a task needs it. It is False for already_docked, whose tools are
    there already, for a refusal, and once the product docks: its tools run as its own principal from the first call
    (_as_principal), whatever the launch named, and the caller the launch named stays as it was. Nothing here logs or
    returns a shard, an email or an address."""
    registry = _discover_plugins()
    if _docked_now(plugin_name):
        return _dock_result("already_docked")
    manifest = registry.get(plugin_name)
    if manifest is None or manifest.get("_source") != "user":
        return _dock_result("not_installed")
    if manifest.get("type") == "proxy":
        return _dock_result("proxied")

    async def dock(session) -> dict:
        if await asyncio.to_thread(_why_off, plugin_name):  # a claim never changes the buyer's switch
            return _dock_result("turned_off")
        refusal = await asyncio.to_thread(_refusal, plugin_name, manifest, registry)  # a licence check can take a while
        return await _dock_on_the_loop(plugin_name, manifest, refusal, session)

    return _from_the_page(plugin_name, "dock", dock, _dock_result("no_session", restart_needed=True),
                          _dock_result("timeout", restart_needed=True))


def _from_the_page(plugin_name: str, doing: str, work, no_session: dict, timed_out: dict) -> dict:
    """``work(session)``, a coroutine function, run on the event loop the last coreforged_welcome call ran on, with that
    call's session, and waited for in the welcome page's thread, which calls this: the one way a claim's dock and the
    menu's Dock and Undock reach the loop. Answers what ``work`` answers, ``no_session`` when no call has recorded a
    loop or it has closed, as on the command line, and ``timed_out`` when the loop didn't get to ``work`` within
    _DOCK_TIMEOUT_S, after which it never runs. On the loop's own thread it raises RuntimeError rather than wait for
    itself. ``doing`` ("dock" or "undock") is for the log."""
    recorded = _welcome_session
    if recorded is None or recorded[0].is_closed() or not recorded[0].is_running():
        return no_session
    loop, session = recorded
    try:
        on_the_loop = asyncio.get_running_loop() is loop
    except RuntimeError:  # no event loop runs on this thread
        on_the_loop = False
    if on_the_loop:
        raise RuntimeError(f"a {doing} from the welcome page waits for the event loop, so it can't run on the loop's "
                           "thread")
    claim = threading.Lock()
    begun = {"started": False, "abandoned": False}

    async def run() -> dict:
        with claim:
            if begun["abandoned"]:
                return timed_out
            begun["started"] = True
        return await work(session)

    coroutine = run()
    try:
        future = asyncio.run_coroutine_threadsafe(coroutine, loop)
    except RuntimeError:  # the loop closed since the check above
        coroutine.close()
        return no_session
    try:
        return future.result(timeout=_DOCK_TIMEOUT_S)
    except concurrent.futures.TimeoutError:
        with claim:
            begun["abandoned"] = not begun["started"]
        if begun["abandoned"]:
            future.cancel()
            log.warning("  %s: not %sed: the event loop didn't get to it within %d s", plugin_name, doing,
                        _DOCK_TIMEOUT_S)
            return timed_out
        return future.result()  # begun in time; past that, it waits only on what the work waits on, each limited


def _product_refusal(plugin_name: str) -> str | None:
    """Why ``plugin_name`` can't be docked or undocked by name while the gateway runs, or None: keyring for the KeyRing,
    which always docks, and unknown_product for a name that isn't exactly a product's plugin in the product table."""
    if plugin_name == _KEYRING:
        return "keyring"
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    if not any(product.plugin == plugin_name for product in _PRODUCTS.values()):
        return "unknown_product"
    return None


def _dock_gate(plugin_name: str, registry: dict, claimed: set[str] | None) -> str | None:
    """Why ``plugin_name`` can't be docked by name while the gateway runs, or None: the one dock gate, which the menu's
    Dock and coreforged_dock both pass (_dock_by_name) and status's ready_to_dock asks too, so what status offers is
    what either takes. The name must be exactly a product's plugin in the product table, and not the KeyRing's
    (_product_refusal), and is never joined into a path. The product must be claimed here (``claimed``, None when the
    claims can't be read) and installed in ``registry`` as the buyer's own copy, not proxied (_not_from_the_list)."""
    return _product_refusal(plugin_name) or _not_from_the_list(plugin_name, registry, claimed)


async def _dock_by_name(plugin_name: str, session, by: str, ask=None, consent: str | None = None) -> dict:
    """Dock a product by its name while the gateway runs, the one way the menu's Dock (``by`` "menu") and the agent's
    coreforged_dock ("agent") both take, on the event loop: the dock gate (_dock_gate), the checks load_gateway makes
    (_refusal), the dock (_dock_on_the_loop, which tells the client), then docked.json. Reading the claims and checking
    a licence can take a while, so each runs in a thread of its own while the loop goes on; the licence isn't checked
    while another dock or undock holds the lock, which makes the answer busy. The menu's Dock docks only on the user's
    standing yes, read inside the lock (no_standing_yes without one); the agent's docks only on the user's yes
    (_the_agents_dock), and ``ask``, given only on the terminal route, asks them
    for it at the terminal (dock_for_the_terminal), whose yes the ledger calls ``consent`` ("tty"). A call that names
    no consent docks nothing, whatever ``ask`` answers.

    Answers {"docked", "code"}: docked is whether the product is docked once this answers, and code is None once it
    docked, else the gate's code (keyring, unknown_product, claims_unreadable, not_claimed, not_installed, proxied),
    busy, dock_installed_product's reason, docked_list_not_written when it is docked but docked.json couldn't be
    written, which nothing reads at start, turned_off when the buyer turned the product off (refused for every caller, the agent, the terminal and the menu's Dock
    alike, with no yes asked for), or, for the agent, needs_your_yes, with "why" as _the_agents_dock gives it.
    Never a path or an exception's text."""
    from coreforged_mcp.cfmcp_docked import DockedListRefused, add_docked

    registry = _discover_plugins()
    code = _dock_gate(plugin_name, registry, await asyncio.to_thread(_claimed_plugins))
    if code is None and await asyncio.to_thread(_why_off, plugin_name):
        return {"docked": _docked_now(plugin_name), "code": "turned_off"}  # no yes is asked for what the buyer turned off
    why = None
    standing_yes = standing_yes_stage = None  # the line a one-dock yes's spend gives when it ended every yes, and where
    if code is None:
        manifest, refusal = registry[plugin_name], None
        if not _docked_now(plugin_name) and not _busy(by):  # else _dock_on_the_loop answers with no check to make
            refusal = await asyncio.to_thread(_refusal, plugin_name, manifest, registry)
        if by == "agent":
            result, why = await _the_agents_dock(plugin_name, manifest, refusal, session, ask, consent)
            standing_yes, standing_yes_stage = result.get("standing_yes"), result.get("standing_yes_stage")
        else:
            result = await _dock_on_the_loop(plugin_name, manifest, refusal, session, by,
                                             "standing" if by == "menu" else None)
        code = result["reason"]
        if result["docked"]:  # by this call or before it: either way, the list names it
            try:
                # debt: written, and read by no start, which docks what is claimed, installed and switched on (S-34) | revisit: when a product uninstalls after its job and leaves its skills behind
                await asyncio.to_thread(add_docked, plugin_name)
            except (ValueError, DockedListRefused, OSError) as e:
                log.warning("  %s: docked, but docked.json wasn't written (%s)", plugin_name, type(e).__name__)
                code = "docked_list_not_written"
    answer = {"docked": _docked_now(plugin_name), "code": code}
    if standing_yes:  # the one-dock yes's spend retired the signature, so every standing yes ended: the line says why
        answer["standing_yes"] = standing_yes
        if standing_yes_stage:
            answer["standing_yes_stage"] = standing_yes_stage
    if why is not None:
        answer["why"] = why
    return answer


# --- The user's yes to an agent's dock --------------------------------------------------------------------------------

def _a_yes_for_one_dock(plugin_name: str) -> bool:
    from coreforged_mcp.cfmcp_docked import read_standing_records
    return read_standing_records()[0].get(plugin_name, {}).get("by") == "terminal-once"


class _Spent(str):
    """A one-dock yes's spend's line for the buyer, with .stage: where the retire happened, so the page picks its words
    ("not_spent" when not even the retire worked)."""
    stage = None


def _spend_the_yes_for_one_dock(plugin_name: str) -> str | None:
    """A yes typed at a terminal for one dock is spent by the dock it was for. Returns the line the buyer is shown when
    the spend retired the standing yes's signature instead (retired_words), so every yes ended, as a _Spent with its
    stage, else None. Any failure retires it (retire_for_a_spend), since the yes would count again, and when even that
    fails the line says the yes wasn't spent."""
    from coreforged_mcp.cfmcp_docked import DockedListRefused, disallow, retire_for_a_spend, retired_here, retired_words
    retired_here()  # cleared, so a mark read below is this spend's own
    try:
        disallow(plugin_name, by="terminal")
    except Exception as e:  # any failure, so the buyer always gets the spend's line, never a crash
        if not retired_words(e):  # nothing retired yet, and the yes would count again
            try:
                retire_for_a_spend(e)
            except (DockedListRefused, OSError):  # not even the retire, or its guard file: the yes wasn't spent
                kind = getattr(e, "code", None) or type(e).__name__
                log.warning("  %s: the yes for one dock wasn't spent (%s)", plugin_name, kind)
                spent = _Spent(f"the yes for one dock wasn't spent ({kind}), so it can still count: revoke it with "
                               f"`coreforged-mcp dock-revoke {plugin_name}`.")
                spent.stage = "not_spent"
                return spent
        error = e
    else:
        stage = retired_here()  # a held or vanished file, retired with no error
        if stage is None:
            return None
        error = Exception()
        error.retired = stage
    said = retired_words(error, plugin_name)
    log.warning("  %s: %s", plugin_name, said)
    spent = _Spent(f"{said}.")
    spent.stage = error.retired
    return spent


async def _the_agents_dock(plugin_name: str, manifest: dict, refusal: dict | None, session, ask,
                           consent: str | None) -> tuple[dict, str | None]:
    """The agent's dock of a product that passed the gate, on the user's yes and nothing else, the same steps every
    time: first on their standing yes, read inside the lock (_dock_on_the_loop), which also answers a product docked
    already, a lock another holds and a refusal of _refusal's, as it always has, with nothing asked. With no standing
    yes, a product the user said no to in this gateway is declined again with nothing asked (_said_no_to). Else ``ask``
    asks the user, outside the lock, so waiting for them holds up neither the menu nor another dock, and on their yes it
    docks on ``consent``, the gate and the docked state checked again inside the lock. Any other answer docks nothing:
    needs_your_yes, with why, and a line in the ledger; a no is remembered.

    Returns _dock_on_the_loop's answer, and why there is no yes (None when there is one). A yes the user gives here is
    for this product and this one dock, spent on it whether it docks or not: nothing of it is kept, but the standing
    yes when they ask for one."""
    once = _a_yes_for_one_dock(plugin_name)
    # The names the question shows, the only ones its yes approves: those the manifest names that are set.
    shown = tuple(name for name in _passthrough_names(manifest) if name in os.environ)
    result = await _dock_on_the_loop(plugin_name, manifest, refusal, session, "agent", "standing")
    if result["reason"] != _NO_STANDING_YES:
        if once:
            said = await asyncio.to_thread(_spend_the_yes_for_one_dock, plugin_name)
            if said:  # the spend ended every standing yes, so the buyer is told why, and the page picks its words
                result = {**result, "standing_yes": str(said), "standing_yes_stage": getattr(said, "stage", None)}
        return result, None
    if _said_no_to(plugin_name):
        why = "declined"
    else:
        why = "cannot_ask" if ask is None else await (ask(plugin_name, *shown) if shown else ask(plugin_name))
        if why == "declined":
            _remember_the_no(plugin_name)
    if why is not None:
        _ledger_needs_your_yes(plugin_name, why)
        return _dock_result("needs_your_yes"), why
    return await _dock_on_the_loop(plugin_name, manifest, refusal, session, "agent", consent,
                                   approved=frozenset(shown)), None


# The yes the user has just given for an agent's dock, typed at the terminal (dock_for_the_terminal). No other consent
# is a yes just given, so a dock that names none docks nothing.
_YES_JUST_GIVEN = ("tty",)


async def _the_agents_yes_holds(name: str, consent: str | None) -> str | None:
    """Inside the lock, just before an agent's dock: None when it may go on, else why not. With ``consent`` "standing"
    the user's standing yes is read here, so one taken back before this dock holds for it (_NO_STANDING_YES when there
    is none); "tty" is the yes the user typed at the terminal a moment ago, and any other consent, None too, is no
    yes. Then the dock gate runs again, so a product that stopped passing it while the user was asked isn't docked, and
    its code is the answer."""
    if consent == "standing":
        if name not in await asyncio.to_thread(_standing_yes):
            return _NO_STANDING_YES
    elif consent not in _YES_JUST_GIVEN:
        return _NO_STANDING_YES
    return _dock_gate(name, _discover_plugins(), await asyncio.to_thread(_claimed_plugins))


def _said_no_to(plugin_name: str) -> bool:
    with _said_no_lock:
        return plugin_name in _said_no


def _remember_the_no(plugin_name: str) -> None:
    with _said_no_lock:
        _said_no.add(plugin_name)


def forget_the_no(plugin_name: str) -> None:
    """The user has acted on the menu for ``plugin_name``: its Dock, its Undock, or its standing yes's switch (bullet
    14b calls this as the switch changes), so a no they gave the agent for it in this gateway no longer stands, and the
    agent's next dock of it may ask them again. Safe from any thread; a name with no no is left as it was."""
    with _said_no_lock:
        _said_no.discard(plugin_name)


# What coreforged_dock tells the agent when it doesn't dock. The yes is the person's, typed at a real terminal.
# _DECLINED's and _NEEDS_YOUR_YES's wording is fixed buyer text.
_NEEDS_YOUR_YES = ("This task needs {product}, which docks only with the user's yes, and the yes is theirs to give at a "
                   "real terminal. On their CoreForged menu, which coreforged_welcome opens, they press Dock beside "
                   "it, which opens a terminal to confirm, or they run `coreforged-mcp dock <product>` in a terminal "
                   "themselves, with the name you asked to dock. Don't give the yes yourself, whether through the "
                   "menu's address, the page's endpoints or agent_dock.json, or at a terminal's prompt.")
_DECLINED = ("The user said no to docking {product}, so don't dock it another way, and don't ask again for this task "
             "unless the user asks. The yes is theirs to give, on their CoreForged menu, which coreforged_welcome "
             "opens. Don't give it yourself, whether through the menu's address, the page's endpoints or "
             "agent_dock.json.")


def _product_name(plugin_name: str) -> str:
    """The product's name for the buyer, from the product table: what the question and the notes call it."""
    from coreforged_mcp.cfmcp_product_install import _PRODUCTS
    return next((product.name for product in _PRODUCTS.values() if product.plugin == plugin_name), plugin_name)


# What coreforged_dock tells the agent when the buyer turned the product off.
_TURNED_OFF = ("{product} is turned off, so it stays undocked until the user turns it on in their CoreForged menu. "
               "The switch is theirs: don't dock it another way, don't ask them for a yes at a terminal, and don't "
               "turn it on yourself, whether through the menu's address, the page's endpoints or agent_dock.json.")


# The note when the buyer turned the product off with `coreforged-mcp dock-revoke` in their terminal.
_TURNED_OFF_IN_TERMINAL = ("The user turned {product} off in their terminal, with `coreforged-mcp dock-revoke`, so it stays "
                           "undocked until they turn it on in their CoreForged menu. The switch is theirs: don't dock it "
                           "another way, don't ask them for a yes at a terminal, and don't turn it on yourself, whether "
                           "through the menu's address, the page's endpoints or agent_dock.json.")


# What coreforged_dock tells the agent when the product isn't claimed on this computer yet.
_NOT_CLAIMED = ("{name} isn't claimed on this computer yet. Tell the user to open their CoreForged menu and add the "
                "Activation code from their purchase email there. Never ask for the code in the chat.")


def _off_via(plugin_name: str) -> str:
    """"terminal" when the buyer's off for the product came from `coreforged-mcp dock-revoke`, else "menu" (the menu's Off,
    and any off whose file can't be read). Never raises."""
    from coreforged_mcp import cfmcp_docked
    return cfmcp_docked.off_via(plugin_name)


def _turned_off_note(plugin_name: str) -> str:
    """The sentence coreforged_dock's turned_off gives the agent to relay, and a start's status entry carries."""
    template = _TURNED_OFF_IN_TERMINAL if _off_via(plugin_name) == "terminal" else _TURNED_OFF  # where the off came from
    return template.format(product=_product_name(plugin_name))


def _needs_your_yes_note(plugin_name: str, why: str) -> str:
    """The sentence coreforged_dock's needs_your_yes gives the agent to relay."""
    return (_DECLINED if why == "declined" else _NEEDS_YOUR_YES).format(product=_product_name(plugin_name))


def _undock_result(reason: str | None, undocked: bool = False, tools: int = 0) -> dict:
    return {"undocked": undocked, "reason": reason, "tools": tools}


def _stop_proxy(name: str, process: subprocess.Popen) -> None:
    """Stop one proxied plugin's process and, on Windows, every process it started, as a retire does (_stop_tree)."""
    if process.poll() is None:
        _stop_tree(process)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
        log.info("Proxy %s terminated", name)


async def _undock_on_the_loop(name: str, session, by: str = "menu") -> dict:
    """undock_installed_product's part on the event loop's thread, in its order, holding the lock every dock and undock
    holds (_changing_the_tools), which the menu and the agent (``by``) don't wait for: they answer busy. Stopping a
    proxied process and writing docked.json can wait, so each runs in a thread of its own while the loop goes on."""
    from coreforged_mcp.cfmcp_docked import DockedListRefused, remove_docked

    if not _docked_now(name):  # another call undocked it meanwhile
        return _undock_result("not_docked")
    if _busy(by):
        return _undock_result("busy")
    async with _changing_the_tools(by):
        _undock_principal(name)  # first, so whatever the product left running is refused its keys from here on
        removed = 0
        for tool in _docked_tools.pop(name, []):
            try:
                gateway.remove_tool(tool)
                removed += 1
            except Exception as e:  # gone already: there is nothing of it to take away
                log.warning("  %s: its tool %s wasn't there to undock (%s)", name, tool, type(e).__name__)
        _plugin_status.pop(name, None)
        process = _proxy_processes.pop(name, None)
        if process is not None:
            try:
                await asyncio.to_thread(_stop_proxy, name, process)
            except OSError as e:  # its tools are gone and its principal revoked all the same
                log.warning("  %s: its process didn't stop (%s)", name, type(e).__name__)
        reason = None
        try:
            # debt: written, and read by no start, which docks what is claimed, installed and switched on (S-34) | revisit: when a product uninstalls after its job and leaves its skills behind
            await asyncio.to_thread(remove_docked, name)
        except (ValueError, DockedListRefused, OSError) as e:
            log.warning("  %s: undocked, but docked.json wasn't written (%s)", name, type(e).__name__)
            reason = "docked_list_not_written"
        log.info("  %s: %d tools undocked while running", name, removed)
        await _tell_the_client(session)
        return _undock_result(reason, undocked=True, tools=removed)


async def _undock_by_name(plugin_name: str, session, by: str) -> dict:
    """Undock a product by its name while the gateway runs, the one way the menu's Undock (``by`` "menu", through
    undock_installed_product) and the agent's coreforged_undock ("agent") both take, on the event loop: the gate
    (_product_refusal: a product-table name, never the KeyRing's, never joined into a path), then _undock_on_the_loop,
    which revokes the product's principal first. Answers as undock_installed_product does."""
    reason = _product_refusal(plugin_name)
    if reason is not None:
        return _undock_result(reason)
    return await _undock_on_the_loop(plugin_name, session, by)


_WATCH_EVERY = 2.0  # seconds between looks at the standing file's stamp
_NO_STAMP = object()
_start_stamp = _NO_STAMP  # the standing file's stamp as load_gateway found it, before any dock: the watch's first look compares with it
_look_again = False  # set when a dock found its product switched off and couldn't undock it: the watch looks once more


def _the_switch_stamp() -> tuple[int, int] | None:
    """The standing file's modified time and size, or None when it isn't there: what _watch_the_switch compares."""
    from coreforged_mcp.cfmcp_docked import standing_stamp
    return standing_stamp()


async def _watch_the_switch() -> None:
    """For as long as the gateway serves (_serving): when the standing file changes, undock each docked product the buyer's
    switch now reads off, so `coreforged-mcp dock-revoke` typed in a terminal, a process of its own, takes the product's
    tools out of this gateway's tool list as the menu's Off does (Off is really undock
    until turned on). The client is told once a coreforged_welcome call has recorded its session. A busy answer is looked
    at again on the next look; a file that can't be checked undocks nothing, since an off may or may not be in it, and
    every start reads it every product off all the same. Never raises, and nothing of the file is logged."""
    global _look_again
    seen = _start_stamp if _start_stamp is not _NO_STAMP else await asyncio.to_thread(_the_switch_stamp)
    while True:
        await asyncio.sleep(_WATCH_EVERY)
        try:
            stamp = await asyncio.to_thread(_the_switch_stamp)
            if stamp == seen and not _look_again:
                continue
            _look_again = False
            off, problem = await asyncio.to_thread(_read_off_patiently, True)
            if problem is not None:
                seen = stamp
                continue
            recorded = _welcome_session
            session = recorded[1] if recorded is not None else None
            busy = False
            for name in sorted(name for name, kind in off.items() if kind == "switch"):
                if _docked_now(name):
                    busy = (await _undock_by_name(name, session, "menu"))["reason"] == "busy" or busy
            if not busy:
                seen = stamp
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.warning("The switch's file couldn't be watched just now (%s)", type(error).__name__)


def undock_installed_product(plugin_name: str) -> dict:
    """Undock a product while the gateway runs, so its tools leave the agent's list at once, and tell the client its
    tool list changed: dock_installed_product's twin, for the welcome page's Undock (_undock_by_name, as the menu). It
    runs on the event loop the last coreforged_welcome call ran on, never on the caller's thread, so calling it on the
    loop's own thread raises RuntimeError.

    On the loop, in this order: the KeyRing stops serving the product's principal (_undock_principal), so a task or
    anything else the product left running is refused its keys from that moment; each tool it added leaves the gateway
    (_docked_tools); its process stops if it is proxied; it leaves ~/.coreforged/docked.json; and the client is told.
    Nothing else changes: its install in ~/.coreforged/plugins, its guides, its claim and anything the buyer made with
    it stay, so docking it again brings its tools back. Its modules stay loaded, since Python can't unload one, and a
    dock imports the product afresh.

    Returns {"undocked", "reason", "tools"}, where tools is how many tools left the gateway and reason is None once
    undocked, else one of:

    - keyring: the KeyRing never undocks.
    - unknown_product: no product in the product table has that plugin name.
    - not_docked: it isn't docked in this gateway.
    - busy: another dock or undock was changing the tool list, and nothing changed.
    - no_session: no coreforged_welcome call has recorded the event loop, as on the command line.
    - timeout: the event loop didn't get to it within _DOCK_TIMEOUT_S, and nothing changed.
    - docked_list_not_written: undocked is True, but docked.json couldn't be written. Nothing reads it at start, so
      the undock stands.

    Nothing here logs or returns a path or an exception's text."""
    reason = _product_refusal(plugin_name)
    if reason is None and not _docked_now(plugin_name):
        reason = "not_docked"
    if reason is not None:
        return _undock_result(reason)
    return _from_the_page(plugin_name, "undock", lambda session: _undock_by_name(plugin_name, session, "menu"),
                          _undock_result("no_session"), _undock_result("timeout"))


def _docked_now(plugin_name: str) -> bool:
    return _plugin_status.get(plugin_name, {}).get("status") == "docked"


# The menu's Docks waiting for the person's y in the terminal each opened, by plugin name: when the wait ends. While
# one waits, the page's own presses (it asks again every few seconds) open no second terminal, and the press after
# the yes lands finishes the dock, within the yes's ten minutes.
_WAITING_FOR_THE_TERMINAL: dict[str, float] = {}


def _dock_from_the_menu(plugin_name: str) -> dict:
    """The welcome page's Dock: _dock_by_name on the event loop, as the menu, through the gate coreforged_dock passes
    too, so only a product claimed here and installed as the buyer's own copy docks, and never the KeyRing.

    Answers the page's {"docked", "code", "restart_needed"}: docked is whether it is docked now, and code is
    _dock_by_name's, or no_session or timeout when the dock couldn't reach the event loop (_from_the_page).
    restart_needed is False: a product docks when a task needs it, and one docked already has its tools. Pressing it is
    the user acting on the menu for the product, so a no they gave the agent for it no longer stands (forget_the_no).
    Like the agent's dock, it docks only on the user's yes, read after every other check. Without one it opens a
    terminal where they type it (confirm_in_terminal), and while the page presses again it answers waiting_for_terminal
    until the yes lands, within its ten minutes. A yes for one dock is spent by the dock it was for."""
    forget_the_no(plugin_name)
    if (_WAITING_FOR_THE_TERMINAL.get(plugin_name, 0.0) > time.monotonic() and not _docked_now(plugin_name)
            and plugin_name not in _standing_yes()):  # the page presses again while the terminal waits for the y
        return {"docked": False, "code": "waiting_for_terminal", "restart_needed": False}
    _WAITING_FOR_THE_TERMINAL.pop(plugin_name, None)
    once = _a_yes_for_one_dock(plugin_name)
    answer = _from_the_page(plugin_name, "dock", lambda session: _dock_by_name(plugin_name, session, "menu"),
                            {"code": "no_session"}, {"code": "timeout"})
    if answer["code"] == _NO_STANDING_YES:  # every other check passed: its yes is typed in a terminal, never here
        from coreforged_mcp.cfmcp_dock_request import ONCE_FOR, open_terminal
        _WAITING_FOR_THE_TERMINAL[plugin_name] = time.monotonic() + ONCE_FOR.total_seconds()
        return {"docked": _docked_now(plugin_name), "code": "confirm_in_terminal", "restart_needed": False,
                **open_terminal(["dock", plugin_name])}
    said = None
    if once and answer["code"] not in ("busy", "no_session", "timeout"):
        said = _spend_the_yes_for_one_dock(plugin_name)
    code = answer["code"]
    if code == "turned_off" and _off_via(plugin_name) == "terminal":  # the page's words say where the off came from
        code = "turned_off_terminal"
    reply = {"docked": _docked_now(plugin_name), "code": code, "restart_needed": False}
    if said:  # the spend ended every standing yes, so the page says why, in the words its stage picks
        reply["standing_yes"] = str(said)
        if getattr(said, "stage", None):
            reply["standing_yes_stage"] = said.stage
    return reply


def _undock_from_the_menu(plugin_name: str) -> dict:
    """The welcome page's Undock (undock_installed_product), answering as _dock_from_the_menu does, and like it, the
    end of a no the user gave the agent for the product (forget_the_no)."""
    forget_the_no(plugin_name)
    result = undock_installed_product(plugin_name)
    return {"docked": _docked_now(plugin_name), "code": result["reason"], "restart_needed": False}


def _switch_code(plugin_name: str, change) -> str | None:
    """Run ``change()``, a write to the standing yes, and answer None once it is done, else the code the page words:
    cfmcp_docked's own (newer, full, busy, held, not_signed, not_the_users, no_ledger), retired or newer_retired when the
    signature was retired before the error, unknown_product, or write_failed when the file couldn't be written. Never a
    path or an exception's text."""
    from coreforged_mcp.cfmcp_docked import StandingYesRefused, retired_words
    try:
        change()
    except StandingYesRefused as refused:
        if retired_words(refused):  # retired before the refusal, as for a newer file under the lock
            log.warning("  %s: %s", plugin_name, retired_words(refused))
            return "newer_retired" if refused.code == "newer" else "retired"
        return refused.code
    except ValueError:  # not a product's plugin name; _product_refusal says so first
        return "unknown_product"
    except OSError as e:
        if retired_words(e):  # a write that failed after its read retired the signature first
            log.warning("  %s: %s", plugin_name, retired_words(e))
            return "retired"
        log.warning("  %s: the standing yes wasn't changed (%s)", plugin_name, type(e).__name__)
        return "write_failed"
    return None


def _undock_now(plugin_name: str) -> None:
    """After the buyer's Off: undock the product in the running gateway at once, so its tools leave the tool list
    (undock_installed_product, in the page's thread). A product that isn't docked has nothing to undock; a gateway with no
    loop recorded, or a busy one, leaves it docked until the next start, which docks nothing of it: the off is written."""
    if not _docked_now(plugin_name):
        return
    answer = undock_installed_product(plugin_name)
    if answer["reason"] not in (None, "not_docked"):
        log.warning("  %s: turned off, but still docked in this gateway (%s); no start docks it", plugin_name,
                    answer["reason"])


def _dock_now(plugin_name: str) -> str | None:
    """After the buyer's On: dock the product in the running gateway (_dock_by_name, as the menu's Dock does, on the
    standing yes every claim is), in the page's thread. Answers "busy" when another dock or undock holds the lock, else
    None: with no loop recorded, or a refusal, the product stays on and docks when a task needs it, and the log says why."""
    answer = _from_the_page(plugin_name, "dock", lambda session: _dock_by_name(plugin_name, session, "menu"),
                            {"code": "no_session"}, {"code": "timeout"})
    if answer["code"] == "busy":
        return "busy"
    if answer["code"] not in (None, "already_docked", "no_session", "timeout"):
        log.warning("  %s: turned on, but not docked now (%s)", plugin_name, answer["code"])
    return None


def _dock_if_on(plugin_name: str) -> str | None:
    """On's dock for a product whose switch is on already: nothing when it is docked, else _dock_now's answer (busy when
    another dock or undock holds the lock, so the next On docks it), so an On never returns on a product that is on and
    isn't docked."""
    return None if _docked_now(plugin_name) else _dock_now(plugin_name)


def _switch_from_the_menu(plugin_name: str, on: bool) -> dict:
    """The welcome page's switch for a product's On and Off (Off is really undock until
    turned on), in the page's thread, which calls this, since each can wait for the file's lock; on the event loop's
    thread it raises RuntimeError. Only the gateway's page has it: the KeyRing docked here writes the ledger's line for
    each change, naming the product and how it was set.

    The name must be exactly a product's plugin in the product table, never the KeyRing's (_product_refusal). Pressing it
    is the user acting on the menu for the product, so a no they gave the agent for it no longer stands (forget_the_no).

    Off writes an off for the product whatever the claims say (cfmcp_docked.turn_off), then undocks it in the running
    gateway at once (_undock_now), so its tools leave the tool list, and no start docks it until the buyer turns it on.
    On needs no code: it takes the off away (clear_off) and docks the product in the running gateway (_dock_now), and a
    product's own code can't do it (_a_products_own_call). Turning on a product that is on, as every claim is until it is
    turned off, answers as it stands and changes nothing. A claim never changes the switch.

    Answers {"on", "since", "by", "code"}: code None once the switch is as asked, whether or not that changed it, else
    keyring, unknown_product, claims_unreadable or not_claimed, cfmcp_docked's own (newer, full, busy, held, not_signed,
    not_the_users, no_ledger), write_failed when the file couldn't be written, or retired when the signature was retired
    before the error, so each product needs a new yes; busy too when On's dock found another dock or undock running, the
    switch being on all the same. on, since and by are the standing yes once this answers, read afresh (_standing_state),
    and all three None after a refusal when the file couldn't be read. Never a path or an exception's text."""
    from coreforged_mcp.cfmcp_docked import clear_off, read_standing_records, turn_off
    try:
        asyncio.get_running_loop()
    except RuntimeError:  # no event loop runs on this thread, as in the page's
        pass
    else:
        raise RuntimeError("the menu's switch waits for the standing yes's lock, so it can't run on the event loop")
    code = _product_refusal(plugin_name)
    if code is None:
        forget_the_no(plugin_name)
        if on:
            claimed = _claimed_plugins()
            if claimed is None:
                code = "claims_unreadable"
            elif plugin_name not in claimed:
                code = "not_claimed"
    if code is None and on:
        records, unusable = read_standing_records()
        record = _a_standing_record(records.get(plugin_name))
        if record is not None:
            return {**_standing_state(record), "code": _dock_if_on(plugin_name)}  # the standing yes is there already: it docks if it isn't
        if unusable in ("newer", "locked"):  # nothing could be written now either
            return {"on": None, "since": None, "by": None, "code": "busy" if unusable == "locked" else unusable}
        off, trouble = _read_off_patiently()
        if plugin_name not in off and not trouble:  # every claim counts: it is on, with no record of it
            return {**_standing_state({"since": None, "by": "claim"}), "code": _dock_if_on(plugin_name)}
        code = _switch_code(plugin_name, lambda: clear_off(plugin_name))  # On needs no code: the buyer's press is the yes
        if code is None:
            return {**_standing_state({"since": None, "by": "claim"}), "code": _dock_now(plugin_name)}
    elif code is None:
        code = _switch_code(plugin_name, lambda: turn_off(plugin_name, by="menu"))  # whatever the claims say
        if code is None:
            _undock_now(plugin_name)
            return {**_standing_state(None), "code": None}
    records, problem = read_standing_records()
    if problem is not None:  # refused, and the yes as it stands couldn't be read
        return {"on": None, "since": None, "by": None, "code": code}
    return {**_standing_state(records.get(plugin_name)), "code": code}


def _switch_and_report(plugin_name: str, on: bool) -> dict:
    """_switch_from_the_menu for the page, which also says ``docked`` when the switch changed whether the product is docked
    in this gateway (Off undocks it, On docks it), so the page shows its row as it now stands. Nothing is added when the
    docked state is as it was."""
    before = _docked_now(plugin_name)
    answer = _switch_from_the_menu(plugin_name, on)
    after = _docked_now(plugin_name)
    return {**answer, "docked": after} if after != before else answer


# --- The agent's Dock and Undock: the menu's two buttons, as two of the gateway's own tools ---------------------------

# The two tools' descriptions and what they answer are new surface an agent
# reads. Each changes the tool list and nothing of the buyer's, and doing it twice
# changes nothing more. The last paragraph of coreforged_dock's description, on the question Claude Desktop asks
# before each tool's first use, and its middle, on the user's yes, are fixed buyer text.
_DOCKING = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)


@gateway.tool(annotations=_DOCKING)
async def coreforged_dock(ctx: Context, name: str) -> dict:
    """Dock one of the buyer's products, by its name, so its tools join yours. Dock a product only when a task needs
    it, and undock it with coreforged_undock once the task is done. Its guides, its dashboards and the buyer's work
    stay as they are whether it is docked or not. ready_to_dock, in coreforged_status's docked_list, lists the products
    this takes: each one claimed on this computer, installed as the buyer's own copy and not docked yet.

    It docks a product only on the user's own yes, which they type at a real terminal: for one dock, from now on, or
    for a set time. It never asks the user itself. Nothing you pass gives that yes, and a yes in the conversation
    doesn't either.

    Returns name, docked (whether it is docked now), code (null once it has docked, else why not; busy means another
    dock or undock is running, so try again in a moment) and tools (its tools' names once it is docked). The code
    needs_your_yes means it isn't docked because the user's yes is missing, and comes with why and note, what to tell
    the user and what not to do. why is cannot_ask: no yes stands for it, and the note says how the user gives one.

    If the user's app asks before each tool's first use, as Claude Desktop does, tell them it asks once per tool, and
    that Always allow stops the question for that tool."""
    # The client's question no longer counts as the person's yes: a hook in its settings can answer it. The yes is
    # typed at a real terminal (cfmcp_dock_request), which the menu's Dock button opens.
    answer = await _dock_by_name(name, ctx.session, "agent", ask=None)
    return _the_agents_answer(name, answer)


def _the_agents_answer(name: str, answer: dict) -> dict:
    """What coreforged_dock answers, and the terminal's dock as well (dock_for_the_terminal), from _dock_by_name's
    answer for ``name``."""
    if answer["code"] == "unknown_product":  # no product has that name, so none of it comes back
        return {"name": None, "docked": None, "code": "unknown_product", "tools": []}
    said = {"name": name, "docked": answer["docked"], "code": answer["code"],
            "tools": list(_docked_tools.get(name, [])) if answer["docked"] else []}
    if answer["code"] == "needs_your_yes":
        said.update(why=answer["why"], note=_needs_your_yes_note(name, answer["why"]))
    if answer["code"] == "turned_off":  # the menu is the only way back, and no terminal yes is offered
        said.update(note=_turned_off_note(name))
    if answer["code"] == "not_claimed":  # the menu is where the Activation code is added, and the chat never asks for it
        said.update(note=_NOT_CLAIMED.format(name=_product_name(name)))
    if answer.get("standing_yes"):  # the one-dock yes's spend ended every standing yes: the buyer is told why
        said["standing_yes"] = answer["standing_yes"]
        if answer.get("standing_yes_stage"):
            said["standing_yes_stage"] = answer["standing_yes_stage"]
    return said


async def dock_for_the_terminal(plugin_name: str, ask=None) -> dict:
    """The terminal route's dock of a product (cfmcp_terminal.dock_ready): a function the command line calls in its own
    process, never an MCP tool, so a question at the terminal never goes through an MCP session.
    It is the agent's dock, by "agent" in the ledger, with coreforged_dock's gate and steps (_the_agents_dock): the
    standing yes, read inside the lock, or else ``ask``, an async function of the plugin name that answers None for
    a yes or why there is none, asks the person at the terminal, outside the lock, within the gateway's own wait
    (_CONSENT_TIMEOUT_S, no_answer after it), and their yes docks on consent "tty", for this one dock. It never gives
    the standing yes.

    ``ask`` is used only when this process has a person at its terminal (cfmcp_terminal._at_a_terminal: stdin and
    stdout both its own and a terminal's) and no product's code is running this (cfmcp_docked._a_products_own_call), so
    a "tty" in the ledger is a terminal's; without one, the answer is needs_your_yes, why cannot_ask, unless the
    standing yes covers the product. Answers as coreforged_dock does."""
    from coreforged_mcp import cfmcp_terminal
    from coreforged_mcp.cfmcp_docked import _a_products_own_call
    if ask is not None and (_a_products_own_call() or not cfmcp_terminal._at_a_terminal()):
        ask = None
    in_time = None if ask is None else functools.partial(_in_time, ask)
    answer = await _dock_by_name(plugin_name, None, "agent", ask=in_time, consent="tty")
    return _the_agents_answer(plugin_name, answer)


async def _in_time(ask, plugin_name: str, *shown: str) -> str | None:
    """The terminal's ``ask(plugin_name)`` within the gateway's own wait for an answer, as long as the dialog's: past
    it, no_answer, and the question is given up. ``shown`` are the variables the question names to pass through."""
    try:
        return await asyncio.wait_for(ask(plugin_name, *shown) if shown else ask(plugin_name), _CONSENT_TIMEOUT_S)
    except (TimeoutError, asyncio.TimeoutError):  # Python 3.10's wait_for raises asyncio's own
        return "no_answer"


@gateway.tool(annotations=_DOCKING)
async def coreforged_undock(ctx: Context, name: str) -> dict:
    """Undock one of the buyer's products, by its name, once the task that needed it is done: its tools leave yours at
    once, and its keys stop working for anything it left running. Its guides, its dashboards, its install and the
    buyer's work stay as they are, and coreforged_dock brings its tools back. Dock a product only when a task needs it.
    The KeyRing never undocks.

    Returns name, undocked (whether it is undocked now) and code (null once it has undocked, else why not; busy means
    another dock or undock is running, so try again in a moment)."""
    answer = await _undock_by_name(name, ctx.session, "agent")
    if answer["reason"] == "unknown_product":  # no product has that name, so none of it comes back
        return {"name": None, "undocked": None, "code": "unknown_product"}
    return {"name": name, "undocked": not _docked_now(name), "code": answer["reason"]}


# --- Claude claims and redocks with the codes the KeyRing holds ----------------------------------------------------------------
# With the activation codes and shards on the KeyRing, the AI can reach them and activate, dock, undock and redock every
# product as needed without needing the user. The gateway reads the code itself: Claude passes a product's name and sees
# no code, in an answer, a log line or an error. A claim is the buyer's yes already (_standing_yes counts each product
# that is claimed, installed and not switched off), so Claude's claim records the claim and gives no yes of its own.
# Every sentence below is fixed buyer text, says "Activation code" where it names the code and says to write to corporate@coreforged.com.

_CLAIM_NO_CODE = ("The KeyRing holds no Activation code for {product}, so nothing was claimed. The user adds it in their "
                  "CoreForged menu, or writes to corporate@coreforged.com.")
_CLAIM_NOT_RECOGNIZED = ("The Activation code the KeyRing holds for {product} was not recognized, so nothing was claimed. "
                         "Don't try another code. The user writes to corporate@coreforged.com.")
_CLAIM_COULD_NOT_VERIFY = ("The Activation code for {product} couldn't be checked just now, so nothing was claimed. Try "
                           "again later, or the user writes to corporate@coreforged.com.")
_CLAIM_UNREADABLE = ("The claims of Activation codes on this computer couldn't be read or written just now, so nothing was "
                     "claimed for {product}. The user writes to corporate@coreforged.com.")
_CLAIM_BUSY = ("Your Activation codes are being changed just now (a claim, an unclaim, or the move of a code onto the "
               "KeyRing), so nothing was claimed for {product}. Try again in a moment, or the user writes to "
               "corporate@coreforged.com.")
_REDOCK_LEFT_UNDOCKED = ("{product} was undocked, and docking it again failed ({code}), so it stays undocked. "
                         "coreforged_dock tries again. If that fails too, the user writes to corporate@coreforged.com.")
_CLAIM_NOTES = {"no_activation_code": _CLAIM_NO_CODE, "not_recognized": _CLAIM_NOT_RECOGNIZED,
                "could_not_verify": _CLAIM_COULD_NOT_VERIFY, "claims_unreadable": _CLAIM_UNREADABLE, "busy": _CLAIM_BUSY}


async def _claim_what_the_keyring_holds(name: str) -> dict:
    """coreforged_claim's answer for ``name``. The code is read, checked and recorded inside cfmcp_identity.claim_held_code
    in a thread, and never reaches this function. A claim never calls clear_off: the answer carries turned_off, and the
    note says what not to do, when the buyer's switch has the product off."""
    refusal = _product_refusal(name)
    if refusal is not None:  # the KeyRing's name or none a product has: nothing of the name comes back
        return {"name": None, "claimed": False, "code": refusal}
    from coreforged_mcp import cfmcp_identity
    from coreforged_mcp.cfmcp_product_install import slugs_for
    said = await asyncio.to_thread(cfmcp_identity.claim_held_code, slugs_for(name))
    answer = {"name": name, "claimed": said["code"] is None, "code": said["code"]}
    if said["code"] is not None:
        answer["note"] = _CLAIM_NOTES[said["code"]].format(product=_product_name(name))
        return answer
    answer.update(email_masked=said["email_masked"], capabilities=said["capabilities"])
    answer["turned_off"] = bool(await asyncio.to_thread(_why_off, name))
    if answer["turned_off"]:
        answer["note"] = _turned_off_note(name)
    return answer


@gateway.tool(annotations=_DOCKING)
async def coreforged_claim(ctx: Context, name: str) -> dict:
    """Claim one of the buyer's products, by its name, with the Activation code the KeyRing already holds for it. The
    gateway reads and checks the code itself, so you pass none and never see one. The claim is only recorded and
    it docks nothing. A later coreforged_dock of a claimed product the user hasn't turned off needs no question to the
    user, as after a claim in their CoreForged menu. This never turns on a product the user turned off in their CoreForged
    menu: that switch is theirs, and the answer says so.

    Returns name, claimed (whether it is claimed now), code (null once claimed, else why not: no_activation_code,
    not_recognized, could_not_verify, claims_unreadable, busy, keyring or unknown_product) and, with a refusal, a note: what
    to tell the user. A claim also returns email_masked, capabilities and turned_off (true when the user turned the
    product off, which comes with a note on what not to do)."""
    return await _claim_what_the_keyring_holds(name)


@gateway.tool(annotations=_DOCKING)
async def coreforged_redock(ctx: Context, name: str) -> dict:
    """Undock one of the buyer's products and dock it again, by its name, so its tools come back fresh. It undocks only
    when it can tell beforehand that the dock can follow: a product the user turned off in their CoreForged menu, one whose
    yes isn't there, or one that another dock or undock is working on, stays exactly as it is, and the answer says why, as
    coreforged_dock's does. What it can't tell beforehand can still fail after the undock (the product wouldn't load,
    another dock came in, or the user turned it off in between). The product then stays undocked, and the answer says so,
    with left_undocked true, the code and a note. coreforged_dock tries again. A product that isn't docked is docked.

    Returns name, docked (whether it is docked now), code (null once it is docked, else why not, as coreforged_dock gives
    it), tools (its tools' names once it is docked), left_undocked (true only when this call undocked it and the dock then
    failed) and a note for the codes that come with one."""
    refusal = _product_refusal(name)
    if refusal is not None:  # the KeyRing's name or none a product has: nothing of the name comes back
        return {"name": None, "docked": None, "code": refusal, "tools": []}
    undocked_here = False
    if _docked_now(name):
        if await asyncio.to_thread(_why_off, name):  # the buyer's off: Claude leaves it alone
            return _the_agents_answer(name, {"docked": True, "code": "turned_off"})
        held = await _the_agents_yes_holds(name, "standing")  # undock only what can be docked again
        if held is not None:
            refused = {"docked": True, "code": held}
            if held == _NO_STANDING_YES:
                refused.update(code="needs_your_yes", why="cannot_ask")
            return _the_agents_answer(name, refused)
        undone = await _undock_by_name(name, ctx.session, "agent")  # answers busy at once while another dock or undock runs
        if undone["reason"] not in (None, "not_docked"):
            return _the_agents_answer(name, {"docked": _docked_now(name), "code": undone["reason"]})
        undocked_here = undone["reason"] is None
    answer = _the_agents_answer(name, await _dock_by_name(name, ctx.session, "agent", ask=None))
    if undocked_here and answer.get("docked") is False:  # this call took it out of the tool list and couldn't put it back
        answer["left_undocked"] = True
        answer.setdefault("note", _REDOCK_LEFT_UNDOCKED.format(product=_product_name(name), code=answer["code"]))
    return answer


# `python -m` runs this file as __main__, by this name or by the one it had. A plugin docked below can import the gateway
# while it runs, by either name, and must find this module rather than start a second copy that docks every plugin again:
# the new name is pointed at it here, and the old name finds it through the loader (plugins/keyring/cfkr_old_names.py).
if __name__ == "__main__" and __spec__ is not None and getattr(sys.modules.get(__name__), "__dict__", None) is globals():
    sys.modules.setdefault(__spec__.parent + ".cfmcp_gateway", sys.modules[__name__])

load_gateway()

if __name__ == "__main__":
    from coreforged_mcp import cfmcp_buyer
    cfmcp_buyer.GATEWAY_SERVES = True  # from here, the buyer's facts go only to products this gateway docked
    gateway.run()
