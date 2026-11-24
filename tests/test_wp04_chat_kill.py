"""WP04 round A3: one list switches the chat channel. Taking "chat" out of cfmcp_buyer.BUYER_SOURCES turns it off in the gate module
too: a chat call is refused with one plain line, nothing is recorded, nothing raises, and the page and the terminal answer as before."""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, Gate

CHOICES = (("a", "The first way"), ("b", "The second way"))


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


@pytest.fixture
def chat_off(monkeypatch):
    monkeypatch.setattr(cfmcp_buyer, "BUYER_SOURCES", tuple(s for s in cfmcp_buyer.BUYER_SOURCES if s != "chat"))


def walk(gate, path, words=None, reading=None):
    return asyncio.run(g.walk_gate(None, gate, path, owner_words=words, owner_reading=reading))


def step_gate(step="s1"):
    return Gate(step=step, paths={"default": Check(buyer_does="Did you click Connect in the popup?", sources=("elicit", "page", "tty"), stakes="pacing")})


def question():
    return Gate(step="which_way", question=True, owner="digital-analytics", choices=CHOICES,
                paths={"default": Check(buyer_does="Which way?", sources=("elicit", "page", "tty"), stakes="pacing", expects=("choice",))})


def test_with_chat_listed_the_three_say_so_and_the_other_channels_always_do():
    assert "chat" in cfmcp_buyer.BUYER_SOURCES  # control
    assert "chat" in g._BUYER_SOURCES and "chat" in g._OUTSIDE_THE_FORM and g.chat_allowed(step_gate().paths["default"])
    assert {"elicit", "page", "tty"} <= set(g._BUYER_SOURCES) and {"tty", "page"} <= set(g._OUTSIDE_THE_FORM)


def test_taking_chat_out_of_the_one_list_takes_it_out_of_all_three(chat_off):
    assert "chat" not in g._BUYER_SOURCES and "chat" not in g._OUTSIDE_THE_FORM
    assert g.chat_allowed(step_gate().paths["default"]) is False
    assert {"elicit", "page", "tty"} <= set(g._BUYER_SOURCES) and {"tty", "page"} <= set(g._OUTSIDE_THE_FORM)
    assert "chat" not in list(g._BUYER_SOURCES) and sorted(g._OUTSIDE_THE_FORM) == ["page", "tty"]


@pytest.mark.parametrize("call", [("yes", "yes"), ("yes", None), (None, "yes")], ids=["words and reading", "words only", "reading only"])
def test_a_chat_call_at_a_step_gate_is_refused_with_one_plain_line(home, chat_off, call):
    jp, gate = str(home / "j.json"), step_gate()
    for _ in range(2):  # asked twice: never answered, never already_given
        out = walk(gate, jp, *call)
        assert out["verdict"] == "unclear" and out["assumption"] == g.CHAT_OFF_DRAFT and out["chat_off"] is True
        assert "already_given" not in out and out["waiting"] is False
    state = g.read_journey(jp)
    assert not state.get("gate_verdicts") and not state.get("gate_words") and not state.get("gate_asks")


def test_a_chat_call_at_a_question_is_refused_and_nothing_raises(home, chat_off):
    jp, gate = str(home / "j.json"), question()
    out = walk(gate, jp, "the second", "b")
    assert out["verdict"] == "unclear" and out["assumption"] == g.CHAT_OFF_DRAFT
    assert cfmcp_buyer.buyer_answer("digital-analytics", "discovery", "which_way") is None
    assert not g.read_journey(jp).get("gate_words")


def test_the_page_and_the_terminal_still_answer_with_chat_off(home, chat_off):
    jp = str(home / "j.json")
    plain = walk(step_gate(), jp)  # no words: no chat ask is made, the way waits for the page or the terminal
    assert plain["waiting"] is True and "ask" not in plain and "how_to_answer" not in plain
    g._record_verdict(jp, "s1", "pass", "tty")
    g._record_verdict(jp, "s2", "pass", "page")
    assert walk(step_gate("s1"), jp)["already_given"] is True and walk(step_gate("s2"), jp)["already_given"] is True
    cfmcp_buyer.record("digital-analytics", "which_way", "b", source="page", product="digital-analytics")  # a form's own record
    assert cfmcp_buyer.buyer_answer("digital-analytics", "digital-analytics", "which_way") == "b"


def test_a_chat_pass_from_before_the_switch_answers_nothing_while_it_is_off(home, monkeypatch):
    jp = str(home / "j.json")
    g._record_verdict(jp, "s1", "pass", "chat")
    assert walk(step_gate(), jp)["already_given"] is True  # control: with the channel on, it counts
    monkeypatch.setattr(cfmcp_buyer, "BUYER_SOURCES", tuple(s for s in cfmcp_buyer.BUYER_SOURCES if s != "chat"))
    assert "already_given" not in walk(step_gate(), jp)


def test_the_forms_own_answer_still_passes_with_chat_off(home, chat_off, monkeypatch):
    async def elicited(ctx, check):
        return "yes"

    monkeypatch.setattr(g, "_try_elicit", elicited)  # the AI app's own form, answered
    out = walk(step_gate(), str(home / "j.json"))
    assert out["verdict"] == "pass" and out["source"] == "elicit"
