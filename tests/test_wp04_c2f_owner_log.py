"""WP04 round C2f, item 1: the owner's tamper-evident log (his call-files "b": tracking that it happened matters more than prevention).

Every consequential answer and every refused attempt adds an entry. Each carries its number, the hash of the line before it, and an HMAC
under a key in the KeyRing's keystore, which also keeps the newest entry's number and hash, so a later edit, deletion, reordering, deleted
tail or full rewrite by something without the key shows. The check names the first broken entry or says the log is whole. With no keystore
the log is a plain chain and says it isn't anchored, which is what it can't catch. The keystore is stood in for by a dict here.
"""
from __future__ import annotations

import asyncio
import hashlib
import json

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as wp


class Keystore:
    def __init__(self):
        self.held = {}

    def get(self, name):
        return self.held.get(name)

    def set(self, name, value):
        self.held[name] = value


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    kept = Keystore()
    monkeypatch.setattr(g, "_log_store", lambda: kept)
    for clear in (g.clear_spend, g.clear_spend_grants):
        clear()
    yield kept
    for clear in (g.clear_spend, g.clear_spend_grants):
        clear()


def lines():
    with open(g.owner_log_path(), encoding="utf-8") as f:
        return f.read().splitlines()


def write(rows):
    with open(g.owner_log_path(), "w", encoding="utf-8") as f:
        f.write("".join(row + "\n" for row in rows))


def three():
    for n in range(3):
        assert g.log_owner_event(f"event {n + 1}", "answered", "the menu page")


def test_three_entries_chain_and_the_check_says_whole(store):
    three()
    assert g.check_owner_log() == {"whole": True, "entries": 3, "anchored": True}
    assert g.owner_log_line() == "Your CoreForged log is whole: 3 entries, each checked."
    rows = [json.loads(row) for row in lines()]
    assert [r["n"] for r in rows] == [1, 2, 3] and rows[0]["prev"] == "0" * 64 and all(r["mac"] for r in rows)
    assert rows[1]["prev"] == hashlib.sha256(lines()[0].encode("utf-8")).hexdigest()


@pytest.mark.parametrize("change, first, why", [
    ("edit", 2, "mac"), ("delete", 2, "order"), ("reorder", 2, "order"), ("tail", 3, "missing")])
def test_a_later_change_shows_at_the_first_broken_entry(store, change, first, why):
    three()
    rows = lines()
    if change == "edit":
        rows[1] = rows[1].replace("event 2", "event X")
    elif change == "delete":
        del rows[1]
    elif change == "reorder":
        rows[1], rows[2] = rows[2], rows[1]
    else:
        del rows[2]
    write(rows)
    result = g.check_owner_log()
    assert (result["whole"], result["first_broken"], result["why"]) == (False, first, why)
    assert g.owner_log_line(result).startswith(f"Your CoreForged log is broken at entry {first}:")


def test_a_full_rewrite_without_the_key_shows(store):
    three()
    forged, prev = [], "0" * 64
    for n in range(1, 4):  # a clean chain, rebuilt by something that can write the file but hasn't the keystore's key
        row = json.dumps({"n": n, "at": "2026-11-19T00:00:00+00:00", "event": "nothing happened", "outcome": "answered", "detail": "",
                          "prev": prev, "anchored": True, "mac": "0" * 64}, sort_keys=True)
        forged.append(row)
        prev = hashlib.sha256(row.encode("utf-8")).hexdigest()
    write(forged)
    assert g.check_owner_log()["first_broken"] == 1 and g.check_owner_log()["why"] == "mac"


def test_with_no_keystore_the_log_says_it_is_not_anchored(store, monkeypatch):
    monkeypatch.setattr(g, "_log_store", lambda: None)
    three()
    result = g.check_owner_log()
    assert result == {"whole": True, "entries": 3, "anchored": False} and "no keystore to anchor it" in g.owner_log_line(result)


def test_the_owners_answers_and_the_refused_attempts_are_logged(store, monkeypatch):
    async def no_form(ctx, check):
        return None

    monkeypatch.setattr(g, "_try_elicit", no_form)
    plan = hashlib.sha256(b"plan").hexdigest()
    asyncio.run(g.ask_to_spend(None, "/clients/one/website", 0.36, plan, what="3 questions", requests=3))
    card = g.ask_id(g.pending_spend())
    assert wp._gate_answer({"gate": g.SPEND_GATE, "answer": "yes", "name": card}, owner_screen=True)[1]["verdict"] == "pass"
    wp._gate_answer({"gate": g.SPEND_GATE, "answer": "yes", "name": card}, owner_screen=True)  # a replay
    grant = g.SpendGrant("/clients/one/website", plan, 3)
    assert grant.take(1, "r1") == "charged" and grant.take(1, "r1") == "repeat"
    rows = [json.loads(row) for row in lines()]
    assert [(r["event"], r["outcome"]) for r in rows] == [
        ("spend yes", "answered"), ("a replay of an answer already given", "refused"), ("a request already sent under this yes", "refused")]
    assert rows[0]["detail"] == "the menu page" and g.check_owner_log()["whole"] is True


def test_a_log_that_cant_be_written_never_holds_up_the_answer(store, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "owner_log_path", lambda: str(tmp_path))  # a folder, which can't be appended to
    assert g.log_owner_event("spend yes", "answered") is False
    assert g.SpendGrant("s", "p", 1).take(1, "r") == "charged"
