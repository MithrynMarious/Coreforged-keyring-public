"""Paid Media Manager stays out of the MIT wheel, and the wheel names it honestly.

PMM ships only in its own product zip. pyproject.toml excludes its package
from discovery, and exclude-package-data drops the plugin.json that the
`plugins/*/plugin.json` package-data glob would otherwise carry in. The loadout
that docks it does ship (cfmcp_loadouts.json), the same way the analytics loadout does.

The build test makes a real wheel from a scratch copy of the project, because
reading pyproject.toml is not evidence of what ships.

Target: pyproject.toml, src/coreforged_mcp/cfmcp_loadouts.json, src/coreforged_mcp/cfmcp_menu.py
"""
import importlib.util
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PYPROJECT = REPO / "pyproject.toml"
LOADOUTS = REPO / "src" / "coreforged_mcp" / "cfmcp_loadouts.json"
MENU = REPO / "src" / "coreforged_mcp" / "cfmcp_menu.py"

DAM_WHEEL_FILES = {
    "coreforged_mcp/plugins/digital-analytics/__init__.py",
    "coreforged_mcp/plugins/digital-analytics/server.py",
    "coreforged_mcp/plugins/digital-analytics/credentials.py",
    "coreforged_mcp/plugins/digital-analytics/setup.py",
}


class TestPackagingConfig:
    def test_pyproject_excludes_paid_media_both_ways(self):
        text = PYPROJECT.read_text(encoding="utf-8")
        assert '"coreforged_mcp.plugins.paid-media*"' in text
        assert "[tool.setuptools.exclude-package-data]" in text
        assert '"plugins/paid-media/*"' in text
        # DAM's parity config is untouched.
        assert '"coreforged_mcp.plugins.digital-analytics*"' in text

    def test_paid_media_loadout(self):
        loadouts = json.loads(LOADOUTS.read_text(encoding="utf-8"))["loadouts"]
        assert loadouts["paid-media"]["plugins"] == ["keyring", "paid-media"]
        assert loadouts["paid-media"]["caller"] == "pmm"
        assert "full" not in loadouts  # retired: the docked list docks every owned product


class TestMenu:
    def _menu(self):
        spec = importlib.util.spec_from_file_location("_pmm_wheel_menu", MENU)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_upsell_names_paid_media_manager_as_a_product_that_has_shipped(self):
        products = {p["id"]: p for p in self._menu().COREFORGED_PRODUCTS}
        entry = products["paid-media"]
        assert entry["name"] == "Paid Media Manager"
        assert entry["description"] == "Google Ads search campaigns through your agent"
        assert "paid-keywords" not in products
        text = MENU.read_text(encoding="utf-8")
        assert "Bing" not in text and "Paid Keywords" not in text


def _build_wheel(tmp_path: Path, extra: dict[str, str] | None = None) -> tuple[list[str], dict]:
    """Build the wheel from a scratch copy, so no build/ or egg-info lands in the repo. ``extra`` maps a
    path under src/coreforged_mcp to the text of a file added to the copy before it is built.
    Returns the wheel's file list and its cfmcp_loadouts.json."""
    project = tmp_path / "project"
    project.mkdir()
    for name in ("pyproject.toml", "MANIFEST.in", "README.md", "LICENSE"):
        shutil.copy2(REPO / name, project / name)
    shutil.copytree(REPO / "src", project / "src",
                    ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    for relative, text in (extra or {}).items():
        added = project / "src" / "coreforged_mcp" / relative
        added.parent.mkdir(parents=True, exist_ok=True)
        added.write_text(text, encoding="utf-8")
    out = tmp_path / "dist"
    result = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", str(project), "--no-deps",
         "--no-build-isolation", "-w", str(out), "-q"],
        capture_output=True, text=True, timeout=600,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    wheels = list(out.glob("*.whl"))
    assert len(wheels) == 1, wheels
    with zipfile.ZipFile(wheels[0]) as zf:
        return zf.namelist(), json.loads(zf.read("coreforged_mcp/cfmcp_loadouts.json"))


@pytest.mark.skipif(importlib.util.find_spec("setuptools") is None,
                    reason="setuptools is needed to build the wheel offline (--no-build-isolation)")
def test_built_wheel_carries_no_paid_media_path(tmp_path):
    names, loadouts = _build_wheel(tmp_path)
    leaked = [n for n in names if "paid-media" in n or "paid_media" in n]
    assert leaked == []
    assert DAM_WHEEL_FILES.isdisjoint(names) and not [n for n in names if "digital-analytics" in n]  # no product
    assert "coreforged_mcp/plugins/keyring/cfkr_server.py" in names
    assert loadouts["loadouts"]["paid-media"]["plugins"] == ["keyring", "paid-media"]
