"""Shared loaders for Paid Media Manager (PMM) plugin tests.

Every module loads straight from src/ by file path via importlib, never via
`import coreforged_mcp...`, for the same two reasons dam_fixtures.py gives: the
`paid-media` directory has a hyphen, so no dotted import reaches it, and the
pip-installed coreforged_mcp in site-packages can be a stale copy.

PMM's own modules load under the private names the plugin itself uses
(_pmm_journey, _pmm_keyring, ...); nothing here registers a bare sibling name.
"""
import contextlib
import importlib.util
import json
import os
import shutil
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src" / "coreforged_mcp"
PLUGINS = SRC / "plugins"
PMM_DIR = PLUGINS / "paid-media"
DAM_DIR = PLUGINS / "digital-analytics"
KEYRING_DIR = PLUGINS / "keyring"
GATEWAY_PY = SRC / "cfmcp_gateway.py"

KEYRING_MODULE = "_coreforged_plugin_keyring"

PMM_TOOLS = {
    "pmm_status",
    "pmm_verify_setup",
    "pmm_google_ads_request",
    "pmm_journey_status",
    "pmm_journey_discover",
    "pmm_journey_advance",
    "pmm_gate_check",
}

# Fabricated, never-real values. If one of these strings appears in any tool
# output, a credential value leaked.
MARKERS = {
    # Shaped to pass the KeyRing's intake validators (KEYRING-220 S-70/S-71): a Desktop
    # client's id ends in .apps.googleusercontent.com, and a customer ID is 10 digits.
    "cf-gads-oauth-client": '{"installed": {"client_id": "pmmmark-clientid.apps.googleusercontent.com", "client_secret": "PMMMARK-CLIENTSECRET"}}',
    "cf-gads-refresh-token": "PMMMARK-REFRESH-1//0abc",
    "cf-gads-customer-id": "2222222222",
    "cf-gads-login-customer-id": "1111111111",
}
MARK = "PMMMARK"

SERVICES = {
    "cf-gads-oauth-client": "google-oauth",
    "cf-gads-refresh-token": "google-oauth",
    "cf-gads-customer-id": "google-ads",
    "cf-gads-login-customer-id": "google-ads",
}


