"""PRODUCTHARDEN-285 S-02 round 3: a declared inherit_env name ending in _KEY is a credential shape.

New file; no existing test is touched. SUPABASE_SERVICE_KEY slipped past the credential pattern in round 2's scan
of the City's adapters. A credential reaches a CLI only from the KeyRing, through env_mapping.
"""
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_cli_bridge as cli_bridge  # noqa: E402
import cli_adapters  # noqa: E402

BASE = {"service": "p", "secret_name": "p-token", "env_mapping": {"P_TOKEN": "{secret}"}, "allowed_commands": ["gh"]}


@pytest.mark.parametrize("name", ["SUPABASE_SERVICE_KEY", "supabase_service_key", "GPG_KEY", "STRIPE_RESTRICTED_KEY"])
def test_a_declared_name_ending_in_key_is_refused_and_never_passes(monkeypatch, name):
    errs = cli_adapters.validate({**BASE, "inherit_env": [name]})
    assert any(name in e and "looks like a credential" in e for e in errs), errs
    monkeypatch.setenv(name, "x" * 24)
    assert name not in cli_bridge._build_env({**BASE, "inherit_env": [name]}, "s")


@pytest.mark.parametrize("name", ["TURKEY_MODE", "KEYBOARD_LAYOUT_NAME", "FORGEMIND_STATE_DIR"])
def test_a_name_that_only_contains_key_may_still_be_declared(name):
    assert cli_adapters.validate({**BASE, "inherit_env": [name]}) == []


def test_an_adapter_may_still_map_its_own_secret_to_a_key_name():
    assert cli_adapters.validate({**BASE, "env_mapping": {"SUPABASE_SERVICE_KEY": "{secret}"}}) == []
