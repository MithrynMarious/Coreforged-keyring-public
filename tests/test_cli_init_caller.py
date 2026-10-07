"""Two cli.py changes for Paid Media's install (KEYRING-220 lane B1).

1. `coreforged-mcp init --loadout NAME` also writes COREFORGED_CALLER when that loadout
   declares a `caller`. The loadouts are read directly, the way the gateway merges them
   (the bundled cfmcp_loadouts.json, then the buyer's ~/.coreforged/loadouts.json), never by importing gateway.py, which docks
   every plugin on import. The paid-media loadout gains "caller": "pmm" on another branch,
   so these tests use fixture loadouts and pass whether or not the shipped file has it. The
   analytics entry init writes stays byte-identical (test_s35_install_fixes.py pins its env).
2. `coreforged-mcp setup --plugin NAME` finds a plugin installed with install-plugin in
   ~/.coreforged/plugins/<dir>/ by its manifest name and runs its setup.py by path. When the
   gateway ships a plugin of that name too, the copy with the higher plugin.json version runs,
   the installed copy when the versions are equal, and only the bundled copy for the KeyRing
   (EPIC-UPGRADEPATH-265 DEC-010, which the Magistrate ruled for setup only: docking still docks the installed copy).

Every test runs against a scratch home (cli.py and welcome.py are loaded fresh after
os.path.expanduser is patched), so no real ~/.coreforged or ~/.claude is touched.
"""
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"


def _load_as(monkeypatch, dotted_name, path):
    spec = importlib.util.spec_from_file_location(dotted_name, path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, dotted_name, mod)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def scratch(monkeypatch, tmp_path):
    """(cli module, scratch home), with the current directory at tmp_path."""
    home = tmp_path / "home"
    home.mkdir()
    real_expanduser = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) if p == "~" else real_expanduser(p))
    _load_as(monkeypatch, "coreforged_mcp.cfmcp_welcome", SRC / "cfmcp_welcome.py")
    cli = _load_as(monkeypatch, "_b1_cli", SRC / "cfmcp_cli.py")
    monkeypatch.chdir(tmp_path)
    return cli, home


def _run(monkeypatch, cli, *argv):
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", *argv])
    cli.main()


def _bundled(monkeypatch, cli, tmp_path, loadouts: dict) -> Path:
    path = tmp_path / "bundled_loadouts.json"
    path.write_text(json.dumps({"loadouts": loadouts}), encoding="utf-8")
    monkeypatch.setattr(cli, "_BUNDLED_LOADOUTS", str(path))
    return path


