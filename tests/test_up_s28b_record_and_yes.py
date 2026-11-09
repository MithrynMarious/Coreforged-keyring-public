"""The activation record is written whole and owner-only, and only a person's typed yes spends (UPGRADEPATH-265 S-28b).

The record goes to an exclusive owner-only temp file and replaces the old one, so a full disk or a crash leaves the
pending record whole, and a link planted at its path is never followed. install-plugin asks only where a person is at
its terminal, reads the end of input as no, and takes only a typed yes. Two installs at once spend one activation. A
record names its key by a fingerprint, so another key's record reads as none, and a name with path parts saves nothing.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import stat
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import pytest

from checkout_fixtures import child_env

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
FAKE_KEY = "FAKE-LICENSE-KEY-S28B-0000"  # pragma: allowlist secret
OTHER_KEY = "FAKE-LICENSE-KEY-S28B-1111"  # pragma: allowlist secret
ORG = "s28b-org"
NAME = "s28b-plugin"


class _Server:
    """A license server that finds every key valid and counts its activations; ``during`` runs inside the next one."""

    def __init__(self):
        self.activations = 0
        self.during = None

    def post(self, url, body):
        if url.endswith("/activate"):
            self.activations += 1
            if self.during:
                during, self.during = self.during, None
                during()
            return {"id": f"s28b-activation-{self.activations}"}
        return {"status": "granted", "customer_id": "s28b-customer", "benefit": {"product_id": "s28b-product"}}


@pytest.fixture
def env(monkeypatch, tmp_path):
    lic = importlib.import_module("coreforged_mcp.cfmcp_licensing")
    server = _Server()
    monkeypatch.setattr(lic, "_polar_post", server.post)
    monkeypatch.setattr(lic, "_CACHE_DIR", str(tmp_path / "licenses"))
    return types.SimpleNamespace(lic=lic, server=server, folder=tmp_path / "licenses")


def record(env):
    path = env.folder / f"{NAME}_activation.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def full_disk_for_the_activated_record(monkeypatch):
    real = json.dump

    def dump(obj, *args, **kwargs):
        if isinstance(obj, dict) and obj.get("activated"):
            raise OSError(28, "No space left on device")
        return real(obj, *args, **kwargs)
    monkeypatch.setattr(json, "dump", dump)
    return real


# --- the record's write ----------------------------------------------------------------------------------------------

def test_a_spend_whose_record_cant_be_saved_keeps_the_pending_record_and_isnt_called_active(env, monkeypatch):
    real = full_disk_for_the_activated_record(monkeypatch)
    told = env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)
    assert told == {"activation": "not_recorded", "message": env.lic._ACTIVATION_NOT_RECORDED.format(name=NAME)}
    assert record(env)["pending"] is True and env.server.activations == 1
    monkeypatch.setattr(json, "dump", real)
    assert env.lic.activate_once(NAME, FAKE_KEY, ORG)["activation"] == "unconfirmed"


def test_a_crash_between_the_temp_write_and_the_replace_leaves_the_pending_record_whole(env, monkeypatch):
    real = os.replace

    def crash(source, target, *args, **kwargs):
        if str(target).endswith(f"{NAME}_activation.json") and "activated" in Path(source).read_text(encoding="utf-8"):
            raise OSError("the power went")
        return real(source, target, *args, **kwargs)
    monkeypatch.setattr(os, "replace", crash)
    env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)
    assert record(env)["pending"] is True and not list(env.folder.glob("*.tmp"))


def test_a_link_planted_at_the_records_path_is_replaced_never_followed(env):
    env.folder.mkdir(parents=True)
    outside = env.folder.parent / "outside.json"
    outside.write_text('{"kept": true}', encoding="utf-8")
    os.link(outside, env.folder / f"{NAME}_activation.json")
    assert env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)["activation"] == "active"
    assert outside.read_text(encoding="utf-8") == '{"kept": true}'


def test_the_record_is_owner_only(env):
    assert env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)["activation"] == "active"
    path = env.folder / f"{NAME}_activation.json"
    if os.name == "nt":
        shown = subprocess.run(["icacls", str(path)], capture_output=True, text=True,
                               env=child_env(checkout=False)).stdout
        assert "(I)" not in shown and os.environ["USERNAME"].lower() in shown.lower()
    else:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


# --- the yes, through install-plugin itself --------------------------------------------------------------------------

@pytest.fixture
def cli(env, monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    real = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) if p == "~" else real(p))
    spec = importlib.util.spec_from_file_location("_s28b_cli", SRC / "cfmcp_cli.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    zip_path = tmp_path / f"{NAME}.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("plugin/plugin.json", json.dumps({
            "name": NAME, "version": "0.1.0", "type": "native", "module": "server", "mcp_attr": "mcp",
            "default": False, "license_required": True, "organization_id": ORG}))
        zf.writestr("plugin/server.py", "# s28b\n")
    asked = []

    def install(answer="yes", terminal=True, own_call=False):
        monkeypatch.setattr(importlib.import_module("coreforged_mcp.cfmcp_terminal"), "_at_a_terminal", lambda: terminal)
        monkeypatch.setattr(importlib.import_module("coreforged_mcp.cfmcp_docked"), "_a_products_own_call",
                            lambda: own_call)
        monkeypatch.setattr(sys, "stdin", types.SimpleNamespace(isatty=lambda: True))  # as NUL is, on Windows

        def ask(prompt=""):
            asked.append(prompt)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        monkeypatch.setattr("builtins.input", ask)
        monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "install-plugin", str(zip_path), "--key", FAKE_KEY])
        module.main()
    return types.SimpleNamespace(install=install, asked=asked)


@pytest.mark.parametrize("terminal, own_call", [(False, False), (True, True)])
def test_install_asks_only_where_a_person_is_at_its_terminal(cli, env, terminal, own_call):
    cli.install(terminal=terminal, own_call=own_call)
    assert cli.asked == [] and env.server.activations == 0


@pytest.mark.parametrize("answer", ["", "y", "ok", "no", "yes please"])
def test_only_a_typed_yes_is_a_yes(cli, env, answer):
    cli.install(answer=answer)
    assert len(cli.asked) == 1 and env.server.activations == 0


def test_the_end_of_input_is_a_no_with_no_traceback(cli, env, capsys):
    cli.install(answer=EOFError())
    assert env.server.activations == 0 and "Traceback" not in capsys.readouterr().err


def test_a_typed_yes_is_asked_for_once_and_spends_one(cli, env, capsys):
    cli.install(answer="yes")
    assert cli.asked == [env.lic._ACTIVATION_PROMPT.format(name=NAME)] and env.server.activations == 1
    assert "Activated." in capsys.readouterr().out


def test_install_never_says_activated_when_the_record_couldnt_be_saved(cli, env, monkeypatch, capsys):
    full_disk_for_the_activated_record(monkeypatch)
    cli.install(answer="yes")
    shown = capsys.readouterr()
    assert "Activated." not in shown.out and env.lic._ACTIVATION_NOT_RECORDED.format(name=NAME) in shown.err


# --- two at once, a record per key, and a name with path parts --------------------------------------------------------

def test_two_installs_at_once_spend_one_activation(env):
    second = []
    env.server.during = lambda: second.append(env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True))
    assert env.lic.activate_once(NAME, FAKE_KEY, ORG, yes=True)["activation"] == "active"
    assert second[0]["activation"] == "unconfirmed" and env.server.activations == 1


def test_a_record_for_another_key_reads_as_none_and_holds_no_key(env):
    assert env.lic.activate_once(NAME, OTHER_KEY, ORG, yes=True)["activation"] == "active"
    kept = (env.folder / f"{NAME}_activation.json").read_text(encoding="utf-8")
    assert OTHER_KEY not in kept and FAKE_KEY not in kept
    assert env.lic.activate_once(NAME, FAKE_KEY, ORG)["activation"] == "waiting"
    assert env.lic.activate_once(NAME, OTHER_KEY, ORG)["activation"] == "active"


@pytest.mark.parametrize("name", ["../outside", "a/b", "a\\b", "..", ""])
def test_a_name_with_path_parts_saves_nothing_and_spends_nothing(env, tmp_path, name):
    assert env.lic.activate_once(name, FAKE_KEY, ORG, yes=True)["activation"] == "not_saved"
    assert env.server.activations == 0 and not (tmp_path / "outside_activation.json").exists()
