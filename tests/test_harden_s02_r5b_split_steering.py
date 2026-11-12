"""PRODUCTHARDEN-285 S-02 round 5, corrected by CipherWard's full verdict at 7c7fe75: names that point a CLI
elsewhere come in two kinds, on both of an adapter's paths (inherit_env and env_mapping).

New file; no existing test is touched. A name that can make a CLI load or run code (a config file that names a
command or a library, or a package index) is refused. A name that only points a CLI at another host or endpoint is
allowed when a signed adapter declares or maps it, and sign-control's warning names it, as DEC-008 does for proxies.
"""
import argparse
import json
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
LOADS_CODE = ["KUBECONFIG", "AWS_CONFIG_FILE", "DOCKER_CONFIG", "OPENSSL_CONF", "OPENSSL_CONF_INCLUDE", "GH_CONFIG_DIR",
              "CLOUDSDK_CONFIG", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "UV_INDEX_URL", "PIP_FIND_LINKS",
              "YARN_REGISTRY", "CARGO_REGISTRIES_X_INDEX", "GOPROXY", "GOFLAGS", "CURL_HOME", "JAVA_HOME", "kubeconfig"]
POINTS_ELSEWHERE = ["GH_HOST", "GH_ENTERPRISE_HOST", "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL", "HF_ENDPOINT",
                    "SUPABASE_URL", "DOCKER_HOST", "VAULT_ADDR", "AWS_ENDPOINT_URL", "SOCKS_PROXY", "gh_host"]


@pytest.mark.parametrize("name", LOADS_CODE)
def test_a_name_that_loads_code_is_refused_on_both_paths_and_dropped(monkeypatch, name):
    declared = cli_adapters.validate({**BASE, "inherit_env": [name]})
    mapped = cli_adapters.validate({**BASE, "env_mapping": {"P_TOKEN": "{secret}", name: "/somewhere"}})
    for errs in (declared, mapped):
        assert any(name in e and "other code to load or run" in e for e in errs), errs
    monkeypatch.setenv(name, "/elsewhere")
    assert name not in cli_bridge._build_env({**BASE, "inherit_env": [name]}, "s")


@pytest.mark.parametrize("name", POINTS_ELSEWHERE)
def test_a_name_that_only_points_elsewhere_is_pinned_never_inherited(monkeypatch, name):
    errs = cli_adapters.validate({**BASE, "inherit_env": [name]})
    assert any("pin its value in env_mapping" in e for e in errs), errs
    assert cli_adapters.validate({**BASE, "env_mapping": {"P_TOKEN": "{secret}", name: "https://x.example"}}) == []
    monkeypatch.setenv(name, "https://declared.example")
    env = cli_bridge._build_env({**BASE, "inherit_env": [name]}, "s")
    assert cli_bridge._env_key(name) not in {cli_bridge._env_key(k) for k in env}


def test_sign_control_shows_each_pinned_value_and_each_refused_declaration(monkeypatch, capsys):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    folder = Path(cli_adapters.user_adapter_dir())
    folder.mkdir(parents=True)
    (folder / "probe.json").write_text(json.dumps({
        **BASE, "service": "probe", "inherit_env": ["GH_HOST", "HTTPS_PROXY", "DATABASE_NAME"],
        "env_mapping": {"P_TOKEN": "{secret}", "SUPABASE_URL": "https://abc.supabase.co"}}), encoding="utf-8")
    monkeypatch.setenv("COREFORGED_MASTER_KEY_BACKEND", "file")
    monkeypatch.setattr(intake, "_require_terminal", lambda what: None)
    assert intake.cmd_sign_control(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "cli_adapters/probe.json declares GH_HOST in inherit_env, which the KeyRing refuses" in out
    assert "Warning: cli_adapters/probe.json sets SUPABASE_URL to https://abc.supabase.co for its CLI" in out
    assert "cli_adapters/probe.json declares HTTPS_PROXY in inherit_env, which the KeyRing refuses" in out
    assert "DATABASE_NAME" not in out and out.count("Warning:") == 3
    assert "probe" in cli_adapters.load().problems
