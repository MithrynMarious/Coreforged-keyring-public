"""WP04 round A7b: the owner's bare "yes", quoted as "yes", is their own clear words, so it consents in the chat (round A7 refused it
as only the reading's id, and the AI may not ask again). And a quote is whole words of the owner's words: "y" from "yes" is no
consent. The rest of round A7's rule stands: the quote is not empty and not the question's own text, and a no needs none."""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, ExactOnly, Gate

BROWSER = (("yes", ExactOnly("You may use my browser")), ("no", "I'll do them myself"))
ASK = ("Some steps happen on Google's websites. May I use a web browser to click through them with you, the one built into your AI "
       "app or your own? Or would you rather do them yourself while I guide you?")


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


@pytest.mark.parametrize("typed", ["yes", "Yes.", "YES!", "  yes  ", "yes please", "Yes, go ahead"])
def test_an_owners_bare_yes_quoted_as_itself_consents(home, typed):
    jp, gate = asked(home)
    quote = {"yes please": "yes", "Yes, go ahead": "Yes"}.get(typed, typed.strip())
    out = walk(gate, jp, typed, "yes", quote)
    assert out["verdict"] == "pass" and out["source"] == "chat", typed
    assert g.read_journey(jp)["gate_quotes"]["browser_use"] == quote
    assert cfmcp_buyer.buyer_answer("digital-analytics", "discovery", "browser_use") == "yes"


@pytest.mark.parametrize("quote", ["y", "ye", "es", "e", "yes p", "ase"])
def test_a_piece_of_a_word_is_no_quote(home, quote):
    jp, gate = asked(home)
    out = walk(gate, jp, "yes please", "yes", quote)
    assert out["assumption"] == g.CONSENT_QUOTE_DRAFT and out["consent_quote_needed"] is True, quote
    assert nothing_recorded(jp)


def test_y_from_yes_is_refused_and_so_is_yes_from_yesterday(home):
    jp, gate = asked(home)
    assert walk(gate, jp, "yes", "yes", "y")["assumption"] == g.CONSENT_QUOTE_DRAFT
    assert walk(gate, jp, "yesterday I said fine", "yes", "yes")["assumption"] == g.CONSENT_QUOTE_DRAFT
    assert nothing_recorded(jp)


def test_an_apostrophe_joins_a_word(home):
    jp, gate = asked(home)
    for quote in ("t", "don", "'t", "n't"):
        assert walk(gate, jp, "I don't mind at all", "yes", quote)["assumption"] == g.CONSENT_QUOTE_DRAFT, quote
    assert nothing_recorded(jp)
    out = walk(gate, jp, "I don't mind at all", "yes", "don't mind")
    assert out["verdict"] == "pass" and g.read_journey(jp)["gate_quotes"]["browser_use"] == "don't mind"


def test_whole_words_inside_a_longer_reply_consent(home):
    jp, gate = asked(home)
    out = walk(gate, jp, "Sure, you may use my browser for the Google steps", "yes", "use my browser")
    assert out["verdict"] == "pass" and g.read_journey(jp)["gate_quotes"]["browser_use"] == "use my browser"


def test_the_rest_of_the_rule_stands(home):
    jp, gate = asked(home)
    for quote in ("", "   ", None):  # an empty quote is no quote, even beside a bare yes
        assert walk(gate, jp, "yes", "yes", quote)["assumption"] == g.CONSENT_QUOTE_DRAFT
    assert walk(gate, jp, "yes", "yes", "yes I agree")["assumption"] == g.CONSENT_QUOTE_DRAFT  # not in the words
    run = "May I use a web browser to click through them with you"  # a run of the question's own words
    assert walk(gate, jp, f"ok, {run}, that is fine", "yes", run)["assumption"] == g.CONSENT_QUOTE_DRAFT
    assert nothing_recorded(jp)
    assert walk(gate, jp, "No thanks", "no")["verdict"] == "pass"  # a no needs no quote


@pytest.mark.parametrize("quote,words,expected", [
    ("yes", "yes", True), ("yes", "yes, please", True), ("yes", "Oh yes!", True), ("y", "yes", False), ("yes", "yesterday", False),
    ("es", "yes", False), ("t", "don't", False), ("don't", "I don't mind", True), ("don", "don't", False),
    ("you may", "yes, you may", True), ("ou may", "you may", False), ("1) You may use my browser", "1) You may use my browser", True),
    ("a.b", "a.b", True), ("a.b", "axb", False),  # a quote with a regex character is taken literally
])
def test_the_whole_words_check(quote, words, expected):
    assert g._whole_words_in(quote, words) is expected
