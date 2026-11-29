"""What the real dock routes do with a proxied plugin today, pinned so a change to them shows; and the second deny check.

Today no real route passes a named variable: the gate (_dock_gate) refuses a proxied plugin before any question, on the
menu, on coreforged_dock and at the terminal, and the startup dock passes no approved names. Where the yes may happen
is the product owner's call; these tests pin today's answer until he makes it.

Safety: nothing is started, the routes' inner steps are stand-ins, HOME and USERPROFILE point at tmp_path, and any
write under the real home is refused.
"""
import asyncio
import builtins
import inspect
import os

import pytest

from coreforged_mcp import cfmcp_gateway as gw

NAMED = "S14F_TOOL_SETTING"
REAL_HOME = os.path.realpath(os.path.expanduser("~"))


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(h))
    real_open = builtins.open

    def guarded(file, mode="r", *args, **kwargs):
        path = os.path.realpath(os.fspath(file)) if isinstance(file, (str, os.PathLike)) else ""
        if path.startswith(REAL_HOME + os.sep) and any(c in mode for c in "wax+"):
            raise PermissionError(f"the test refused a write under the real home: {path}")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded)
    monkeypatch.setenv(NAMED, "s14f-stand-in-value")
    return h


def _proxied(name):
    """A proxied plugin installed as the buyer's own copy (``_source`` "user", as the registry marks one)."""
    return {"name": name, "type": "proxy", "command": ["s14f-proxy-server"], "env_passthrough": [NAMED],
            "_source": "user"}


@pytest.mark.parametrize("name,claimed,code", [("s14f-third-party", set(), "unknown_product"),
                                               ("digital-analytics", {"digital-analytics"}, "proxied")],
                         ids=["third-party", "a-products-proxied-copy"])
@pytest.mark.parametrize("route", ["menu", "agent", "terminal"])
def test_every_route_refuses_a_proxied_plugin_before_any_question(route, name, claimed, code, home, monkeypatch):
    asked, docked = [], []

    async def ask(plugin_name, *shown):
        asked.append(shown)
        return None

    def dock_proxy(*args, **kwargs):
        docked.append(args)
        raise AssertionError("a proxied server was started")

    monkeypatch.setattr(gw, "_discover_plugins", lambda: {name: _proxied(name)})
    monkeypatch.setattr(gw, "_claimed_plugins", lambda: set(claimed))
    monkeypatch.setattr(gw, "_dock_proxy_plugin", dock_proxy)

    by, consent = {"menu": ("menu", None), "agent": ("agent", None), "terminal": ("agent", "tty")}[route]
    answer = asyncio.run(gw._dock_by_name(name, None, by, ask=ask if route == "terminal" else None, consent=consent))

    assert answer["code"] == code and not answer["docked"]
    assert asked == [] and docked == [], "a question was asked or a server started"


def test_the_startup_dock_passes_only_the_names_the_terminal_approved():
    source = inspect.getsource(gw.load_gateway)
    calls = [line.strip() for line in source.splitlines() if "_dock_proxy_plugin(" in line]
    assert calls == ["result = _dock_proxy_plugin(name, manifest, _approved_at_startup(name, manifest))"], (
        "the startup dock's call changed: check its names")


def test_proxy_env_denies_the_gateways_own_variables_even_if_the_name_list_lets_one_through(home, monkeypatch):
    monkeypatch.setenv("COREFORGED_CALLER", "s14f-caller")
    monkeypatch.setenv("KEYRING_DEFAULT_CALLER", "s14f-default")
    monkeypatch.setattr(gw, "_passthrough_names", lambda manifest: ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"))

    env = gw._proxy_env({"type": "proxy"}, frozenset({"COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER"}))

    assert {key.upper() for key in env if key.upper().startswith(("COREFORGED_", "KEYRING_"))} <= {"COREFORGED_NO_BROWSER"}
