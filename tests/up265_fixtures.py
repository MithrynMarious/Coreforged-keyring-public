"""Shared pieces for the EPIC-UPGRADEPATH-265 S-01 tests: the plugin.json of every DAM and Paid
Media zip shipped before they required the KeyRing, and where a buyer's copy of one sits.

tests/fixtures/ holds only plugin.json from each shipped zip, never the zip itself, extracted from
claudecode/foundryline/output/<product>/dist/<product>-v<version>.zip. SHIPPED records each one's
SHA-256 over its canonical JSON (sorted keys, no whitespace), so an edited fixture fails a test
whatever line endings git gives the file.
"""
import hashlib
import importlib.util
import json
from pathlib import Path

# ImportSnapshot drops every module first loaded inside it, and a later dock that loads one again
# breaks (pydantic looks up the dropped module; cryptography's Rust bindings load once per
# process). So what the gateway, the KeyRing and a tool call need is loaded here, at collection.
import cryptography.fernet  # noqa: F401
import mcp.server.fastmcp  # noqa: F401

from pmm_fixtures import DAM_DIR, GATEWAY_PY, PMM_DIR

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# The gateway's top-level modules at ea37cc9, the layout S-15 renamed from, and the name each has now (DEC-004). A fixed
# record, kept apart from the alias table in coreforged_mcp/__init__.py so the tests that hold the table to it are
# checking evidence (tests/fixtures/wheel_files_ea37cc9.txt lists the same modules), not the table against itself.
GATEWAY_RENAMED = {
    "cli": "cfmcp_cli",
    "consolidate": "cfmcp_consolidate",
    "gateway": "cfmcp_gateway",
    "guidebook_decode": "cfmcp_guidebook_decode",
    "health": "cfmcp_health",
    "identity": "cfmcp_identity",
    "licensing": "cfmcp_licensing",
    "menu": "cfmcp_menu",
    "rotate": "cfmcp_rotate",
    "setup_wizard": "cfmcp_setup_wizard",
    "welcome": "cfmcp_welcome",
}

SHIPPED = {  # zip stem: SHA-256 of its plugin.json's canonical JSON
    "digital-analytics-v0.1.0": "f1a3631b09182b5b66c54f0af433a84d78dffe3423cd739eeb6f178a189f85d4",
    "digital-analytics-v0.1.1": "82aee0b6d2b968199b5c41437bc0a663f7d7e73c2fb9dc251a65e5198cff9f5a",
    "digital-analytics-v0.1.2": "987d2dbae4b08aa2a335eb1af23e8e4d2e104c41791fa056920da1d88f2cc642",
    "digital-analytics-v0.1.3": "6eadaa3e96833eaf7d9520024d54ebaae5a413343e4b2f7005dfd995e9f9f973",
    "digital-analytics-v0.1.4": "86714979c47c461dd9e70ad636144de78e6b887e4c2e180800a93ec1b3ce066a",
    "paid-media-v0.1.0": "e33b876d1f7031d3ed27d4473e836347648204aa375341468ba1511d48d82545",
}
DAM_SHIPPED = sorted(s for s in SHIPPED if s.startswith("digital-analytics-"))


def shipped(stem: str) -> dict:
    """The plugin.json the ``stem`` zip installed."""
    return json.loads((FIXTURES / f"{stem}.plugin.json").read_text(encoding="utf-8"))


def current(plugin: str) -> dict:
    """The repo's own plugin.json for DAM or Paid Media: the copy that requires the KeyRing."""
    plugin_dir = {"digital-analytics": DAM_DIR, "paid-media": PMM_DIR}[plugin]
    return json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))


def older_than_the_gateways_own(stem: str) -> bool:
    """Is the shipped copy ``stem`` older than the copy of that plugin the gateway ships? Under DEC-010 (bullet 4c) such
    a zip never beats the gateway's own copy: the DAM 0.1.0 to 0.1.3 zips lose to the bundled 0.1.4. A copy of the same
    version (DAM 0.1.4, Paid Media 0.1.0) is a tie, and the installed copy docks, as it always did."""
    from coreforged_mcp.cfmcp_plugin_copy import version_key
    manifest = shipped(stem)
    return version_key(manifest) < version_key(current(manifest["name"]))


# The shipped copies the gateway's own copy doesn't outrank (they dock, with the upgrade notice) and the ones it does.
DOCKED_COPIES = sorted(stem for stem in SHIPPED if not older_than_the_gateways_own(stem))
SUPERSEDED_COPIES = sorted(stem for stem in SHIPPED if older_than_the_gateways_own(stem))


def canonical_sha256(manifest: dict) -> str:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def install(home: Path, manifest: dict, folder: str | None = None, server: str | None = None) -> Path:
    """Put ``manifest`` where install-plugin puts a plugin, ~/.coreforged/plugins/<its name>, or in
    ``folder`` there, with ``server`` as its server.py."""
    dest = home / ".coreforged" / "plugins" / (folder or manifest["name"])
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    if server is not None:
        (dest / "server.py").write_text(server, encoding="utf-8")
    return dest


def quiet_gateway(monkeypatch, module_name: str):
    """gateway.py, loaded with nothing to dock (its load_gateway() runs at import), then set to
    record what a later load_gateway() docks instead of importing it. Load it after the HOME
    fixture."""
    monkeypatch.setenv("COREFORGED_PLUGINS", "up265-nothing-to-dock")
    spec = importlib.util.spec_from_file_location(module_name, GATEWAY_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delenv("COREFORGED_PLUGINS")
    assert module._plugin_status == {}
    module.docked = []

    def record(name, manifest):
        module.docked.append(name)
        return {"tools": 1}

    monkeypatch.setattr(module, "_dock_native_plugin", record)
    return module
