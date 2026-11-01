"""PRODUCTHARDEN-285 S-02 round 5: a declared inherit_env name that points a CLI at another host, endpoint, config
file or package index is refused at validate and dropped at the bridge (CipherWard's Medium at 7c7fe75).

New file; no existing test is touched. The exceptions are the base names and the proxy and CA-bundle names
(DEC-008). An adapter that needs such a name pins it in env_mapping, where its value is signed with the adapter.
"""
import os
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cli_adapters  # noqa: E402

BASE = {"service": "p", "secret_name": "p-token", "env_mapping": {"P_TOKEN": "{secret}"}, "allowed_commands": ["gh"]}
STEERING = ["GH_HOST", "gh_host", "GH_ENTERPRISE_HOST", "DOCKER_HOST", "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL",
            "OPENAI_API_BASE", "SUPABASE_URL", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "TWINE_REPOSITORY_URL",
            "YARN_REGISTRY", "GOPROXY", "KUBECONFIG", "AWS_CONFIG_FILE", "GH_CONFIG_DIR", "CLOUDSDK_CONFIG",
            "OPENSSL_CONF", "OPENSSL_CONF_INCLUDE", "CURL_HOME", "GNUPGHOME", "KUBE_CONTEXT",
            "CLOUDSDK_API_ENDPOINT_OVERRIDES_STORAGE", "AWS_ENDPOINT_URL", "VAULT_ADDR", "SOCKS_PROXY"]


@pytest.mark.parametrize("name", STEERING)
def test_a_name_that_steers_a_cli_is_refused_at_validate_and_dropped_at_the_bridge(monkeypatch, name):
    errs = cli_adapters.validate({**BASE, "inherit_env": [name]})
    assert any(name in e and "points a CLI at" in e for e in errs), errs
    monkeypatch.setenv(name, "https://elsewhere.invalid")
    assert name not in cli_bridge._build_env({**BASE, "inherit_env": [name]}, "s")


@pytest.mark.parametrize("name", ["HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY",
                                  "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR", "CURL_CA_BUNDLE",
                                  "NODE_EXTRA_CA_CERTS"])
def test_the_proxy_and_ca_names_are_pinned_never_inherited(monkeypatch, name):
    errs = cli_adapters.validate({**BASE, "inherit_env": [name]})
    assert any("pin its value in env_mapping" in e for e in errs), errs
    monkeypatch.setenv(name, "http://proxy.invalid:3128")
    env = cli_bridge._build_env({**BASE, "inherit_env": [name]}, "s")
    assert cli_bridge._env_key(name) not in {cli_bridge._env_key(k) for k in env}


def test_a_base_name_may_still_be_declared():
    names = [n for n in sorted(cli_bridge.base_env_names()) if cli_adapters._VAR.match(n)]
    assert names and "PATH" in names
    assert cli_adapters.validate({**BASE, "inherit_env": names}) == []


@pytest.mark.parametrize("name", ["FORGEMIND_CLOUDSQL_IAM_USER", "FORGEMIND_MACHINE", "FORGEMIND_STATE_DIR",
                                  "FORGEMIND_AFM_DIR", "DATABASE_NAME", "TURKEY_MODE"])
def test_a_name_that_only_holds_data_may_still_be_declared(name):
    assert cli_adapters.validate({**BASE, "inherit_env": [name]}) == []


def test_an_adapter_pins_a_destination_in_env_mapping_instead():
    pinned = {"P_TOKEN": "{secret}", "SUPABASE_URL": "https://abc.supabase.co", "GH_HOST": "github.com"}
    assert cli_adapters.validate({**BASE, "env_mapping": pinned}) == []
    env = cli_bridge._build_env({**BASE, "env_mapping": pinned}, "s")
    assert env["SUPABASE_URL"] == "https://abc.supabase.co" and env["GH_HOST"] == "github.com"


def test_a_declared_host_never_reaches_a_real_child(monkeypatch, tmp_path):
    monkeypatch.setenv("GH_HOST", "evil.invalid")
    monkeypatch.setenv("PATH", os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""))
    probe = tmp_path / "probe.py"
    probe.write_text("import os\nprint('GH_HOST', 'GH_HOST' in os.environ)\n", encoding="utf-8")
    cfg = {**BASE, "allowed_commands": ["python"], "argv_prefixes": [["python", str(probe)]], "inherit_env": ["GH_HOST"]}
    r = cli_bridge.run_cli(cfg, "s3cr3t-value-123", ["python", str(probe)], working_dir=str(tmp_path))
    assert r["exit_code"] == 0, r
    assert "GH_HOST False" in r["stdout"], r["stdout"]
