"""GW-08 (2026-11 product review): an installed plugin's plugin.json is the zip's, byte for byte.

The walk found every product installed from a 1.5.4 zip running as 1.5.3, with only plugin.json's `version` and
`min_gateway` different. Neither install door rewrites a manifest: install-plugin copies it as it is (and rewrites it
only to add a licence key), and the claim flow's installer (cfmcp_product_install.install_package) unpacks the zip's
own. These tests pin both doors, so a change that stamped a different version would show here. Nothing here touches
the network or the real home folder.
"""
import argparse
import json
import zipfile
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_cli
from coreforged_mcp import cfmcp_product_install as products

MANIFEST = {"name": "eom", "version": "1.5.4", "min_gateway": "1.5.4", "description": "A product."}


def _zip(path: Path, manifest: dict, name_in_zip="plugin/plugin.json") -> bytes:
    """A package whose manifest is written the way a kit's is (indented, with a final newline); returns its bytes."""
    data = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
    folder = name_in_zip.rpartition("/")[0]  # "" for a manifest at the zip's top
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr(name_in_zip, data)
        package.writestr((folder + "/" if folder else "") + "server.py", "# the plugin\n")
        package.writestr("INSTALL.md", "Install notes.\n")
    return data


@pytest.fixture()
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(folder))
    return folder


def test_install_plugin_leaves_the_manifest_as_the_zip_has_it(home, tmp_path):
    manifest = {**MANIFEST, "name": "demo-plugin"}
    data = _zip(tmp_path / "demo-v1.5.4.zip", manifest, name_in_zip="plugin.json")
    args = argparse.Namespace(path=str(tmp_path / "demo-v1.5.4.zip"), key=None, show=None, no_skills=True,
                              replace_skills=False)
    cfmcp_cli.cmd_install_plugin(args)
    installed = home / ".coreforged" / "plugins" / "demo-plugin" / "plugin.json"
    assert installed.read_bytes() == data
    assert json.loads(installed.read_text(encoding="utf-8"))["version"] == "1.5.4"
    assert json.loads(installed.read_text(encoding="utf-8"))["min_gateway"] == "1.5.4"


def test_the_claim_flows_installer_leaves_the_manifest_as_the_zip_has_it(home, tmp_path):
    data = _zip(tmp_path / "eom-v1.5.4.zip", MANIFEST)
    product = products.product_for("engine-optimization-manager")
    plugins = home / ".coreforged" / "plugins"
    installed = products.install_package(str(tmp_path / "eom-v1.5.4.zip"), product, str(plugins))
    assert (plugins / "eom" / "plugin.json").read_bytes() == data
    assert installed.version == "1.5.4"
    assert json.loads((plugins / "eom" / "plugin.json").read_text(encoding="utf-8"))["min_gateway"] == "1.5.4"
