"""Two cli.py changes for Paid Media's install (KEYRING-220 lane B1).

1. `coreforged-mcp init --loadout NAME` also writes COREFORGED_CALLER when that loadout
   declares a `caller`. loadouts.json is read directly, the way the gateway merges it
   (bundled, then ~/.coreforged/loadouts.json), never by importing gateway.py, which docks
   every plugin on import. The paid-media loadout gains "caller": "pmm" on another branch,
   so these tests use fixture loadouts and pass whether or not the shipped file has it. The
   analytics entry init writes stays byte-identical (test_s35_install_fixes.py pins its env).
2. `coreforged-mcp setup --plugin NAME` finds a plugin installed with install-plugin in
   ~/.coreforged/plugins/<dir>/ by its manifest name and runs its setup.py by path. A
   bundled plugin's setup still wins.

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
    """cfmcp_gateway.py docks every plugin when imported; init must read loadouts.json itself."""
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
    """The shipped loadouts.json, unpatched: analytics declares caller dam. init writes in
    text mode, so the platform's line ending is part of the bytes, as it always was."""
    cli, _home = scratch
    _run(monkeypatch, cli, "init", "--loadout", "analytics")
    expected = ANALYTICS_MCP_JSON.replace("\n", os.linesep).encode("utf-8")
    assert (tmp_path / ".mcp.json").read_bytes() == expected


def test_the_shipped_paid_media_loadout_works_with_or_without_its_caller(scratch, monkeypatch, tmp_path):
    """Whatever the shipped loadouts.json says today, init writes exactly that."""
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


def _install(home, dirname, manifest_name=None, with_setup=True, manifest=None):
    plugin = home / ".coreforged" / "plugins" / dirname
    plugin.mkdir(parents=True)
    doc = manifest if manifest is not None else {"name": manifest_name or dirname, "type": "native"}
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


# OPEN QUESTION FOR THE MAGISTRATE (EPIC-UPGRADEPATH-265, bullet 3c, item 3). When `setup --plugin NAME` finds a bundled
# plugin and a user-installed one of that name, which runs? `setup` runs the bundled one (cli.py _run_plugin_setup: the
# user's copy only when the bundled import fails), and the gateway's dock keeps the user's (gateway.py _discover_plugins:
# a later directory replaces an earlier one). These two tests name their fake user plugin `paid-media`, written before
# d0f0d19 (2026-10-04) bundled one, so a checkout now meets the real one and they fail. No spec settles the question
# (PMMADVICE-263 says renaming the fixture needs the Magistrate's ruling; BIAB-261 lists the bundled-over-installed
# setup as a post-sale loose end). Neither the code nor an assertion is changed until it is answered. The marker is
# strict, so an answer that makes either test pass fails the run and says to remove it.
WHICH_COPY_SETUP_RUNS = ("open question for the Magistrate: when setup finds a bundled plugin and a user-installed one of "
                         "the same name, which runs? (EPIC-UPGRADEPATH-265 bullet 3c, item 3)")


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=WHICH_COPY_SETUP_RUNS)
def test_setup_matches_the_manifest_name_not_the_directory(scratch, monkeypatch, clean_imports):
    cli, home = scratch
    plugin = _install(home, "paid-media-0.3.0", manifest_name="paid-media")
    _run(monkeypatch, cli, "setup", "--plugin", "paid-media")
    assert _ran(plugin) == {"plugin": "paid-media-0.3.0", "auto": False}


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=WHICH_COPY_SETUP_RUNS)
def test_setup_prefers_the_directory_spelled_like_the_name(scratch, monkeypatch, clean_imports):
    cli, home = scratch
    other = _install(home, "aaa-copy", manifest_name="paid-media")
    exact = _install(home, "paid-media")
    _run(monkeypatch, cli, "setup", "--plugin", "paid-media")
    assert _ran(exact) is not None and _ran(other) is None


def test_a_bundled_plugin_setup_still_wins(scratch, monkeypatch, clean_imports):
    cli, home = scratch
    calls = []
    bundled = types.ModuleType("coreforged_mcp.plugins.dual.setup")
    bundled.run_setup = lambda auto=False: calls.append(auto)
    monkeypatch.setitem(sys.modules, "coreforged_mcp.plugins.dual.setup", bundled)
    user_copy = _install(home, "dual")
    _run(monkeypatch, cli, "setup", "--plugin", "dual", "--auto")
    assert calls == [True] and _ran(user_copy) is None


def test_setup_reports_a_plugin_it_cannot_find(scratch, monkeypatch, clean_imports, capsys):
    cli, home = scratch
    _install(home, "_hidden", manifest_name="ghost")  # '_' directories are skipped, as the gateway does
    _install(home, "broken", manifest='{"name": "ghost"')  # unreadable manifest
    _install(home, "no-setup", with_setup=False)
    for name in ("ghost", "no-setup", "nope", "../demo"):
        _run(monkeypatch, cli, "setup", "--plugin", name)
        assert f"Plugin '{name}' does not have a setup module." in capsys.readouterr().out