def _entry(tmp_path) -> dict:
    return json.loads((tmp_path / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["coreforged"]


PAID_MEDIA = {"description": "KeyRing + Paid Media", "plugins": ["keyring", "paid-media"]}


# --- init: COREFORGED_CALLER from the loadout ------------------------------------------------

def test_a_loadout_that_declares_a_caller_sets_coreforged_caller(scratch, monkeypatch, tmp_path, capsys):
    cli, _home = scratch
    _bundled(monkeypatch, cli, tmp_path, {"paid-media": {**PAID_MEDIA, "caller": "pmm"}})
    _run(monkeypatch, cli, "init", "--loadout", "paid-media")
    assert _entry(tmp_path)["env"] == {"COREFORGED_LOADOUT": "paid-media", "COREFORGED_CALLER": "pmm"}
    assert "Caller set to 'pmm' (COREFORGED_CALLER)" in capsys.readouterr().out


def test_a_loadout_without_a_caller_sets_the_loadout_only(scratch, monkeypatch, tmp_path, capsys):
    cli, _home = scratch
    _bundled(monkeypatch, cli, tmp_path, {"paid-media": PAID_MEDIA})
    _run(monkeypatch, cli, "init", "--loadout", "paid-media")
    assert _entry(tmp_path)["env"] == {"COREFORGED_LOADOUT": "paid-media"}
    assert "Caller set" not in capsys.readouterr().out


def test_an_unknown_loadout_still_writes_the_loadout_only(scratch, monkeypatch, tmp_path):
    cli, _home = scratch
    _bundled(monkeypatch, cli, tmp_path, {"paid-media": {**PAID_MEDIA, "caller": "pmm"}})
    _run(monkeypatch, cli, "init", "--loadout", "no-such-loadout")
    assert _entry(tmp_path)["env"] == {"COREFORGED_LOADOUT": "no-such-loadout"}


def test_the_users_loadouts_count_and_replace_a_bundled_profile_of_the_same_name(scratch, monkeypatch, tmp_path):
    cli, home = scratch
    _bundled(monkeypatch, cli, tmp_path, {"paid-media": {**PAID_MEDIA, "caller": "pmm"}})
    user = home / ".coreforged" / "loadouts.json"
    user.parent.mkdir(parents=True)
    user.write_text(json.dumps({"loadouts": {
        "paid-media": PAID_MEDIA,  # the user's own profile, with no caller, replaces the bundled one
        "mine": {"plugins": ["keyring"], "caller": "ops@example.test"},
    }}), encoding="utf-8")
    _run(monkeypatch, cli, "init", "--loadout", "paid-media")
    assert _entry(tmp_path)["env"] == {"COREFORGED_LOADOUT": "paid-media"}
    (tmp_path / ".mcp.json").unlink()
    _run(monkeypatch, cli, "init", "--loadout", "mine")
    assert _entry(tmp_path)["env"] == {"COREFORGED_LOADOUT": "mine", "COREFORGED_CALLER": "ops@example.test"}


@pytest.mark.parametrize("caller", ["default", "_admin", "*", "a b", "", 42, ["pmm"], "../pmm"])
def test_a_caller_that_is_not_a_grantable_name_is_not_written(scratch, monkeypatch, tmp_path, caller, capsys):
    cli, _home = scratch
    _bundled(monkeypatch, cli, tmp_path, {"paid-media": {**PAID_MEDIA, "caller": caller}})
    _run(monkeypatch, cli, "init", "--loadout", "paid-media")
    assert _entry(tmp_path)["env"] == {"COREFORGED_LOADOUT": "paid-media"}
    assert "is not a caller name" in capsys.readouterr().err


def test_unreadable_loadouts_are_skipped(scratch, monkeypatch, tmp_path):
    cli, home = scratch
    bad = tmp_path / "broken.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(cli, "_BUNDLED_LOADOUTS", str(bad))
    _run(monkeypatch, cli, "init", "--loadout", "paid-media")
    assert _entry(tmp_path)["env"] == {"COREFORGED_LOADOUT": "paid-media"}


def test_init_never_imports_the_gateway(scratch, monkeypatch, tmp_path):
    """cfmcp_gateway.py docks every plugin when imported; init must read the loadouts itself."""
    cli, _home = scratch
    # Any import of it raises, by the name it has and by the one it had: the old name answers for the same module.
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_gateway", None)
    monkeypatch.setitem(sys.modules, "coreforged_mcp.gateway", None)
    _bundled(monkeypatch, cli, tmp_path, {"paid-media": {**PAID_MEDIA, "caller": "pmm"}})
    _run(monkeypatch, cli, "init", "--loadout", "paid-media")
    assert _entry(tmp_path)["env"]["COREFORGED_CALLER"] == "pmm"


ANALYTICS_MCP_JSON = (
    '{\n'
    '  "mcpServers": {\n'
    '    "coreforged": {\n'
    '      "command": "coreforged-mcp",\n'
    '      "args": [\n'
    '        "run"\n'
    '      ],\n'
    '      "env": {\n'
    '        "COREFORGED_LOADOUT": "analytics",\n'
    '        "COREFORGED_CALLER": "dam"\n'
    '      }\n'
    '    }\n'
    '  }\n'
    '}'
)


def test_the_analytics_entry_is_byte_identical(scratch, monkeypatch, tmp_path):
    """The shipped cfmcp_loadouts.json, unpatched: analytics declares caller dam. init writes in
    text mode, so the platform's line ending is part of the bytes, as it always was."""
    cli, _home = scratch
    _run(monkeypatch, cli, "init", "--loadout", "analytics")
    expected = ANALYTICS_MCP_JSON.replace("\n", os.linesep).encode("utf-8")
    assert (tmp_path / ".mcp.json").read_bytes() == expected


def test_the_shipped_paid_media_loadout_works_with_or_without_its_caller(scratch, monkeypatch, tmp_path):
    """Whatever the shipped cfmcp_loadouts.json says today, init writes exactly that."""
    cli, _home = scratch
    shipped = json.loads(Path(cli._BUNDLED_LOADOUTS).read_text(encoding="utf-8"))["loadouts"]
    _run(monkeypatch, cli, "init", "--loadout", "paid-media")
    expected = {"COREFORGED_LOADOUT": "paid-media"}
    if isinstance(shipped.get("paid-media"), dict) and shipped["paid-media"].get("caller"):
        expected["COREFORGED_CALLER"] = shipped["paid-media"]["caller"]
    assert _entry(tmp_path)["env"] == expected


# --- setup --plugin: user-installed plugins by path ------------------------------------------

SETUP_PY = '''
import json, os
import helper  # a sibling module: the plugin dir is importable, as when the gateway docks it

def run_setup(auto=False):
    helper.record({"plugin": PLUGIN, "auto": auto})
'''
HELPER_PY = '''
import json, os

def record(data):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ran.json"), "w") as f:
        json.dump(data, f)
'''


def _install(home, dirname, manifest_name=None, with_setup=True, manifest=None, version=None):
    """A plugin installed under the scratch home; ``version`` goes in its plugin.json when given."""
    plugin = home / ".coreforged" / "plugins" / dirname
    plugin.mkdir(parents=True)
    doc = manifest if manifest is not None else {"name": manifest_name or dirname, "type": "native",
                                                 **({"version": version} if version is not None else {})}
    (plugin / "plugin.json").write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
    if with_setup:
        (plugin / "setup.py").write_text(f"PLUGIN = {dirname!r}\n" + SETUP_PY, encoding="utf-8")
        (plugin / "helper.py").write_text(HELPER_PY, encoding="utf-8")
    return plugin


def _ran(plugin):
    path = plugin / "ran.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


@pytest.fixture
def clean_imports(monkeypatch):
    """Each user plugin's sibling 'helper' must load from its own directory."""
    monkeypatch.delitem(sys.modules, "helper", raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    yield
    sys.modules.pop("helper", None)


def test_setup_runs_a_user_installed_plugin_found_by_path(scratch, monkeypatch, clean_imports):
    cli, home = scratch
    plugin = _install(home, "demo-pm")
    _run(monkeypatch, cli, "setup", "--plugin", "demo-pm", "--auto")
    assert _ran(plugin) == {"plugin": "demo-pm", "auto": True}


# --- which copy's setup runs when the gateway ships a plugin and the buyer installed one (DEC-010) -----------------------
# The choice is cfmcp_plugin_copy.choose_copy's (docking asks dock_copy instead: the installed copy, by the ruling that made
# DEC-010 setup's alone): the higher plugin.json version, the installed copy when the versions are equal, a version that
# can't be read counting as older, and only the bundled copy for the KeyRing. _bundle is the copy the gateway ships: a
# plugin folder in a scratch plugins folder that the cli reads in place
# of its own, and a setup module standing in for the package's, which records that it ran. _install is the buyer's.

def _bundle(monkeypatch, cli, tmp_path, name, calls, with_setup=True, **fields):
    root = tmp_path / "gateway-plugins"
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plugin.json").write_text(json.dumps({"name": name, "type": "native", **fields}), encoding="utf-8")
    module_name = f"coreforged_mcp.plugins.{name}.setup"
    if with_setup:
        module = types.ModuleType(module_name)
        module.run_setup = lambda auto=False: calls.append(auto)
        monkeypatch.setitem(sys.modules, module_name, module)
    else:
        monkeypatch.delitem(sys.modules, module_name, raising=False)
    monkeypatch.setattr(cli, "_BUNDLED_PLUGINS", str(root))
    return folder


def test_setup_matches_the_manifest_name_not_the_directory(scratch, monkeypatch, tmp_path, clean_imports):
    """The buyer installed paid-media 0.3.0 (the folder says so) and the gateway ships 0.1.0: the installed copy's setup
    runs, found by the manifest's name and not the folder's."""
    cli, home = scratch
    calls = []
    _bundle(monkeypatch, cli, tmp_path, "paid-media", calls, version="0.1.0")
    plugin = _install(home, "paid-media-0.3.0", manifest_name="paid-media", version="0.3.0")
    _run(monkeypatch, cli, "setup", "--plugin", "paid-media")
    assert _ran(plugin) == {"plugin": "paid-media-0.3.0", "auto": False}
    assert calls == [], "the gateway's older copy's setup did not run"


def test_setup_prefers_the_directory_spelled_like_the_name(scratch, monkeypatch, tmp_path, clean_imports):
    """Two installed folders claim paid-media, both newer than the gateway's own: the one spelled like the name runs."""
    cli, home = scratch
    calls = []
    _bundle(monkeypatch, cli, tmp_path, "paid-media", calls, version="0.1.0")
    other = _install(home, "aaa-copy", manifest_name="paid-media", version="0.3.0")
    exact = _install(home, "paid-media", version="0.3.0")
    _run(monkeypatch, cli, "setup", "--plugin", "paid-media")
    assert _ran(exact) is not None and _ran(other) is None
    assert calls == []


def test_a_bundled_plugin_setup_runs_when_its_copy_is_the_newer_one(scratch, monkeypatch, tmp_path, clean_imports):
    cli, home = scratch
    calls = []
    _bundle(monkeypatch, cli, tmp_path, "dual", calls, version="0.2.0")
    user_copy = _install(home, "dual", version="0.1.0")
    _run(monkeypatch, cli, "setup", "--plugin", "dual", "--auto")
    assert calls == [True] and _ran(user_copy) is None


def test_an_installed_plugin_setup_runs_when_its_copy_is_the_newer_one(scratch, monkeypatch, tmp_path, clean_imports):
    cli, home = scratch
    calls = []
    _bundle(monkeypatch, cli, tmp_path, "dual", calls, version="0.1.0")
    user_copy = _install(home, "dual", version="0.2.0")
    _run(monkeypatch, cli, "setup", "--plugin", "dual", "--auto")
    assert _ran(user_copy) == {"plugin": "dual", "auto": True} and calls == []


@pytest.mark.parametrize("bundled,installed", [("0.1.4", "0.1.4"), ("1.0", "1.0.0"), ("1.0.0", "1.0")])
def test_equal_versions_run_the_installed_copys_setup(scratch, monkeypatch, tmp_path, clean_imports, bundled, installed):
    cli, home = scratch
    calls = []
    _bundle(monkeypatch, cli, tmp_path, "dual", calls, version=bundled)
    user_copy = _install(home, "dual", version=installed)
    _run(monkeypatch, cli, "setup", "--plugin", "dual")
    assert _ran(user_copy) == {"plugin": "dual", "auto": False} and calls == []


UNREADABLE_VERSIONS = [{}, {"version": None}, {"version": 7}, {"version": "latest"}, {"version": "0.2.0-beta"},
                       {"version": "9" * 5000}]


@pytest.mark.parametrize("bad", UNREADABLE_VERSIONS, ids=["none", "null", "a number", "a word", "a tag", "5000 digits"])
def test_a_version_that_cannot_be_read_loses_to_one_that_can(scratch, monkeypatch, tmp_path, clean_imports, bad):
    cli, home = scratch
    calls = []
    _bundle(monkeypatch, cli, tmp_path, "dual", calls, **bad)
    readable = _install(home, "dual", version="0.0.1")
    _run(monkeypatch, cli, "setup", "--plugin", "dual")
    assert _ran(readable) is not None and calls == [], "an unreadable bundled version loses"

    calls.clear()
    (readable / "plugin.json").write_text(json.dumps({"name": "dual", **bad}), encoding="utf-8")
    (readable / "ran.json").unlink()
    _bundle(monkeypatch, cli, tmp_path, "dual", calls, version="0.0.1")
    _run(monkeypatch, cli, "setup", "--plugin", "dual")
    assert _ran(readable) is None and calls == [False], "an unreadable installed version loses"


def test_the_keyrings_setup_is_always_the_bundled_one(scratch, monkeypatch, tmp_path, clean_imports, capsys):
    cli, home = scratch
    calls = []
    _bundle(monkeypatch, cli, tmp_path, "keyring", calls, version="0.2.0")
    folder = _install(home, "keyring", version="99.0.0")
    _run(monkeypatch, cli, "setup", "--plugin", "keyring")
    assert calls == [False] and _ran(folder) is None
    assert (f"Setup runs the KeyRing that ships with the gateway, not the copy installed at {folder}. Only the KeyRing "
            "that ships with the gateway ever runs." in capsys.readouterr().out)


def test_the_keyring_has_no_setup_of_its_own_and_no_installed_folder_stands_in_for_it(
        scratch, monkeypatch, tmp_path, clean_imports, capsys):
    """The real KeyRing ships no setup module, so `setup --plugin keyring` used to fall through to whatever folder a
    buyer had named keyring under ~/.coreforged/plugins. It says what it said for a plugin with no setup."""
    cli, home = scratch
    _bundle(monkeypatch, cli, tmp_path, "keyring", [], with_setup=False, version="0.2.0")
    folder = _install(home, "keyring", version="99.0.0")
    _run(monkeypatch, cli, "setup", "--plugin", "keyring")
    out = capsys.readouterr().out
    assert _ran(folder) is None
    assert "Plugin 'keyring' does not have a setup module." in out
    assert "Setup runs the KeyRing that ships with the gateway" in out


def test_the_copy_that_is_used_is_the_one_whose_setup_runs_even_when_it_has_none(
        scratch, monkeypatch, tmp_path, clean_imports, capsys):
    """The newer copy has no setup module, so there is none to run: the older copy's wizard is not run in front of
    the newer copy's code."""
    cli, home = scratch
    _bundle(monkeypatch, cli, tmp_path, "dual", [], with_setup=False, version="0.2.0")
    older = _install(home, "dual", version="0.1.0")
    _run(monkeypatch, cli, "setup", "--plugin", "dual")
    assert _ran(older) is None and "Plugin 'dual' does not have a setup module." in capsys.readouterr().out


def test_the_installed_copy_losing_is_said_before_the_setup_runs_and_not_when_it_is_the_one_used(
        scratch, monkeypatch, tmp_path, clean_imports, capsys):
    cli, home = scratch
    calls = []
    _bundle(monkeypatch, cli, tmp_path, "dual", calls, version="0.2.0")
    older = _install(home, "dual", version="0.1.0")
    _run(monkeypatch, cli, "setup", "--plugin", "dual")
    assert capsys.readouterr().out == (
        f"Setup runs the copy of dual that ships with the gateway (version 0.2.0), not the one installed at {older} "
        "(version 0.1.0), because the gateway's copy has the higher version. The gateway still docks the installed copy.\n")
    assert calls == [False]
    (older / "plugin.json").write_text(json.dumps({"name": "dual", "version": "0.2.0"}), encoding="utf-8")  # a tie
    _run(monkeypatch, cli, "setup", "--plugin", "dual")
    assert capsys.readouterr().out == "" and _ran(older) is not None


def test_a_plugin_installed_with_no_copy_in_the_gateway_runs_as_it_always_did(scratch, monkeypatch, tmp_path,
                                                                            clean_imports, capsys):
    cli, home = scratch
    monkeypatch.setattr(cli, "_BUNDLED_PLUGINS", str(tmp_path / "an-empty-gateway"))
    plugin = _install(home, "only-mine", version="0.0.1")
    _run(monkeypatch, cli, "setup", "--plugin", "only-mine")
    assert _ran(plugin) == {"plugin": "only-mine", "auto": False} and capsys.readouterr().out == ""


def test_setup_reports_a_plugin_it_cannot_find(scratch, monkeypatch, clean_imports, capsys):
    cli, home = scratch
    _install(home, "_hidden", manifest_name="ghost")  # '_' directories are skipped, as the gateway does
    _install(home, "broken", manifest='{"name": "ghost"')  # unreadable manifest
    _install(home, "no-setup", with_setup=False)
    for name in ("ghost", "no-setup", "nope", "../demo"):
        _run(monkeypatch, cli, "setup", "--plugin", name)
        assert f"Plugin '{name}' does not have a setup module." in capsys.readouterr().out
