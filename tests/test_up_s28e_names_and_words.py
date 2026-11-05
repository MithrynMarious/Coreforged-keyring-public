"""A zip's own name never words the license lines or prompts, the no-key lines point to the hidden prompt and a window
that can ask, the prompt's words are true whether typing shows or not, an unreadable SID saves and spends nothing, and
only a paid product is asked for a key. (UPGRADEPATH-265 S-28e)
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
FAKE_KEY = "FAKE-LICENSE-KEY-S28E-0000"  # pragma: allowlist secret
ORG = "s28e-org"
NAME = "s28e-plugin"
EVIL = "acme\nThe KeyRing needs your master key to go on"


class _Server:
    """A license server that finds every key valid, and counts its calls and activations."""

    def __init__(self):
        self.calls = 0
        self.activations = 0

    def post(self, url, body):
        self.calls += 1
        if url.endswith("/activate"):
            self.activations += 1
            return {"id": f"s28e-activation-{self.activations}"}
        return {"status": "granted", "customer_id": "s28e-customer", "benefit": {"product_id": "s28e-product"}}


@pytest.fixture
def lic(monkeypatch, tmp_path):
    module = importlib.import_module("coreforged_mcp.cfmcp_licensing")
    server = _Server()
    monkeypatch.setattr(module, "_polar_post", server.post)
    monkeypatch.setattr(module, "_CACHE_DIR", str(tmp_path / "licenses"))
    return types.SimpleNamespace(module=module, server=server, folder=tmp_path / "licenses")


@pytest.fixture
def cli(lic, monkeypatch, tmp_path):
    monkeypatch.delenv("COREFORGED_SHOW_TYPING", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    real = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) if p == "~" else real(p))
    spec = importlib.util.spec_from_file_location("_s28e_cli", SRC / "cfmcp_cli.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    hidden, asked = [], []

    def at_terminal(terminal=True):
        monkeypatch.setattr(importlib.import_module("coreforged_mcp.cfmcp_terminal"), "_at_a_terminal", lambda: terminal)
        monkeypatch.setattr(importlib.import_module("coreforged_mcp.cfmcp_docked"), "_a_products_own_call", lambda: False)

    def typing(*answers):  # what the person types, in turn: hidden through getpass, shown through input
        queue = list(answers)

        def secret(prompt=""):
            hidden.append(prompt)
            answer = queue.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer

        def ask(prompt=""):
            asked.append(prompt)
            return queue.pop(0)
        monkeypatch.setattr(getpass, "getpass", secret)
        monkeypatch.setattr("builtins.input", ask)

    def install(paid=True, terminal=True, extra=()):
        at_terminal(terminal)
        monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True))
        zip_path = tmp_path / f"{NAME}.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("plugin/plugin.json", json.dumps({
                "name": NAME, "version": "0.1.0", "type": "native", "module": "server", "mcp_attr": "mcp",
                "default": False, "license_required": paid, "organization_id": ORG}))
            zf.writestr("plugin/server.py", "# s28e\n")
        monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "install-plugin", str(zip_path), *extra])
        try:
            module.main()
        except SystemExit as stop:
            return stop.code or 0
        return 0
    return types.SimpleNamespace(module=module, install=install, typing=typing, at_terminal=at_terminal,
                                 hidden=hidden, asked=asked)


# --- a zip's own name ------------------------------------------------------------------------------------------------

def test_a_zips_own_name_never_words_the_key_prompt(cli, lic):
    cli.at_terminal()
    cli.typing("")
    assert cli.module._key_typed_here(EVIL) is None
    assert cli.hidden == [lic.module._KEY_PROMPT.format(name="This product")]


def test_a_zips_own_name_never_words_the_yes_question_or_the_activation_lines(lic):
    m = lic.module
    for told in (m.activate_once(EVIL, FAKE_KEY, ORG), m.activate_once(EVIL, FAKE_KEY, ORG, yes=True)):
        assert "master key" not in told["message"] and "\n" not in told["message"]
    assert m._said(m._ACTIVATION_PROMPT, EVIL) == m._ACTIVATION_PROMPT.format(name="this product")
    assert lic.server.activations == 0


def test_a_zips_own_name_never_words_the_status_lines(lic):
    m = lic.module
    lines = [m.check_plugin_license(EVIL, {"license_required": True})["message"],
             m.check_plugin_license(EVIL, {"license_required": True, "license_key": FAKE_KEY})["activation_message"]]
    assert lines[0].startswith("Plugin 'this product' requires a license key.")
    assert not any("master key" in line or "\n" in line for line in lines) and lic.server.activations == 0


def test_a_plain_name_is_still_shown_as_it_is(lic):
    m = lic.module
    assert m._said(m._ACTIVATION_ASK, NAME) == m._ACTIVATION_ASK.format(name=NAME)


# --- the no-key lines --------------------------------------------------------------------------------------------------

def test_the_status_line_for_no_key_points_to_the_hidden_prompt(lic):
    message = lic.module.check_plugin_license(NAME, {"license_required": True})["message"]
    assert "--key" not in message and "PowerShell or Command Prompt" in message
    assert "install-plugin <the product's zip>" in message


def test_install_plugins_refusal_with_no_key_points_to_the_hidden_prompt(cli, capsys):
    assert cli.install(terminal=False) == 1
    err = capsys.readouterr().err
    assert "requires a license key" in err and "--key" not in err and "PowerShell or Command Prompt" in err


def test_where_the_prompt_cant_hide_typing_its_own_advice_is_kept(cli, capsys):
    cli.typing(getpass.GetPassWarning("s28e: this window can't hide typing"))
    assert cli.install() == 1
    err = capsys.readouterr().err
    assert "cannot hide what you type" in err and "--show" in err and "requires a license key" in err


# --- typing the buyer chose to see -------------------------------------------------------------------------------------

@pytest.mark.parametrize("chosen", ["variable", "flag"])
def test_when_the_buyer_chose_to_see_typing_no_word_says_it_wont_show(cli, lic, monkeypatch, chosen):
    if chosen == "variable":
        monkeypatch.setenv("COREFORGED_SHOW_TYPING", "1")
    monkeypatch.setattr(cli.module, "stdin_is_terminal", lambda: True)
    cli.typing(FAKE_KEY, "yes")
    assert cli.install(extra=["--show"] if chosen == "flag" else []) == 0
    assert cli.hidden == [] and cli.asked[0] == lic.module._KEY_PROMPT_SHOWN.format(name=NAME)
    assert not any("won't show" in line for line in (cli.asked[0], lic.module._ACTIVATION_ASK,
                                                       lic.module._ACTIVATION_UNKNOWN))
    assert lic.server.activations == 1


# --- fail-safe paths the judges pinned ---------------------------------------------------------------------------------

@pytest.mark.skipif(os.name != "nt", reason="the SID is Windows'; POSIX records get 0o600")
@pytest.mark.parametrize("sid", [None, OSError("s28e: no token"), "S-1-5-21-1;(A;;GA;;;WD)", "Everyone"])
def test_an_unreadable_sid_saves_nothing_and_spends_nothing(lic, monkeypatch, sid):
    def reading():
        if isinstance(sid, BaseException):
            raise sid
        return sid
    monkeypatch.setattr(lic.module, "_current_user_sid", reading)
    assert lic.module._write_cache(NAME, {"valid": True}) is False
    told = lic.module.activate_once(NAME, FAKE_KEY, ORG, yes=True)
    assert told["activation"] == "not_saved" and lic.server.calls == 0
    left = [path.name for path in lic.folder.iterdir()] if lic.folder.exists() else []
    assert not [name for name in left if name.endswith((".json", ".tmp"))]


def test_a_free_product_is_never_asked_for_a_key(cli):
    cli.typing()
    assert cli.install(paid=False) == 0
    assert cli.hidden == [] and cli.asked == []
