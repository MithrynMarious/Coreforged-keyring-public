"""The KeyRing's own plugin.json states the version of the gateway that carries it (LAUNCHTRAIN-266 S-08, the 1.4.0 prep).

The KeyRing only ever runs bundled. Whatever a buyer keeps in ~/.coreforged/plugins/ under its name is never used
(cfmcp_plugin_copy.dock_copy and choose_copy), and no KeyRing is installed or sold apart from the gateway that ships it. So
its version is the version of that gateway, and the KeyRing zip's own version (the kit's VERSION in
assemble_agent_keyring.py) is the same number. The manifest said 0.2.0 through every gateway release while S-14 changed it
("module" became cfkr_server): one version number names one artifact, and a change to a shipped manifest raises it.

No gateway code reads this field for the KeyRing. The readers of a plugin.json "version" are cfmcp_plugin_copy.version_key
(which choose_copy asks for any plugin but the KeyRing, before it reads a version), cfmcp_gateway._copy_of and cfkr_intake_gate
(which name an out-of-date Digital Analytics Manager or Paid Media copy to its owner). And no other test reads it either: with the
field set to 9.9.9, and with it left out, in scratch exports of the commit before this one, the whole suite gave the result the
unchanged export gave. So only this test keeps the field true, which is why it exists: the next release raises the gateway's
version, and this test fails until the KeyRing's follows.
"""
import json
import re
from pathlib import Path

from coreforged_mcp import cfmcp_plugin_copy

REPO = Path(__file__).resolve().parents[1]
KEYRING_MANIFEST = REPO / "src" / "coreforged_mcp" / "plugins" / "keyring" / "plugin.json"
PLAIN_VERSION = re.compile(r"\d+\.\d+\.\d+")


def _pyproject_version() -> str:
    return re.search(r'^version\s*=\s*"([^"]+)"', (REPO / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)


def _package_version() -> str:
    text = (REPO / "src" / "coreforged_mcp" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M).group(1)


def _keyring_manifest() -> dict:
    return json.loads(KEYRING_MANIFEST.read_text(encoding="utf-8"))


def test_the_keyring_manifest_states_the_version_of_the_gateway_that_carries_it():
    ring, package, wheel = _keyring_manifest().get("version"), _package_version(), _pyproject_version()
    assert ring == package == wheel, (
        f"the KeyRing's plugin.json says {ring!r}, coreforged_mcp/__init__.py says {package!r} and pyproject.toml says "
        f"{wheel!r}: the KeyRing ships inside the gateway, so its version is the gateway's")


def test_each_of_the_three_states_a_real_version():
    """Positive control: three equal absences, or three equal empty strings, would pass the test above."""
    for where, version in (("plugin.json", _keyring_manifest().get("version")), ("__init__.py", _package_version()),
                           ("pyproject.toml", _pyproject_version())):
        assert isinstance(version, str) and PLAIN_VERSION.fullmatch(version), f"{where} has {version!r}, not x.y.z"


def test_the_gateway_reads_the_keyring_manifest_as_the_gateways_own_version():
    """cfmcp_plugin_copy.version_key is the gateway's one reader of a manifest's version. A KeyRing version it could not read
    would count as older than every readable one, the moment anything compared the two."""
    ring = cfmcp_plugin_copy.version_key(_keyring_manifest())
    assert ring is not None
    assert ring == cfmcp_plugin_copy.version_key({"version": _package_version()})
