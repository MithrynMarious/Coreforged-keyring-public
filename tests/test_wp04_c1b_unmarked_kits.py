"""WP04 round C1b: a way that declares nothing is unmarked. It acts as a consequential way does, so the chat never answers it, but it
loads. A kit written before the marks existed (it builds its sources from the gateway's list, which lists the chat, and calls
validate_gates at import) keeps serving its product: it loses the chat, not the product. The gateway never offers the chat on an
unmarked or consequential way, and a consequential way's refusal asks nobody: the next call, without their words, asks the owner
in the AI app's own form."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import types

import pytest

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, Gate

CHOICES = (("a", "The first way"), ("b", "The second way"))
SOURCES = ("elicit", "page", "tty")
KEPT = ("gate_words", "gate_quotes", "gate_readings", "gate_asks", "gate_verdicts")
UNMARKED_LINE = g.CONSEQUENTIAL_DRAFT.format(what=g.STAKES_UNMARKED_DRAFT)

# What a kit looked like before the marks: sources from the running gateway's list, no stakes, validate_gates at import.
KIT = '''
import os
from coreforged_mcp.cfmcp_buyer import BUYER_SOURCES
from coreforged_mcp.cfmcp_gate import Check, Gate, validate_gates
JOURNEY_PATH = os.path.join(os.path.expanduser("~"), ".coreforged", "standin", "journey.json")
QUESTIONS = {"which_way": Gate(step="which_way", question=True, owner="digital-analytics",
    choices=(("a", "The first way"), ("b", "The second way")),
    paths={"default": Check(buyer_does="Which way? Type a number or the words: 1. The first way 2. The second way",
                            sources=BUYER_SOURCES, expects=("choice",), remembered=True)})}
GATES = {"sign_off": Gate(step="sign_off", paths={"default": Check(
    buyer_does="Have you reviewed what was set up, and is it right? Type yes or no.", sources=BUYER_SOURCES, expects=("yes",))})}
validate_gates(QUESTIONS)
validate_gates(GATES)
'''


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def walk(gate, path, words=None, reading=None, quote=None, ctx=None):
    return asyncio.run(g.walk_gate(ctx, gate, path, owner_words=words, owner_reading=reading, consent_quote=quote))


def question(**way):
    return Gate(step="which_way", question=True, owner="digital-analytics", choices=CHOICES,
                paths={"default": Check(buyer_does="Which way?", sources=SOURCES, expects=("choice",), **way)})


def step_gate(**way):
    return Gate(step="s1", paths={"default": Check(buyer_does="Did you click Connect in the popup?", sources=SOURCES, **way)})


def nothing_kept(jp):
    return not any(key in g.read_journey(jp) for key in KEPT)


def load_kit(tmp_path):
    source = tmp_path / "standin_journey.py"
    source.write_text(KIT, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("_wp04_c1b_standin", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # validate_gates runs here, as it does when a kit's journey is imported
    return module


class Client:
    """A client that declared form elicitation and answers the form it is asked, noting each ask."""

    def __init__(self, answer):
        self.asked = []
        self._answer = answer
        capabilities = types.SimpleNamespace(elicitation=types.SimpleNamespace(form=object(), url=None))
        self.session = types.SimpleNamespace(client_params=types.SimpleNamespace(capabilities=capabilities),
                                             elicit_form=self.elicit_form)

    async def elicit_form(self, message, requestedSchema):
        self.asked.append(message)
        return types.SimpleNamespace(action="accept", content={"answer": self._answer})


def test_a_kit_written_before_the_marks_loads_with_the_chat_listed_and_loses_only_the_chat(home, tmp_path):
    kit = load_kit(tmp_path)  # control: nothing raised at import
    ways = [gate.paths["default"] for gate in (*kit.QUESTIONS.values(), *kit.GATES.values())]
    assert len(ways) == 2 and all("chat" in way.sources and way.stakes == "unmarked" for way in ways)
    for gate, words, reading in ((kit.QUESTIONS["which_way"], "the second one", "b"), (kit.GATES["sign_off"], "yes, it is right", "yes")):
        jp = str(home / f"{gate.step}.json")
        out = walk(gate, jp, words, reading)
        assert out["verdict"] == "not_yet" and out["waiting"] is True and out["source"] is None and out["consequential"] is True
        assert out["assumption"] == UNMARKED_LINE
        assert nothing_kept(jp) and cfmcp_buyer.buyer_answer("digital-analytics", "discovery", "which_way") is None


def test_the_unmarked_kit_still_answers_on_the_page(home, tmp_path):
    kit = load_kit(tmp_path)
    jp = str(home / "j.json")
    page = asyncio.run(g.answer_from_buyer(None, kit.GATES["sign_off"], "default", jp, page_answer="yes"))
    assert page["verdict"] == "pass" and page["source"] == "page"
    which = asyncio.run(g.answer_from_buyer(None, kit.QUESTIONS["which_way"], "default", jp, page_answer="The second way"))
    assert which["verdict"] == "pass" and which["source"] == "page"
    assert cfmcp_buyer.buyer_answer("digital-analytics", "discovery", "which_way") == "b"


@pytest.mark.parametrize("build", [question, step_gate], ids=["question", "step"])
@pytest.mark.parametrize("way", [{}, {"stakes": "unmarked"}, {"stakes": "consequential"}, {"stakes": "consequential", "verb": "deletes"}],
                         ids=["declares nothing", "unmarked", "consequential", "deletes"])
def test_no_chat_is_offered_on_an_unmarked_or_consequential_way(home, build, way):
    offered = walk(build(stakes="pacing"), str(home / "pacing.json"))  # control: a pacing way tells the AI what to pass
    assert "ask" in offered and "owner_words" in json.dumps(offered)
    jp = str(home / "other.json")
    for words in (None, "yes please"):
        out = walk(build(**way), jp, words, "yes" if words else None)
        assert not {"ask", "how_to_answer"} & set(out)
        assert "owner_words" not in json.dumps(out) and "owner_reading" not in json.dumps(out)
        assert g.CHAT_ASKS not in g.read_journey(jp)




@pytest.mark.parametrize("way", [{}, {"stakes": "consequential", "verb": "spends"}], ids=["unmarked", "spends"])
def test_the_refusal_asks_nobody_and_the_next_call_asks_through_the_apps_own_form(home, way):
    client, jp, gate = Client("yes"), str(home / "j.json"), step_gate(**way)
    out = walk(gate, jp, "Yes, go ahead", "yes", ctx=client)
    assert out["verdict"] == "not_yet" and out["consequential"] is True and client.asked == []
    assert nothing_kept(jp)
    asked = walk(gate, jp, ctx=client)  # without their words: the owner is asked, in the app's own form
    assert client.asked == [g.asked_as(gate.paths["default"])]
    assert asked["verdict"] == "pass" and asked["source"] == "elicit"
    assert g.read_journey(jp).get("gate_verdicts") and len(client.asked) == 1  # the form's answer is kept, and nobody was asked twice


def test_a_question_is_asked_through_the_form_after_the_refusal_too(home):
    client, jp, gate = Client("The second way"), str(home / "j.json"), question()
    out = walk(gate, jp, "the second one", "b", ctx=client)
    assert out["assumption"] == UNMARKED_LINE and client.asked == [] and nothing_kept(jp)
    asked = walk(gate, jp, ctx=client)
    assert len(client.asked) == 1 and asked["verdict"] == "pass" and asked["source"] == "elicit"
    assert cfmcp_buyer.buyer_answer("digital-analytics", "discovery", "which_way") == "b"
