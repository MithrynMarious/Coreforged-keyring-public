"""WP04 round A: the owner answers in the chat, the AI passes the owner's words and its own reading of them, and the gateway reads
no word. It records the words as the proof and the reading as the answer. The channel's guards stay: a question the gateway asked,
no echo, no long text, and a step already answered is not asked again."""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, Gate

CHOICES = (("a", "The first way"), ("b", "The second way"), ("c", "Neither"))
VAGUE = "hmm, probably the second one I guess"  # no list of words holds this; the old reader asked again


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def walk(gate, path, words=None, reading=None):
    return asyncio.run(g.walk_gate(None, gate, path, owner_words=words, owner_reading=reading))


def question():
    return Gate(step="which_way", question=True, owner="digital-analytics", choices=CHOICES,
                paths={"default": Check(buyer_does="Which way do you want to go?", sources=("elicit", "page", "tty"), stakes="pacing",
                                        expects=("choice",))})


def step_gate(**kw):
    return Gate(step="s1", paths={"default": Check(buyer_does="Did you click Connect in the popup?",
                                                    sources=("elicit", "page", "tty"), stakes="pacing")}, **kw)


def stored():
    return cfmcp_buyer.buyer_answer("digital-analytics", "discovery", "which_way")


def test_the_ask_hands_the_ai_the_choice_ids_and_what_to_pass(home):
    asked = walk(question(), str(home / "j.json"))
    assert asked["waiting"] and asked["ask"].startswith("Which way")
    assert asked["choices"] == [{"id": "a", "label": "The first way"}, {"id": "b", "label": "The second way"},
                                {"id": "c", "label": "Neither"}]
    assert "owner_reading" in asked["how_to_answer"] and "owner_reading" in asked


def test_the_words_are_the_proof_and_the_reading_is_the_answer(home):
    jp, gate = str(home / "j.json"), question()
    walk(gate, jp)
    done = walk(gate, jp, "the second, please", "b")
    assert done["verdict"] == "pass" and done["source"] == "chat" and "read_back" in done
    assert "The second way" in done["assumption"] and "second, please" not in done["assumption"]  # says its reading, never the words
    assert stored() == "b"
    assert g.read_journey(jp)["gate_words"]["which_way"] == "the second, please"


def test_no_list_of_words_decides_what_the_ai_read(home):
    jp, gate = str(home / "j.json"), question()
    assert g.read_choice(VAGUE, CHOICES) is None  # control: the reader that used to stand here asked again
    walk(gate, jp)
    done = walk(gate, jp, VAGUE, "b")
    assert done["verdict"] == "pass" and stored() == "b" and "ask" not in done  # and nothing asked the owner again


def test_a_reading_that_is_no_choice_is_not_taken_and_the_owner_is_not_asked_again(home):
    jp, gate = str(home / "j.json"), question()
    walk(gate, jp)
    for bad in ("second", "B", "maybe", "yes"):
        out = walk(gate, jp, VAGUE, bad)
        assert out["verdict"] == "unclear" and "ids are: a, b, c" in out["assumption"] and "ask" not in out
    assert stored() is None and "gate_words" not in g.read_journey(jp)
    assert walk(gate, jp, VAGUE, "b")["verdict"] == "pass"  # the same ask took the right reading


def test_words_without_a_reading_ask_the_ai_for_it_and_never_the_owner(home):
    jp, gate = str(home / "j.json"), question()
    walk(gate, jp)
    out = walk(gate, jp, "the second")
    assert out["verdict"] == "unclear" and out["reading_needed"] is True and out["assumption"] == g.READING_NEEDED_DRAFT
    assert "ask" not in out and stored() is None


def test_a_correction_from_the_owner_is_a_new_answer(home):
    jp, gate = str(home / "j.json"), question()
    walk(gate, jp)
    assert walk(gate, jp, "the first", "a")["verdict"] == "pass" and stored() == "a"
    again = walk(gate, jp, "no wait, I meant neither", "c")
    assert again["verdict"] == "pass" and stored() == "c" and "ask" not in again
    assert g.read_journey(jp)["gate_words"]["which_way"] == "no wait, I meant neither"


def test_a_step_gate_takes_the_reading_not_the_words(home):
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    held = walk(gate, jp, "yes, but give me a minute first", "not_yet")  # the words hold a yes; the AI read a wait
    assert held["verdict"] == "not_yet" and "gate_verdicts" not in g.read_journey(jp)
    done = walk(gate, jp, "yes, done", "yes")
    assert done["verdict"] == "pass" and done["source"] == "chat"
    state = g.read_journey(jp)
    assert state["gate_verdicts"]["s1"] == {"verdict": "pass", "source": "chat"} and state["gate_words"]["s1"] == "yes, done"


def test_an_approve_gate_takes_yes_and_hands_back_a_revise(home):
    jp, gate = str(home / "j.json"), step_gate(kind="approve", proposal="I will rename the tab to Traffic.")
    asked = walk(gate, jp)
    assert asked["kind"] == "approve" and "revise" in asked["owner_reading"]
    changed = walk(gate, jp, "call it Visitors instead", "revise")
    assert changed["verdict"] == "unclear" and changed["revise"] is True and "gate_verdicts" not in g.read_journey(jp)
    assert walk(gate, jp, "good", "yes")["verdict"] == "pass"


def test_the_guards_stay_with_a_reading_in_hand(home):
    jp, gate = str(home / "j.json"), question()
    early = walk(gate, jp, "the second", "b")  # nothing asked yet: the words are not taken
    assert early["waiting"] is True and early["ask"] and stored() is None
    asked = walk(gate, jp)["ask"]
    assert walk(gate, jp, asked, "b")["assumption"] == g.ECHO_DRAFT
    assert walk(gate, jp, "the second " * 100, "b")["assumption"] == g.TOO_LONG_DRAFT
    assert stored() is None and walk(gate, jp, "the second", "b")["verdict"] == "pass"


def test_a_step_already_answered_is_not_asked_again_and_takes_no_new_reading(home):
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    walk(gate, jp, "yes", "yes")
    again = walk(gate, jp, "no", "no")
    assert again["verdict"] == "pass" and again["already_given"] is True and "ask" not in again


def test_the_kill_drops_chat_and_the_answer_stops_counting(home, monkeypatch):
    monkeypatch.setattr(cfmcp_buyer, "BUYER_SOURCES", tuple(s for s in cfmcp_buyer.BUYER_SOURCES if s != "chat"))
    assert "chat" not in cfmcp_buyer.BUYER_SOURCES  # the one-line KILL, as wave 1 wrote it
