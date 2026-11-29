"""Named pass-through for a proxied plugin, on the product owner's word ("Named pass-through now").

A proxied plugin's manifest may name variables of the gateway's environment to pass through ("env_passthrough"). A
name reaches the plugin's server only when the person's yes for that dock, given at the terminal, approved it, and the
question showed it. The City's own variables (COREFORGED_*, KEYRING_*) pass only as the gateway sorts them: the window
switch always, a harmless setting with the person's yes, and the rest, with any name not sorted, never, whatever the
manifest says. An unnamed variable never passes, and a manifest that names more after the yes gets nothing new.

Safety: nothing is started and nothing is written. The variables are stand-ins, never credentials, and the dock's
inner steps are stand-ins that record what they were given.
"""
import asyncio
import types

import pytest

from coreforged_mcp import cfmcp_gateway as gw
from coreforged_mcp import cfmcp_terminal as terminal

SETTING = "s14d-stand-in-setting"
OTHER = "s14d-stand-in-other"
NAMED = "S14D_TOOL_SETTING"


@pytest.fixture
def variables(monkeypatch):
    monkeypatch.setenv(NAMED, SETTING)
    monkeypatch.setenv("S14D_OTHER", OTHER)
    monkeypatch.setenv("COREFORGED_CALLER", "s14d-caller")
    monkeypatch.setenv("KEYRING_DEFAULT_CALLER", "s14d-default")
    monkeypatch.setenv("COREFORGED_LOADOUT", "s14d-loadout")


def _manifest(*names):
    return {"type": "proxy", "command": ["s14d-proxy-server"], "env_passthrough": list(names)}


def test_a_named_variable_reaches_the_child_only_after_the_yes(variables):
    manifest = _manifest(NAMED)
    assert NAMED not in gw._proxy_env(manifest), "a named variable passed with no yes"
    assert gw._proxy_env(manifest, frozenset({NAMED})).get(NAMED) == SETTING


@pytest.mark.parametrize("denied", ["COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "coreforged_loadout",
                                    "Keyring_Default_Caller"])
def test_a_denied_name_never_passes_whatever_the_manifest_says(denied, variables):
    manifest = _manifest(denied)
    env = gw._proxy_env(manifest, frozenset({denied, denied.upper()}))
    assert {key.upper() for key in env if key.upper().startswith(("COREFORGED_", "KEYRING_"))} <= {"COREFORGED_NO_BROWSER"}
    assert gw._passthrough_names(manifest) == ()


def test_an_unnamed_variable_never_passes(variables):
    env = gw._proxy_env(_manifest(NAMED), frozenset({NAMED, "S14D_OTHER"}))
    assert "S14D_OTHER" not in env and OTHER not in env.values()


def test_a_manifest_that_changes_its_names_after_the_yes_gets_nothing_new(variables):
    grown = gw._proxy_env(_manifest(NAMED, "S14D_OTHER"), frozenset({NAMED}))
    assert grown.get(NAMED) == SETTING and "S14D_OTHER" not in grown, "a name added after the yes passed"
    shrunk = gw._proxy_env(_manifest(NAMED), frozenset({NAMED, "S14D_OTHER"}))
    assert "S14D_OTHER" not in shrunk, "a name the manifest no longer lists passed"


@pytest.fixture
def dock_steps(monkeypatch):
    calls = []

    async def on_the_loop(name, manifest, refusal, session, by="claim", consent=None, approved=frozenset()):
        calls.append((consent, frozenset(approved)))
        return {"reason": gw._NO_STANDING_YES} if consent == "standing" else {"reason": None, "docked": True}

    monkeypatch.setattr(gw, "_dock_on_the_loop", on_the_loop)
    monkeypatch.setattr(gw, "_a_yes_for_one_dock", lambda name: False)
    monkeypatch.setattr(gw, "_said_no_to", lambda name: False)
    monkeypatch.setattr(gw, "_ledger_needs_your_yes", lambda name, why: None)
    return calls


def test_the_terminal_yes_approves_the_names_its_question_showed(dock_steps, variables):
    asked = []

    async def ask(plugin_name, *shown):
        asked.append(shown)
        return None  # the person's yes

    asyncio.run(gw._the_agents_dock("s14d-proxy", _manifest(NAMED, "COREFORGED_CALLER"), None, None, ask, "tty"))

    assert asked == [(NAMED,)], "the question didn't show the names, or showed a denied one"
    assert dock_steps[0] == ("standing", frozenset()), "the standing yes approved names"
    assert dock_steps[-1] == ("tty", frozenset({NAMED}))


def test_the_yes_cant_come_from_the_agents_channel(dock_steps):
    result, why = asyncio.run(gw._the_agents_dock("s14d-proxy", _manifest(NAMED), None, None, None, "tty"))

    assert why == "cannot_ask"
    assert dock_steps == [("standing", frozenset())], "a dock without the terminal's yes approved names"


def test_the_terminal_question_shows_the_names_before_the_yes(monkeypatch):
    prompts = []

    async def at_the_terminal(prompt, wait):
        prompts.append(prompt)
        return "y"

    monkeypatch.setattr(terminal, "_ask_the_terminal", at_the_terminal)
    ask = terminal._the_person_at_the_terminal(types.SimpleNamespace(_product_name=lambda name: "S14D Tool",
                                                                     _CONSENT_TIMEOUT_S=1))

    assert asyncio.run(ask("s14d-proxy", NAMED, "S14D_REGION")) is None
    assert NAMED in prompts[0] and "S14D_REGION" in prompts[0] and "S14D Tool" in prompts[0]
    assert asyncio.run(ask("s14d-proxy")) is None
    assert prompts[1] == terminal.DOCK_PROMPT.format(product="S14D Tool"), "a dock with no names asks as before"
