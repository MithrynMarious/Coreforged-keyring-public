"""Every site of the name rule is pinned, and a name that fails it reads as a sentence, with no quotes round the fixed
word: "This product requires a license key." (UPGRADEPATH-265 S-28f)
"""
from __future__ import annotations

import getpass
import importlib
import importlib.util
import io
import json
import os
import sys
import types
import urllib.error
import zipfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
FAKE_KEY = "FAKE-LICENSE-KEY-S28F-0000"  # pragma: allowlist secret
ORG = "s28f-org"
LONG = "s28f-" + "x" * 60  # 65 characters: plain, but over the cap
DOTS = "s28f..plugin"  # plain characters, but two dots
SPACED = "s28f spaced"  # plain characters but one space: the name check lets it through, the line rule doesn't


class _Server:
    """A license server that finds every key valid, or answers every call with ``failure``."""

    def __init__(self):
        self.activations = 0
        self.failure = None

    def post(self, url, body):
        if self.failure is not None:
            raise self.failure
        if url.endswith("/activate"):
            self.activations += 1
            return {"id": f"s28f-activation-{self.activations}"}
        return {"status": "granted", "customer_id": "s28f-customer", "benefit": {"product_id": "s28f-product"}}


@pytest.fixture
def lic(monkeypatch, tmp_path):
    module = importlib.import_module("coreforged_mcp.cfmcp_licensing")
    server = _Server()
    monkeypatch.setattr(module, "_polar_post", server.post)
    monkeypatch.setattr(module, "_CACHE_DIR", str(tmp_path / "licenses"))
    return types.SimpleNamespace(module=module, server=server)


@pytest.fixture
def install(lic, monkeypatch, tmp_path):
    monkeypatch.delenv("COREFORGED_SHOW_TYPING", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    real = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) if p == "~" else real(p))
    spec = importlib.util.spec_from_file_location("_s28f_sites_cli", SRC / "cfmcp_cli.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    asked = []

    def run(name, key=None, terminal=False):
        monkeypatch.setattr(importlib.import_module("coreforged_mcp.cfmcp_terminal"), "_at_a_terminal", lambda: terminal)
        monkeypatch.setattr(importlib.import_module("coreforged_mcp.cfmcp_docked"), "_a_products_own_call", lambda: False)
        monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True))
        monkeypatch.setattr(getpass, "getpass", lambda prompt="": "")
        monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "no")
        zip_path = tmp_path / "s28f-sites.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("plugin/plugin.json", json.dumps({
                "name": name, "version": "0.1.0", "type": "native", "module": "server", "mcp_attr": "mcp",
                "default": False, "license_required": True, "organization_id": ORG}))
            zf.writestr("plugin/server.py", "# s28f\n")
        argv = ["coreforged-mcp", "--quiet", "install-plugin", str(zip_path)] + (["--key", key] if key else [])
        monkeypatch.setattr(sys, "argv", argv)
        try:
            module.main()
        except SystemExit:
            pass
    return types.SimpleNamespace(run=run, asked=asked)


def test_the_cap_is_64_characters(lic):
    assert lic.module._shown_name(LONG[:64]) == LONG[:64]
    assert lic.module._shown_name(LONG) == lic.module._UNNAMED_PRODUCT


def test_two_dots_fail_the_rule(lic):
    assert lic.module._shown_name(DOTS) == lic.module._UNNAMED_PRODUCT


def test_the_yes_question_holds_the_rule(install, lic):
    install.run(SPACED, key=FAKE_KEY, terminal=True)
    assert install.asked == [lic.module._ACTIVATION_PROMPT.format(name="this product")]
    assert lic.server.activations == 0


def test_status_says_a_failing_names_key_is_missing_as_a_sentence(lic):
    message = lic.module.check_plugin_license(LONG, {"license_required": True})["message"]
    assert message.startswith("This product requires a license key. ") and LONG not in message


def test_a_plain_name_keeps_its_quotes(lic):
    message = lic.module.check_plugin_license("s28f-plugin", {"license_required": True})["message"]
    assert message.startswith("Plugin 's28f-plugin' requires a license key. ")


def test_status_says_the_server_cant_be_reached_as_a_sentence(lic):
    lic.server.failure = urllib.error.URLError("s28f: down")
    message = lic.module.check_plugin_license(LONG, {"license_required": True, "license_key": FAKE_KEY})["message"]
    assert message == ("Cannot validate license for this product — Polar API unreachable and no cached validation "
                       "available.")


def test_status_says_a_key_isnt_valid_as_a_sentence(lic):
    lic.server.failure = urllib.error.HTTPError("https://api.polar.sh", 404, "not found", {}, io.BytesIO(b"{}"))
    message = lic.module.check_plugin_license(LONG, {"license_required": True, "license_key": FAKE_KEY})["message"]
    assert message == "License key for this product is not valid: invalid"


def test_install_plugin_says_a_failing_names_key_is_missing_as_a_sentence(install, capsys):
    install.run(SPACED)
    err = capsys.readouterr().err
    assert "Error: this product requires a license key." in err.splitlines() and SPACED not in err


def test_install_plugin_says_its_validating_as_a_sentence(install, capsys):
    install.run(SPACED, key=FAKE_KEY)
    out = capsys.readouterr().out
    assert "Validating license key for this product..." in out.splitlines() and SPACED not in out
    assert "DRAFT: Installed this product to the plugins folder." in out.splitlines()
