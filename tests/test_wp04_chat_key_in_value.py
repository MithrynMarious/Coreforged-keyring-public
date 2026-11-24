"""WP04 round A5: on a value question (an address, a Measurement ID, a count) the AI's reading is refused whole when the gateway's own
key list would change it, so an address never arrives partly cut. A clean address and a Measurement ID pass. Fakes built at run time."""
from __future__ import annotations

import asyncio
import json

import pytest

from coreforged_mcp import cfmcp_buyer
from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp.cfmcp_errors import _scrub
from coreforged_mcp.cfmcp_gate import Check, Gate


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def walk(gate, path, words=None, reading=None):
    return asyncio.run(g.walk_gate(None, gate, path, owner_words=words, owner_reading=reading))


def value_question(step, expects):
    return Gate(step=step, question=True, owner="digital-analytics",
                paths={"default": Check(buyer_does="What is it?", sources=("elicit", "page", "tty"), stakes="pacing", expects=(expects,))})


def stored(step):
    return cfmcp_buyer.buyer_answer("digital-analytics", "discovery", step)


def test_a_url_with_a_key_in_it_is_refused_whole_with_one_plain_line(home):
    fake = "AI" + "za" + "A" * 35
    url = f"https://example.com/report?key={fake}&page=1"
    assert _scrub(url) != url  # control: the gateway's list does change it
    jp, gate = str(home / "j.json"), value_question("site_url", "url")
    walk(gate, jp)
    out = walk(gate, jp, "it is the one I sent", url)
    assert out["verdict"] == "unclear" and out["assumption"] == g.KEY_IN_VALUE_DRAFT and out["key_in_reading"] is True
    assert out["waiting"] is False and "ask" not in out  # the AI is asked for the address without the key; the owner is not asked again
    assert stored("site_url") is None  # nothing recorded, not even a cut address
    assert fake not in json.dumps(out) and fake not in open(jp, encoding="utf-8").read()


def test_a_clean_url_passes(home):
    url = "https://example.com/shop/page?utm_source=news&ref=a1b2c3d4-1111-2222-3333-444455556666"
    assert _scrub(url) == url  # control
    jp, gate = str(home / "j.json"), value_question("site_url", "url")
    walk(gate, jp)
    out = walk(gate, jp, "that is the address", url)
    assert out["verdict"] == "pass" and "key_in_reading" not in out
    assert "example.com/shop/page" in (stored("site_url") or "")


def test_a_measurement_id_passes(home):
    assert _scrub("G-ABC123XYZ9") == "G-ABC123XYZ9"  # control
    jp, gate = str(home / "j.json"), value_question("measurement_id", "id")
    walk(gate, jp)
    out = walk(gate, jp, "it is G-ABC123XYZ9", "G-ABC123XYZ9")
    assert out["verdict"] == "pass" and "key_in_reading" not in out
    assert stored("measurement_id") == "G-ABC123XYZ9"
