"""A proxied plugin's server gets only the environment it needs: the variables a program needs to start and reach the
network, and the ones its manifest names. Nothing else of the gateway's environment goes with it.

Safety: nothing is started. Popen is a stand-in that records the environment and stops the dock; every value is a
stand-in.
"""
import pytest

from coreforged_mcp import cfmcp_gateway as gw

CLIENT_VALUE = "s14-stand-in-from-a-client-config"


class _Stop(Exception):
    pass


def test_a_proxied_plugin_gets_only_the_environment_it_needs(monkeypatch):
    seen = {}

    def popen(cmd, *args, env=None, **kwargs):
        seen["env"] = dict(env or {})
        raise _Stop

    monkeypatch.setenv("S14_CLIENT_CONFIG_VALUE", CLIENT_VALUE)
    monkeypatch.setenv("COREFORGED_CALLER", "s14-caller")
    monkeypatch.setattr(gw, "_check_kit", lambda name, manifest: None)
    monkeypatch.setattr(gw.subprocess, "Popen", popen)

    with pytest.raises(_Stop):
        gw._dock_proxy_plugin("s14-proxy", {"command": ["s14-proxy-server"], "env": {"S14_NAMED": "named"}})

    env = seen["env"]
    assert "S14_CLIENT_CONFIG_VALUE" not in env and CLIENT_VALUE not in env.values()
    assert "COREFORGED_CALLER" not in env
    assert env.get("S14_NAMED") == "named"
    assert any(key.upper() == "PATH" for key in env)
