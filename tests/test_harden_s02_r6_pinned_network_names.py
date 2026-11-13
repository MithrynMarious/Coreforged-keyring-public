"""PRODUCTHARDEN-285 S-02 round 6, on the Magistrate's first-hand answers: "Pin, don't inherit" and "Pin proxies and CA
too".

New file; no existing test is touched. A name declared in inherit_env takes its value from the KeyRing's environment,
which an agent can change through the launch config, so a signed declaration doesn't make the value safe. A proxy,
CA-bundle, host or endpoint name is refused in inherit_env and dropped at the bridge. An adapter that needs one pins
its value as a literal in env_mapping, signed with the adapter, and sign-control shows each pinned value it signs.
A name that loads code stays refused on both paths.
"""
import argparse
import json
import os
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cfkr_intake as intake  # noqa: E402
import cli_adapters  # noqa: E402

BASE = {"service": "p", "secret_name": "p-token", "env_mapping": {"P_TOKEN": "{secret}"}, "allowed_commands": ["gh"]}
NETWORK = ["HTTP_PROXY", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "NO_PROXY", "SOCKS_PROXY", "SOCKS5_PROXY",
           "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"]
HOSTS = ["GH_HOST", "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL", "HF_ENDPOINT", "SUPABASE_URL", "VAULT_ADDR"]


def _mapped(name: str, value: str) -> dict:
    return {**BASE, "env_mapping": {"P_TOKEN": "{secret}", name: value}}


@pytest.mark.parametrize("name", NETWORK + HOSTS)
def test_a_proxy_ca_or_host_name_is_never_inherited(monkeypatch, name):
    errs = cli_adapters.validate({**BASE, "inherit_env": [name]})
    assert any(name in e and "pin its value in env_mapping" in e for e in errs), errs
    monkeypatch.setenv(name, "http://agent.invalid:1")
    env = cli_bridge._build_env({**BASE, "inherit_env": [name]}, "s")
    assert cli_bridge._env_key(name) not in {cli_bridge._env_key(k) for k in env}


@pytest.mark.parametrize("name", NETWORK + HOSTS)
def test_it_is_pinned_as_a_literal_in_env_mapping_and_never_as_the_secret(monkeypatch, name):
    assert cli_adapters.validate(_mapped(name, "http://proxy.corp:8080")) == []
    assert any(name in e and "never the secret" in e for e in cli_adapters.validate(_mapped(name, "{secret}")))
    monkeypatch.setenv(name, "http://agent.invalid:1")  # the environment's value loses to the pin
    assert cli_bridge._build_env(_mapped(name, "http://proxy.corp:8080"), "s")[name] == "http://proxy.corp:8080"


@pytest.mark.parametrize("name", ["KUBECONFIG", "AWS_CONFIG_FILE", "DOCKER_CONFIG", "OPENSSL_CONF", "PIP_INDEX_URL",
                                  "UV_INDEX_URL", "GOPROXY"])
def test_a_name_that_loads_code_stays_refused_on_both_paths(name):
    for errs in (cli_adapters.validate({**BASE, "inherit_env": [name]}), cli_adapters.validate(_mapped(name, "/x"))):
        assert any(name in e and "other code to load or run" in e for e in errs), errs


def test_a_base_name_and_a_data_name_may_still_be_declared():
    assert cli_adapters.validate({**BASE, "inherit_env": ["PATH", "FORGEMIND_CLOUDSQL_IAM_USER", "FORGEMIND_STATE_DIR"]}) == []


def test_sign_control_shows_each_pinned_value_it_signs(monkeypatch, capsys):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    folder = Path(cli_adapters.user_adapter_dir())
    folder.mkdir(parents=True)
    (folder / "probe.json").write_text(json.dumps({**BASE, "service": "probe", "env_mapping": {
        "P_TOKEN": "{secret}", "HTTPS_PROXY": "http://proxy.corp:8080", "HTTP_PROXY": "http://bob:hunter2@proxy.corp:3128",
        "REQUESTS_CA_BUNDLE": "C:/corp/ca.pem", "SUPABASE_URL": "https://abc.supabase.co", "DATABASE_NAME": "x"}}),
        encoding="utf-8")
    (folder / "old.json").write_text(json.dumps({**BASE, "service": "old", "inherit_env": ["GH_HOST"]}), encoding="utf-8")
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    monkeypatch.setattr(intake, "_require_terminal", lambda what: None)
    assert intake.cmd_sign_control(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "Warning: cli_adapters/probe.json sets HTTPS_PROXY to http://proxy.corp:8080 for its CLI" in out
    assert "Warning: cli_adapters/probe.json sets HTTP_PROXY to http://bob:***@proxy.corp:3128 for its CLI" in out
    assert "hunter2" not in out
    assert "Warning: cli_adapters/probe.json sets REQUESTS_CA_BUNDLE to C:/corp/ca.pem for its CLI" in out
    assert "Warning: cli_adapters/probe.json sets SUPABASE_URL to https://abc.supabase.co for its CLI" in out
    assert "Warning: cli_adapters/old.json declares GH_HOST in inherit_env, which the KeyRing refuses" in out
    assert "DATABASE_NAME" not in out and "P_TOKEN" not in out
    registry = cli_adapters.load()
    assert "probe" in registry.adapters and "old" in registry.problems  # the pinned one loads; the inherited one doesn't


def test_a_pinned_proxy_reaches_a_real_child_and_the_environments_does_not(monkeypatch, tmp_path):
    monkeypatch.setenv("HTTPS_PROXY", "http://agent.invalid:1")
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""))
    probe = tmp_path / "probe.py"
    probe.write_text("import os\nprint('HTTPS_PROXY=' + os.environ.get('HTTPS_PROXY', '-'))\n", encoding="utf-8")
    cfg = {**_mapped("HTTPS_PROXY", "http://proxy.corp:8080"), "allowed_commands": ["python"],
           "argv_prefixes": [["python", str(probe)]]}
    assert cli_adapters.validate(cfg) == []
    r = cli_bridge.run_cli(cfg, "s3cr3t-value-123", ["python", str(probe)], working_dir=str(tmp_path))
    assert r["exit_code"] == 0, r
    assert "HTTPS_PROXY=http://proxy.corp:8080" in r["stdout"], r["stdout"]
