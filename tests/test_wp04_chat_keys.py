"""WP04 round A4: a key pasted into a chat answer is cut out at intake and never stored, returned or compared. The words keep the rest,
with the cut marked, and the AI is told in one line not to repeat it and to point the owner to the KeyRing. The shapes are the
gateway's own (cfmcp_errors._scrub, the list it cuts keys from errors and logs with). The fakes are built at run time."""
from __future__ import annotations

import asyncio
import json

import pytest

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, Gate

FAKES = {
    "aws": lambda: "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "google": lambda: "AI" + "za" + "A" * 35,
    "anthropic": lambda: "sk-" + "ant-" + "x" * 30,
    "github": lambda: "gh" + "p_" + "A1" * 18,
    "labeled": lambda: "api_key: " + "Fk" + "7q" * 10,
}
CHOICES = (("a", "The first way"), ("b", "The second way"))


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def walk(gate, path, words=None, reading=None):
    return asyncio.run(g.walk_gate(None, gate, path, owner_words=words, owner_reading=reading))


def step_gate():
    return Gate(step="s1", paths={"default": Check(buyer_does="Did you click Connect in the popup?", sources=("elicit", "page", "tty"), stakes="pacing")})


def question():
    return Gate(step="which_way", question=True, owner="digital-analytics", choices=CHOICES,
                paths={"default": Check(buyer_does="Which way?", sources=("elicit", "page", "tty"), stakes="pacing", expects=("choice",))})


def secret_value(fake):
    return fake.split(": ")[-1]  # the part that must not survive anywhere


@pytest.mark.parametrize("shape", sorted(FAKES))
def test_a_key_in_the_words_is_cut_marked_and_never_stored_at_a_step_gate(home, shape):
    fake = FAKES[shape]()
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    out = walk(gate, jp, f"yes, done, and my key is {fake} thanks", "yes")
    assert out["verdict"] == "pass" and out["key_cut"] is True and g.KEY_CUT_DRAFT in out["assumption"]
    kept = g.read_journey(jp)["gate_words"]["s1"]
    assert g.KEY_CUT_MARK_DRAFT in kept and secret_value(fake) not in kept and kept.startswith("yes, done") and kept.endswith("thanks")
    assert secret_value(fake) not in open(jp, encoding="utf-8").read() and secret_value(fake) not in json.dumps(out)


@pytest.mark.parametrize("shape", sorted(FAKES))
def test_a_key_in_the_words_is_cut_at_a_question_too(home, shape):
    fake = FAKES[shape]()
    jp, gate = str(home / "j.json"), question()
    walk(gate, jp)
    out = walk(gate, jp, f"the second one. {fake}", "b")
    assert out["verdict"] == "pass" and out["key_cut"] is True and cfmcp_buyer.buyer_answer("digital-analytics", "discovery", "which_way") == "b"
    kept = g.read_journey(jp)["gate_words"]["which_way"]
    assert g.KEY_CUT_MARK_DRAFT in kept and secret_value(fake) not in kept
    assert secret_value(fake) not in open(jp, encoding="utf-8").read()


def test_words_without_a_key_are_kept_as_typed_and_say_nothing_of_keys(home):
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    out = walk(gate, jp, "yes, I clicked it: G-ABC123XYZ9 and https://example.com/a/1a2b3c4d-1111-2222-3333-444455556666", "yes")
    assert "key_cut" not in out and g.KEY_CUT_DRAFT not in out["assumption"]
    assert g.read_journey(jp)["gate_words"]["s1"].startswith("yes, I clicked it: G-ABC123XYZ9 and https://example.com/a/")


def test_a_refused_call_with_a_key_in_it_stores_and_returns_no_key(home):
    fake = FAKES["anthropic"]()
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    out = walk(gate, jp, "y" * 700 + fake, "yes")  # over the cap once the key is cut
    assert out["assumption"].startswith(g.TOO_LONG_DRAFT) and out["key_cut"] is True and fake not in json.dumps(out)
    assert not g.read_journey(jp).get("gate_words") and fake not in open(jp, encoding="utf-8").read()


def test_a_text_too_long_to_scan_is_refused_and_never_stored(home):
    fake = FAKES["aws"]()
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    out = walk(gate, jp, "y" * 5000 + fake, "yes")
    assert out["assumption"] == g.TOO_LONG_DRAFT and fake not in open(jp, encoding="utf-8").read()
