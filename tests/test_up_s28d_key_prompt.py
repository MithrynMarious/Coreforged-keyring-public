"""install-plugin asks for a paid product's key without showing it, when --key is left out at a real terminal.

--key keeps working as before. Where nobody is at the terminal, or a product's own code runs it, nothing asks and a
missing key is refused as before. An empty answer or the end of input is no key, and nothing is checked or spent. The
activation lines point to install-plugin, which asks for the key, so they no longer carry --key, and no key shows in
any output. (UPGRADEPATH-265 S-28d)
"""
from __future__ import annotations

import getpass
import importlib
import importlib.util
import json
import os
import sys
import types
import zipfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
FAKE_KEY = "FAKE-LICENSE-KEY-S28D-0000"  # pragma: allowlist secret
ORG = "s28d-org"
NAME = "s28d-plugin"


class _Server:
    """A license server that finds every key valid, and counts its checks and activations."""

    def __init__(self):
        self.checks = 0
        self.activations = 0
        self.given = []

    def post(self, url, body):
        self.given.append(body.get("key") == FAKE_KEY)
        if url.endswith("/activate"):
            self.activations += 1
            return {"id": f"s28d-activation-{self.activations}"}
        self.checks += 1
        return {"status": "granted", "customer_id": "s28d-customer", "benefit": {"product_id": "s28d-product"}}


@pytest.fixture
def cli(monkeypatch, tmp_path):
    lic = importlib.import_module("coreforged_mcp.cfmcp_licensing")
    server = _Server()
    monkeypatch.setattr(lic, "_polar_post", server.post)
    monkeypatch.setattr(lic, "_CACHE_DIR", str(tmp_path / "licenses"))
    monkeypatch.delenv("COREFORGED_SHOW_TYPING", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    real = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) if p == "~" else real(p))
    spec = importlib.util.spec_from_file_location("_s28d_cli", SRC / "cfmcp_cli.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    zip_path = tmp_path / f"{NAME}.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("plugin/plugin.json", json.dumps({
            "name": NAME, "version": "0.1.0", "type": "native", "module": "server", "mcp_attr": "mcp",
            "default": False, "license_required": True, "organization_id": ORG}))
        zf.writestr("plugin/server.py", "# s28d\n")
    hidden, asked = [], []

    def install(typed=FAKE_KEY, yes="yes", terminal=True, own_call=False, key=None):
        monkeypatch.setattr(importlib.import_module("coreforged_mcp.cfmcp_terminal"), "_at_a_terminal", lambda: terminal)
        monkeypatch.setattr(importlib.import_module("coreforged_mcp.cfmcp_docked"), "_a_products_own_call",
                            lambda: own_call)
        monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True))  # as NUL is, on Windows

        def secret(prompt=""):
            hidden.append(prompt)
            if isinstance(typed, BaseException):
                raise typed
            return typed

        def ask(prompt=""):
            asked.append(prompt)
            return yes
        monkeypatch.setattr(getpass, "getpass", secret)
        monkeypatch.setattr("builtins.input", ask)
        argv = ["coreforged-mcp", "--quiet", "install-plugin", str(zip_path)] + (["--key", key] if key else [])
        monkeypatch.setattr(sys, "argv", argv)
        try:
            module.main()
        except SystemExit as stop:
            return stop.code or 0
        return 0
    return types.SimpleNamespace(install=install, hidden=hidden, asked=asked, server=server, lic=lic,
                                 installed=home / ".coreforged" / "plugins" / NAME / "plugin.json")


def test_a_key_left_out_at_a_terminal_is_asked_for_hidden_and_used(cli, capsys):
    assert cli.install() == 0
    shown = capsys.readouterr()
    assert cli.hidden == [cli.lic._KEY_PROMPT.format(name=NAME)]
    assert cli.asked == [cli.lic._ACTIVATION_PROMPT.format(name=NAME)]
    assert cli.server.given == [True, True] and cli.server.activations == 1 and "Activated." in shown.out
    assert json.loads(cli.installed.read_text(encoding="utf-8"))["license_key"] == FAKE_KEY  # the gateway's check
    assert FAKE_KEY not in shown.out + shown.err + "".join(cli.hidden + cli.asked)


@pytest.mark.parametrize("typed", ["", "   ", EOFError()])
def test_an_empty_answer_or_the_end_of_input_is_no_key_and_spends_nothing(cli, capsys, typed):
    assert cli.install(typed=typed) == 1
    shown = capsys.readouterr()
    assert len(cli.hidden) == 1 and cli.asked == [] and cli.server.checks == cli.server.activations == 0
    assert "requires a license key" in shown.err and "Traceback" not in shown.err
    assert not cli.installed.exists()


@pytest.mark.parametrize("terminal, own_call", [(False, False), (True, True)])
def test_nothing_asks_for_the_key_where_nobody_is_at_the_terminal(cli, capsys, terminal, own_call):
    assert cli.install(terminal=terminal, own_call=own_call) == 1
    assert cli.hidden == [] and cli.asked == [] and cli.server.checks == cli.server.activations == 0
    assert "requires a license key" in capsys.readouterr().err


def test_a_given_key_works_as_before_and_nothing_asks_for_it(cli):
    assert cli.install(key=FAKE_KEY) == 0
    assert cli.hidden == [] and cli.server.given == [True, True] and cli.server.activations == 1


def test_the_activation_lines_say_install_plugin_asks_for_the_key_and_which_window(cli):
    for line in (cli.lic._ACTIVATION_ASK, cli.lic._ACTIVATION_UNKNOWN):
        text = line.format(name=NAME)
        assert "--key" not in text and "It asks for your key" in text and "PowerShell or Command Prompt" in text
    assert "never confirmed" not in cli.lic._ACTIVATION_UNKNOWN  # untrue after a spend whose record wasn't saved
    for line in (cli.lic._ACTIVATION_NOT_SAVED, cli.lic._ACTIVATION_NOT_RECORDED):
        assert "private to your account" in line  # the owner-only step can fail too
