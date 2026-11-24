"""WP04 round A3: on the chat path every reading must be one the question takes. A reading that is not the question's own gets
BAD_READING_DRAFT with the ids and never reaches a word reader."""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, Gate

NOT_OURS = ["ok, keep it", "sure thing", "affirmative"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def walk(gate, path, words=None, reading=None):
    return asyncio.run(g.walk_gate(None, gate, path, owner_words=words, owner_reading=reading))


def step_gate(**kw):
    return Gate(step="s1", paths={"default": Check(buyer_does="Did you click Connect in the popup?", sources=("elicit", "page", "tty"), stakes="pacing")}, **kw)


def yes_no_question():
    return Gate(step="more_info", question=True, owner="digital-analytics",
                paths={"default": Check(buyer_does="Do you want this?", sources=("elicit", "page", "tty"), stakes="pacing", expects=("yes",))})


def ids_line(*ids):
    return f"{g.BAD_READING_DRAFT} Its ids are: {', '.join(ids)}."


@pytest.mark.parametrize("reading", NOT_OURS)
def test_a_reading_that_is_not_the_questions_own_is_refused_at_a_step_gate(home, reading):
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    out = walk(gate, jp, "sure, keep it", reading)
    assert out["verdict"] == "unclear" and out["assumption"] == ids_line("yes", "no", "not_yet") and out["source"] == "chat"
    assert "ask" not in out and out["waiting"] is False  # the owner is not asked again
    state = g.read_journey(jp)
    assert not state.get("gate_verdicts") and not state.get("gate_words")
    assert walk(gate, jp, "yes, done", "yes")["verdict"] == "pass"  # the same ask took the right reading


@pytest.mark.parametrize("reading,verdict", [("yes", "pass"), ("Yes", "pass"), ("no", "refuse"), ("not_yet", "not_yet")])
def test_the_questions_own_readings_are_taken(home, reading, verdict):
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    assert walk(gate, jp, "whatever they typed", reading)["verdict"] == verdict


@pytest.mark.parametrize("reading", NOT_OURS)
def test_a_question_without_choices_takes_the_same_three_and_no_other(home, reading):
    jp, gate = str(home / "j.json"), yes_no_question()
    walk(gate, jp)
    out = walk(gate, jp, "sure thing", reading)
    assert out["verdict"] == "unclear" and out["assumption"] == ids_line("yes", "no", "not_yet")
    assert cfmcp_buyer.buyer_answer("digital-analytics", "discovery", "more_info") is None
    assert walk(gate, jp, "yes", "yes")["verdict"] == "pass"


@pytest.mark.parametrize("reading", NOT_OURS + ["not_yet"])
def test_an_approve_gate_takes_yes_no_or_revise_and_nothing_else(home, reading):
    jp = str(home / "j.json")
    gate = step_gate(kind="approve", proposal="I will rename the tab to Traffic.")
    walk(gate, jp)
    out = walk(gate, jp, "go ahead", reading)
    assert out["verdict"] == "unclear" and out["assumption"] == ids_line("yes", "no", "revise") and "revise" not in out
    assert walk(gate, jp, "go ahead", "yes")["verdict"] == "pass"
