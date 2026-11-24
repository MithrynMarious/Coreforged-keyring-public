"""WP04 round A8b: the gateway's own key-cut mark can't consent. Where a key was cut out of the owner's words the mark stands, and a
quote of the mark, of the key it replaced, or of any part of it is no consenting words. And a consent yes's read-back shows the
owner's whole words beside the quote, so a misread such as "no thanks" quoted as "thanks" is plain at once."""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, ExactOnly, Gate

BROWSER = (("yes", ExactOnly("You may use my browser")), ("no", "I'll do them myself"))
ASK = ("Some steps happen on Google's websites. May I use a web browser to click through them with you, the one built into your AI "
       "app or your own? Or would you rather do them yourself while I guide you?")
MARK = g.KEY_CUT_MARK_DRAFT
KEY = "sk-" + "ant-" + "x" * 30  # a key shape, built here so no key sits in the source


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def walk(gate, path, words=None, reading=None, quote=None):
    return asyncio.run(g.walk_gate(None, gate, path, owner_words=words, owner_reading=reading, consent_quote=quote))


def asked(home):
    jp = str(home / "j.json")
    gate = Gate(step="browser_use", question=True, owner="digital-analytics", choices=BROWSER,
                paths={"default": Check(buyer_does=ASK, sources=("elicit", "page", "tty"), stakes="pacing", expects=("choice",), remembered=True)})
    walk(gate, jp)  # the gateway asks first: the owner's words are taken only against a question it asked
    return jp, gate


def nothing_recorded(jp):
    state = g.read_journey(jp)
    return (not any(key in state for key in ("gate_words", "gate_quotes", "gate_readings"))
            and cfmcp_buyer.buyer_answer("digital-analytics", "discovery", "browser_use") is None)


@pytest.mark.parametrize("quote", [MARK, KEY, "yes " + MARK, MARK + " thanks", "yes " + MARK + " thanks",
                                   "a key was here", "key was here; it was not", "[a key was here"])
def test_a_quote_that_touches_the_mark_or_sits_inside_it_is_refused(home, quote):
    jp, gate = asked(home)
    out = walk(gate, jp, "yes " + KEY + " thanks", "yes", quote)
    assert out["consent_quote_needed"] is True and g.CONSENT_QUOTE_DRAFT in out["assumption"], quote
    assert out["key_cut"] is True and KEY not in repr(out)
    assert nothing_recorded(jp)


@pytest.mark.parametrize("quote", [KEY, MARK, "key", "a key was here"])
def test_a_key_that_is_the_whole_of_the_words_cannot_consent(home, quote):
    jp, gate = asked(home)
    out = walk(gate, jp, KEY, "yes", quote)
    assert out["consent_quote_needed"] is True and out["key_cut"] is True
    assert nothing_recorded(jp)


@pytest.mark.parametrize("quote", ["yes", "thanks"])
def test_words_next_to_a_mark_still_consent(home, quote):
    jp, gate = asked(home)
    out = walk(gate, jp, "yes " + KEY + " thanks", "yes", quote)
    assert out["verdict"] == "pass" and out["key_cut"] is True
    state = g.read_journey(jp)
    assert state["gate_quotes"]["browser_use"] == quote and KEY not in repr(state)


def test_a_consent_yes_reads_back_the_whole_words_beside_the_quote(home):
    jp, gate = asked(home)
    out = walk(gate, jp, "no thanks", "yes", "thanks")  # a misreading the gateway can't tell from consent: the read-back shows it
    assert out["verdict"] == "pass"
    assert out["read_back"] == g.CONSENT_READ_BACK_DRAFT.format(words="no thanks", reading="yes", quote="thanks")
    assert "You said 'no thanks'; I read it as yes, quoting 'thanks'" in out["read_back"]


def test_a_plain_yes_reads_back_its_words_and_quote_too(home):
    jp, gate = asked(home)
    out = walk(gate, jp, "Yes, go ahead", "yes", "Yes")
    assert out["verdict"] == "pass" and "You said 'Yes, go ahead'; I read it as yes, quoting 'Yes'" in out["read_back"]


def test_the_read_back_shows_the_mark_and_never_the_key(home):
    jp, gate = asked(home)
    out = walk(gate, jp, "yes " + KEY + " thanks", "yes", "yes")
    assert out["verdict"] == "pass" and MARK in out["read_back"] and KEY not in out["read_back"]


def test_a_no_keeps_the_plain_read_back(home):
    jp, gate = asked(home)
    out = walk(gate, jp, "I'll do them myself", "no")
    assert out["source"] == "chat" and out["read_back"] == g.READ_BACK_DRAFT


def test_a_question_with_no_consent_choice_keeps_the_plain_read_back(home):
    jp = str(home / "j2.json")
    gate = Gate(step="more_info", question=True, owner="digital-analytics", choices=(("yes", "Yes"), ("no", "No")),
                paths={"default": Check(buyer_does="Is there anything more?", sources=("elicit", "page", "tty"), stakes="pacing",
                                        expects=("choice",), remembered=True)})
    walk(gate, jp)
    out = walk(gate, jp, "yes please", "yes")
    assert out["verdict"] == "pass" and out["read_back"] == g.READ_BACK_DRAFT
