"""WP04 round A5: the owner's words lose Unicode format characters (category Cf) at intake: a zero-width space cannot hide the question's own
text from the echo guard, and a bidi override never reaches the proof."""
from __future__ import annotations

import asyncio
import unicodedata

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, Gate

ZERO_WIDTH = "​"
RLO = "‮"
FORMATS = ["​", "‌", "‍", "‎", "‏", "‪", "‫", "‬", "‭", "‮", "⁦", "⁧",
           "⁨", "⁩", "﻿", "­", "؜", "⁠"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def walk(gate, path, words=None, reading=None):
    return asyncio.run(g.walk_gate(None, gate, path, owner_words=words, owner_reading=reading))


def step_gate():
    return Gate(step="s1", paths={"default": Check(buyer_does="Did you click Connect in the popup?", sources=("elicit", "page", "tty"), stakes="pacing")})


def test_every_format_character_is_one_the_cleaner_drops():
    assert all(unicodedata.category(ch) == "Cf" for ch in FORMATS)  # control: these are the category the cleaner names
    for ch in FORMATS:
        assert g._clean_words(f"ye{ch}s, d{ch}one") == "yes, done", hex(ord(ch))


def test_what_is_not_a_format_character_stays_as_typed():
    text = "café 日本語 \U0001f44d  two  spaces, 'quotes' and <angles>"
    assert g._clean_words(text) == text


def test_the_questions_own_text_with_a_zero_width_space_inside_is_still_an_echo(home):
    jp, gate = str(home / "j.json"), step_gate()
    asked = walk(gate, jp)["ask"]
    spoiled = asked[:25] + ZERO_WIDTH + asked[25:]
    assert spoiled != asked and ZERO_WIDTH in spoiled
    assert walk(gate, jp, spoiled, "yes")["assumption"] == g.ECHO_DRAFT  # the guard sees the ask once the character is gone
    assert not g.read_journey(jp).get("gate_verdicts")
    sprinkled = ZERO_WIDTH.join(asked)  # one between every two characters
    assert walk(gate, jp, sprinkled, "yes")["assumption"] in (g.ECHO_DRAFT, g.TOO_LONG_DRAFT)


def test_a_bidi_override_never_reaches_the_proof(home):
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    out = walk(gate, jp, f"yes{RLO} eno si siht⁦ {ZERO_WIDTH}‪ done", "yes")
    assert out["verdict"] == "pass"
    kept = g.read_journey(jp)["gate_words"]["s1"]
    assert not any(unicodedata.category(ch) == "Cf" for ch in kept), repr(kept)
    raw = open(jp, encoding="utf-8").read()
    for escaped in ("\\u202e", "\\u2066", "\\u200b", "\\u202a"):
        assert escaped not in raw, escaped  # not even as a JSON escape
    assert kept.startswith("yes eno si siht") and kept.endswith("done")
