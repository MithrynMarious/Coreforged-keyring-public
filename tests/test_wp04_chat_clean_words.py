"""WP04 round A3: the owner's words are cleaned once at intake. Control characters and ANSI escape sequences never reach the journey,
a log or a page; the words are kept otherwise as typed, under the cap."""
from __future__ import annotations

import asyncio

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_gate import Check, Gate

HOSTILE = ("yes\x1b[2J\x1b[31m red\x1b[0m \x1b]0;owned title\x07 next\r\nline\ttab\x00nul\x1b\x7f sep \x9b31m c1\x08\x0b!")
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


def is_clean(text):
    return not any(ord(c) < 32 or 0x7F <= ord(c) <= 0x9F or c in "  " for c in text)


def test_the_cleaner_strips_escapes_and_controls_and_keeps_the_rest():
    assert g._clean_words("yes\x1b[31m!\x1b[0m\nplease") == "yes! please"
    assert g._clean_words("line one\r\nline two\tend") == "line one line two end"
    assert g._clean_words("ok\x07\x00bell") == "okbell"
    assert g._clean_words("\x1b]0;a title\x07visible") == "visible"
    assert g._clean_words("café 日本語  two  spaces, 'quotes' and <angles> stay") == "café 日本語  two  spaces, 'quotes' and <angles> stay"
    assert g._clean_words(None) == "" and g._clean_words(5) == ""
    cleaned = g._clean_words(HOSTILE)
    assert is_clean(cleaned) and "[31m" not in cleaned and "[2J" not in cleaned and "owned title" not in cleaned
    assert all(word in cleaned for word in ("yes", "red", "next", "line", "tab", "nul", "sep", "c1"))


def test_a_hostile_string_is_stored_clean_for_a_step_gate(home):
    jp, gate = str(home / "j.json"), step_gate()
    walk(gate, jp)
    out = walk(gate, jp, HOSTILE, "yes")
    assert out["verdict"] == "pass" and is_clean(out["assumption"])
    kept = g.read_journey(jp)["gate_words"]["s1"]
    assert kept == g._clean_words(HOSTILE) and is_clean(kept)
    raw = open(jp, encoding="utf-8").read()
    for escaped in ("\\u001b", "\\u2028", "\\u0000", "\\u009b", "\\r", "\\t"):
        assert escaped not in raw, escaped  # none of it reached the file, not even as a JSON escape


def test_a_hostile_string_is_stored_clean_for_a_question(home):
    jp, gate = str(home / "j.json"), question()
    walk(gate, jp)
    assert walk(gate, jp, HOSTILE, "b")["verdict"] == "pass"
    kept = g.read_journey(jp)["gate_words"]["which_way"]
    assert kept == g._clean_words(HOSTILE) and is_clean(kept)


def test_the_echo_guard_and_the_cap_work_on_the_cleaned_words(home):
    jp, gate = str(home / "j.json"), step_gate()
    asked = walk(gate, jp)["ask"]
    assert walk(gate, jp, "\x1b[1m" + asked + "\x1b[0m\r\n", "yes")["assumption"] == g.ECHO_DRAFT  # dressed up, still the ask
    padded = "y" * 590 + "\x1b[31m" * 30  # over the cap as typed, under it once cleaned
    assert len(padded) > 600 and walk(gate, jp, padded, "yes")["verdict"] == "pass"
    jp2 = str(home / "j2.json")
    walk(gate, jp2)
    assert walk(gate, jp2, "y" * 700, "yes")["assumption"] == g.TOO_LONG_DRAFT