def load_module(name: str, path: Path):
    """Load a module fresh from an absolute file path, registered under `name`."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# The oldest gateway plugin.json says PMM runs on. Tests that load PMM's server.py present a gateway
# at exactly this version unless they say otherwise, whichever copy of coreforged_mcp the process has.
GATEWAY_OK = json.loads((PMM_DIR / "plugin.json").read_text(encoding="utf-8"))["min_gateway"]


@contextlib.contextmanager
def gateway_at(version):
    """`coreforged_mcp.__version__` reads `version` inside the block (none at all when `version` is
    None), the way `coreforged-mcp --version` reads it. PMM's server.py checks the running gateway
    that way and stops on one older than plugin.json's min_gateway, and the copy in site-packages
    here can be 1.1.0, so a test says which gateway it runs on. A stand-in package is registered
    when none can be imported, and everything is put back on the way out."""
    try:
        import coreforged_mcp
        stand_in = False
    except ImportError:
        coreforged_mcp = types.ModuleType("coreforged_mcp")
        sys.modules["coreforged_mcp"] = coreforged_mcp
        stand_in = True
    had = "__version__" in vars(coreforged_mcp)
    old = vars(coreforged_mcp).get("__version__")
    if version is None:
        vars(coreforged_mcp).pop("__version__", None)
    else:
        coreforged_mcp.__version__ = version
    try:
        yield coreforged_mcp
    finally:
        if stand_in:
            sys.modules.pop("coreforged_mcp", None)
        elif had:
            coreforged_mcp.__version__ = old
        else:
            vars(coreforged_mcp).pop("__version__", None)


def load_pmm_server(name: str = "_pmm_server_test", plugin_dir: Path = PMM_DIR, gateway_version=GATEWAY_OK):
    with gateway_at(gateway_version):
        return load_module(name, Path(plugin_dir) / "server.py")


def load_pmm_journey(name: str = "_pmm_journey_test"):
    return load_module(name, PMM_DIR / "journey.py")


def load_pmm_version(name: str = "_pmm_version_test"):
    return load_module(name, PMM_DIR / "_version.py")


def load_keyring(monkeypatch):
    """Load the KeyRing plugin's server.py by path and dock it where the gateway
    would (sys.modules["_coreforged_plugin_keyring"]); monkeypatch restores it.
    Load it after the HOME fixture: its file paths are fixed at import."""
    spec = importlib.util.spec_from_file_location("_pmm_test_keyring_server", KEYRING_DIR / "cfkr_server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setitem(sys.modules, KEYRING_MODULE, mod)
    return mod


def load_intake():
    return load_module("_pmm_test_keyring_intake", KEYRING_DIR / "cfkr_intake.py")


def _seed_refresh_token(intake, grant: str, value: str, description: str | None) -> None:
    """The refresh token has one intake path, `keyring oauth` (KEYRING-220 S-71), which needs a
    person at a terminal and Google's consent. Store it the way that command's last step does
    once a consent comes back: the same manifest entry, grant and ledger line, via
    oauth-loopback. Only the browser and Google are left out."""
    gads = intake._google_ads()
    decl = gads.declared(gads.REFRESH_TOKEN)
    principal = intake._grant_principal(grant)
    store_source, store_target = intake._store_path()
    manifest_source, manifest_target = intake._state_path("secret_manifest.json")
    perms_source, perms_target = intake._state_path("permissions.json")
    secrets = intake._load_store(store_source)
    replaced = gads.REFRESH_TOKEN in secrets
    manifest = intake._manifest_with(intake._read_json(manifest_source), gads.REFRESH_TOKEN,
                                     decl.service, description, decl, via="oauth-loopback")
    perms = intake._permissions_with(intake._read_json(perms_source), principal, gads.REFRESH_TOKEN)
    entry = {"status": "replaced" if replaced else "added", "agent": "intake",
             "secret": gads.REFRESH_TOKEN, "service": decl.service, "via": "oauth-loopback",
             "grant": principal}
    secrets[gads.REFRESH_TOKEN] = decl.validate(value)
    intake._commit(store_target, secrets, [(manifest_target, manifest), (perms_target, perms)], entry)


def keyring_add(tmp_path: Path, name: str, grant: str = "pmm", value: str | None = None,
                description: str | None = None, replace: bool = False) -> None:
    """Put a fabricated value on the scratch KeyRing through the real intake path."""
    intake = load_intake()
    if name == "cf-gads-refresh-token":
        _seed_refresh_token(intake, grant, value if value is not None else MARKERS[name], description)
        return
    src = tmp_path / f"intake-{name}.txt"
    src.write_text(value if value is not None else MARKERS[name], encoding="utf-8")
    argv = ["add", name, "--from-file", str(src), "--grant", grant, "--service", SERVICES[name]]
    if description:
        argv += ["--description", description]
    if replace:
        argv.append("--replace")
    assert intake.main(argv) == 0
    src.unlink()


def copy_plugin(tmp_path: Path) -> Path:
    """A scratch copy of the PMM plugin directory, for tests that add files."""
    dest = tmp_path / "paid-media"
    shutil.copytree(PMM_DIR, dest, ignore=shutil.ignore_patterns("__pycache__"))
    return dest


class ImportSnapshot:
    """Restore sys.modules and sys.path after code that docks plugins.

    The gateway puts the KeyRing's directory on sys.path, the KeyRing registers bare
    module names (cfkr_crypto, ...), and each product docks as a package of its own
    (_coreforged_product_<name>). Without this, one test's dock would leak into every
    later test's imports.
    """

    def __enter__(self):
        self.modules = dict(sys.modules)
        self.path = list(sys.path)
        return self

    def evict_plugin_modules(self):
        """Drop every module loaded from a plugin directory, so the next dock
        imports fresh (in its own sys.path order) instead of hitting the cache."""
        plugins = os.path.normcase(str(PLUGINS))
        for name, mod in list(sys.modules.items()):
            file = getattr(mod, "__file__", None)
            if file and os.path.normcase(os.path.abspath(file)).startswith(plugins):
                sys.modules.pop(name, None)

    def __exit__(self, *exc):
        for name in list(sys.modules):
            if name not in self.modules:
                gone = sys.modules.pop(name, None)
                parent, _, child = name.rpartition(".")
                owner = sys.modules.get(parent) if name.startswith("coreforged_mcp.") else None
                if owner is not None and gone is not None and getattr(owner, child, None) is gone:
                    delattr(owner, child)  # else `from coreforged_mcp import x` keeps the copy just dropped
        for name, mod in self.modules.items():
            if sys.modules.get(name) is not mod:
                sys.modules[name] = mod
            parent, _, child = name.rpartition(".")
            owner = sys.modules.get(parent) if name.startswith("coreforged_mcp.") else None
            if owner is not None and mod is not None and getattr(owner, child, None) is not mod:
                setattr(owner, child, mod)  # the package's attribute follows sys.modules back, too
        sys.path[:] = self.path
        return False


def set_home(monkeypatch, home: Path) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE",
                "COREFORGED_PLUGINS", "COREFORGED_LOADOUT"):
        monkeypatch.delenv(var, raising=False)
    return home
