"""WP04 round C2a2: a verdict recorded in a journey counts as an answer only when it came through a source the way lists. A chat pass
on a way that doesn't take the chat, a terminal pass on a way with no terminal, or one from a source nobody has is not an answer, in
already_answered and so in walk_gate. The journey is a plain file: what it says is checked against the way, never taken as said."""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, Gate


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def step(sources=("elicit", "page", "tty"), **way):
    return Gate(step="s1", paths={"default": Check(buyer_does="Did you click Connect in the popup?", sources=sources, **way)})


def passed_from(source):
    return {"gate_verdicts": {"s1": {"verdict": "pass", "source": source}}}


@pytest.mark.parametrize("source", ["page", "tty"])
def test_a_pass_from_a_source_the_way_lists_counts(source):
    assert g.already_answered(step(), passed_from(source))["already_given"] is True


def test_a_chat_pass_counts_only_on_a_way_that_takes_the_chat():
    assert g.already_answered(step(stakes="pacing"), passed_from("chat"))["source"] == "chat"
    for way in ({}, {"stakes": "unmarked"}, {"stakes": "consequential", "verb": "spends"}):
        assert g.already_answered(step(**way), passed_from("chat")) is None, way


def test_a_chat_pass_counts_on_a_way_that_lists_chat_among_its_sources_only_when_the_way_takes_the_chat():
    listed = ("elicit", "page", "tty", "chat")  # as the kits built from the gateway's list do
    assert g.already_answered(step(listed, stakes="pacing"), passed_from("chat")) is not None
    assert g.already_answered(step(listed), passed_from("chat")) is None, "unmarked: the chat never answers it"


def test_a_chat_pass_stops_counting_when_the_chat_is_switched_off(monkeypatch):
    monkeypatch.setattr(cfmcp_buyer, "BUYER_SOURCES", tuple(s for s in cfmcp_buyer.BUYER_SOURCES if s != "chat"))
    assert g.already_answered(step(stakes="pacing"), passed_from("chat")) is None


@pytest.mark.parametrize("source", ["tty", "page"])
def test_a_pass_from_a_channel_the_way_has_no_use_for_is_no_answer(source):
    others = tuple(s for s in ("elicit", "page", "tty") if s != source)
    assert g.already_answered(step(others), passed_from(source)) is None


@pytest.mark.parametrize("source", ["scan", "robot", "", None, 7])
def test_a_pass_from_no_source_the_gateway_knows_is_no_answer(source):
    assert g.already_answered(step(), passed_from(source)) is None


def test_the_walk_asks_again_where_the_recorded_pass_does_not_count(home):
    jp = str(home / "j.json")
    g.write_journey(jp, {"version": 1, "steps": {}, **passed_from("chat")})
    out = asyncio.run(g.walk_gate(None, step(), jp))  # a way that doesn't take the chat
    assert "already_given" not in out and out["verdict"] == "not_yet"
    g.write_journey(jp, {"version": 1, "steps": {}, **passed_from("page")})
    assert asyncio.run(g.walk_gate(None, step(), jp))["already_given"] is True


def test_way_lists_follows_the_ways_own_channels():
    way = Check(buyer_does="x", sources=("elicit", "tty"))
    assert g.way_lists(way, "elicit") and g.way_lists(way, "tty")
    assert not g.way_lists(way, "page") and not g.way_lists(way, "chat") and not g.way_lists(way, None)
