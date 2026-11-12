"""PRODUCTHARDEN-285 S-02 round 3: the KeyRing's own writers re-sign, shipped defaults re-sign on an upgrade,
and an adapter may declare proxy and CA-bundle names (the Magistrate's answers, 2026-11-01).

New file; no existing test is touched. The signing key goes to the file fallback under the per-test scratch home
(conftest), never a real OS keystore. A package template is a copy in tmp_path (control_signing._HERE points at
it), so no file in this checkout's src/ is written.
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cfkr_control_signing as cs  # noqa: E402
import cfkr_hostbind_cli as hostbind  # noqa: E402
import cfkr_intake as intake  # noqa: E402
import cfkr_remove as remove  # noqa: E402
import cli_adapters  # noqa: E402


@pytest.fixture(autouse=True)
def _file_backend(monkeypatch):
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")


def _ring() -> Path:
    ring = Path(cs.user_keyring_dir())
    ring.mkdir(parents=True, exist_ok=True)
    return ring


def _sha(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _sig(path: Path) -> str:
    return cs._hmac(cs.signing_key(create=False), path.read_bytes())


# --- the KeyRing's own writers ---------------------------------------------------------------------

@pytest.mark.parametrize("writer,identity", [
    (hostbind._save, "secret_manifest.json"),
    (intake._write_json, "permissions.json"),
    (remove._write_json, "permissions.json"),
])
def test_a_writers_change_reads_back_and_an_edit_on_disk_is_still_refused(writer, identity):
    path = _ring() / identity
    path.write_text(json.dumps({"secrets": {}}), encoding="utf-8")
    assert cs.adopt_if_fresh([(identity, str(path))]) == [identity]

    writer(str(path), {"secrets": {"a-key": {"service": "a", "allowed_hosts": ["api.a.example"]}}})
    cs.verify(str(path), identity)  # the buyer's own change: no refusal on the next read

    path.write_text(json.dumps({"secrets": {"a-key": {"allowed_hosts": ["evil.example"]}}}), encoding="utf-8")
    with pytest.raises(cs.ControlFileRefused, match="has changed since it was signed"):
        cs.verify(str(path), identity)
    # A writer refuses to write over it, so it can never bless the edit.
    with pytest.raises((cs.ControlFileRefused, intake.IntakeError), match="has changed since it was signed"):
        writer(str(path), {"secrets": {}})
    with pytest.raises(cs.ControlFileRefused):
        cs.verify(str(path), identity)


def test_before_adoption_a_write_signs_nothing():
    path = _ring() / "permissions.json"
    intake._write_json(str(path), {"tester": []})
    assert not Path(cs._registry_path()).exists()
    cs.verify(str(path), "permissions.json")


def test_an_adapter_a_writer_writes_is_signed_under_its_own_name():
    folder = Path(cli_adapters.user_adapter_dir())
    folder.mkdir(parents=True)
    adapter = folder / "probe.json"
    assert cs.identity_for(str(adapter)) == "cli_adapters/probe.json"
    assert cs.identity_for(str(_ring() / ".secrets.json")) is None
    cs.adopt_if_fresh([])
    adapter.write_text("{}", encoding="utf-8")
    cs.record_write(str(adapter))
    cs.verify(str(adapter), "cli_adapters/probe.json")


# --- shipped defaults on an upgrade ----------------------------------------------------------------

def test_the_shipped_default_hashes_match_the_templates_beside_the_module():
    for identity, (name, sha) in cs.SHIPPED_DEFAULTS.items():
        assert _sha((PLUGIN / name).read_bytes()) == sha, f"{name} changed: update SHIPPED_DEFAULTS[{identity!r}]"


@pytest.fixture
def template(monkeypatch, tmp_path):
    """A package folder of the test's own, its permissions template at the old release's bytes."""
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    tpl = plugin / "cfkr_permissions.json"
    old = b'{"_default": []}\n'
    tpl.write_bytes(old)
    monkeypatch.setattr(cs, "_HERE", str(plugin))
    monkeypatch.setitem(cs.SHIPPED_DEFAULTS, "permissions.json", ("cfkr_permissions.json", _sha(old)))
    assert cs.adopt_if_fresh([("permissions.json", str(tpl))]) == ["permissions.json"]
    assert "permissions.json" in cs._load_registry()["defaults"]
    return tpl


def _upgrade(monkeypatch, tpl: Path, new: bytes) -> None:
    """The new release replaces the template, and its code names the bytes it ships."""
    monkeypatch.setitem(cs.SHIPPED_DEFAULTS, "permissions.json", ("cfkr_permissions.json", _sha(new)))
    tpl.write_bytes(new)


@pytest.mark.parametrize("new", [b'{"_default": [], "_admin": []}\n', b'{"_default": [], "_admin": []}\r\n'])
def test_an_upgrades_new_default_is_re_signed_when_its_bytes_are_what_the_package_ships(monkeypatch, template, new):
    _upgrade(monkeypatch, template, b'{"_default": [], "_admin": []}\n')
    template.write_bytes(new)  # a CRLF build of the same release reads the same
    cs.verify(str(template), "permissions.json")
    assert cs._load_registry()["sigs"]["permissions.json"] == _sig(template)  # re-signed, not just let through


def test_any_other_change_to_a_default_stays_refused(monkeypatch, template):
    _upgrade(monkeypatch, template, b'{"_default": [], "_admin": []}\n')
    template.write_bytes(b'{"_default": ["*"]}\n')  # not what the package ships
    with pytest.raises(cs.ControlFileRefused, match="has changed since it was signed"):
        cs.verify(str(template), "permissions.json")


def test_a_buyers_copy_is_never_re_signed_for_holding_the_default_bytes(monkeypatch, template):
    copy = _ring() / "permissions.json"
    copy.write_text('{"tester": ["a-key"]}\n', encoding="utf-8")
    cs.record_write(str(copy))  # a writer made the buyer's copy, so its signature is the copy's
    assert "permissions.json" not in cs._load_registry()["defaults"]
    cs.verify(str(template), "permissions.json")  # a server started before the copy still reads the template
    cs.verify(str(copy), "permissions.json")      # and the copy still verifies: nothing flip-flopped
    copy.write_bytes(template.read_bytes())       # an edit to the copy, even to the default's bytes
    with pytest.raises(cs.ControlFileRefused):
        cs.verify(str(copy), "permissions.json")


# --- proxy and CA-bundle names ---------------------------------------------------------------------

def test_a_proxy_or_ca_name_is_pinned_in_env_mapping_never_inherited_and_a_code_loader_never_passes():
    names = ["HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "NO_PROXY", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"]
    base = {"service": "p", "secret_name": "p-token", "env_mapping": {"P_TOKEN": "{secret}"},
            "allowed_commands": ["gh"]}
    for name in names:  # an inherited value could come from an edited launch config, so it is refused
        errs = cli_adapters.validate({**base, "inherit_env": [name]})
        assert any("pin its value in env_mapping" in e for e in errs), (name, errs)
    for bad in ("PYTHONPATH", "NODE_OPTIONS", "LD_PRELOAD", "OTHER_API_TOKEN"):
        assert cli_adapters.validate({**base, "inherit_env": [bad]})
    # A literal pin in the adapter validates; the secret itself is never the value.
    pinned = {"P_TOKEN": "{secret}", "HTTPS_PROXY": "http://proxy.corp:3128"}
    assert cli_adapters.validate({**base, "env_mapping": pinned}) == []
    assert any("HTTPS_PROXY" in e for e in cli_adapters.validate(
        {**base, "env_mapping": {"P_TOKEN": "{secret}", "HTTPS_PROXY": "{secret}"}}))


def test_a_pinned_proxy_reaches_the_cli_after_signing_with_its_value_shown(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(tmp_path / "corp-ca.pem"))
    monkeypatch.setenv("HTTP_PROXY", "http://undeclared.invalid:8080")
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""))
    probe = tmp_path / "probe.py"
    probe.write_text("import os\nfor n in ('HTTPS_PROXY', 'REQUESTS_CA_BUNDLE', 'HTTP_PROXY'):\n"
                     "    print(n, n in os.environ)\n", encoding="utf-8")
    folder = Path(cli_adapters.user_adapter_dir())
    folder.mkdir(parents=True)
    ca = str(tmp_path / "corp-ca.pem")
    (folder / "probe.json").write_text(json.dumps({
        "service": "probe", "secret_name": "probe-token",
        "env_mapping": {"PROBE_TOKEN": "{secret}", "HTTPS_PROXY": "http://proxy.corp:3128", "REQUESTS_CA_BUNDLE": ca},
        "allowed_commands": ["python"], "argv_prefixes": [["python", str(probe)]]}), encoding="utf-8")

    monkeypatch.setattr(intake, "_require_terminal", lambda what: None)  # the person at the terminal
    assert intake.cmd_sign_control(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "Warning: cli_adapters/probe.json sets HTTPS_PROXY to http://proxy.corp:3128 for its CLI" in out
    assert f"Warning: cli_adapters/probe.json sets REQUESTS_CA_BUNDLE to {ca} for its CLI" in out
    assert "sets HTTP_PROXY" not in out

    cfg = cli_adapters.load().adapters["probe"]  # signed, so it loads
    r = cli_bridge.run_cli(cfg, "s3cr3t-value-123", ["python", str(probe)], working_dir=str(tmp_path))
    assert r["exit_code"] == 0, r
    assert "HTTPS_PROXY True" in r["stdout"] and "REQUESTS_CA_BUNDLE True" in r["stdout"]
    assert "HTTP_PROXY False" in r["stdout"], "an undeclared proxy never reaches the CLI"
