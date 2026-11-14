"""UNBOXING-228 S-40 run 3, from CipherWard's check of run 2 (E-1707): Claude's claim can't undo the buyer's unclaim, and the
busy lines say what is true.

claim_held_code read the code outside the lock, asked the licence service (up to 15 s), and wrote the entry back under the
lock without looking again. A buyer's unclaim during that call was undone: the product stayed claimed with no code, and
docked at the next start. Now the lock is taken after the call, the KeyRing is read again under it, and the entry is written
only while the same code is still held. A code that has gone is no_activation_code; a code that has become another is busy,
since the buyer is changing their codes just now.

The identity.json lock is also held by a claim, an unclaim and the move of a code, so the DRAFT lines that said "another
claim" said less than was true. Every code here is made up (DC-1).
"""
import json
import os
import threading
from pathlib import Path

import pytest

from test_unboxing_s40_keyring_codes import CODE, DAM, KEYRING, OTHER, _older_file, gw  # noqa: F401

NEWER = "5c" * 32  # made up  # pragma: allowlist secret
ANSWER = {"product": DAM, "email_masked": "x***@example.com", "activated_at": "2026-11-14T00:00:00Z",
          "capabilities": ["read"]}


def _entry(gw) -> dict:
    return json.loads(Path(gw.identity.IDENTITY_FILE).read_text(encoding="utf-8"))["products"]


def test_an_unclaim_while_claudes_claim_is_checked_is_not_undone(gw, monkeypatch):
    ident = gw.identity
    _older_file(gw, {DAM: OTHER})
    assert ident.migrate_codes_to_keyring() == {"moved": [DAM], "kept": []}  # the code on the KeyRing, the entry without it

    def verify_while_the_buyer_unclaims(shard, timeout=15.0):
        assert ident.unclaim(DAM) is True  # the buyer removes the product while the licence service answers Claude
        return ANSWER

    monkeypatch.setattr(ident, "verify_shard", verify_while_the_buyer_unclaims)

    said = ident.claim_held_code([DAM])

    assert said == {"code": "no_activation_code"}, "the code the call was about is gone, so nothing is claimed"
    assert ident.read_codes() == {} and ident.load_all_identities(write_back=False) == {}
    assert _entry(gw) == {}, "and no entry was written back for a product the buyer removed"


def test_a_code_the_buyer_replaced_while_claudes_claim_is_checked_is_busy_and_writes_nothing(gw, monkeypatch):
    ident = gw.identity
    _older_file(gw, {DAM: OTHER})
    ident.migrate_codes_to_keyring()

    def verify_while_the_buyer_claims_again(shard, timeout=15.0):
        ident._store_shard_on_keyring(NEWER, DAM)  # the buyer's own claim, stored as claim stores it: the code is another
        return ANSWER

    monkeypatch.setattr(ident, "verify_shard", verify_while_the_buyer_claims_again)

    said = ident.claim_held_code([DAM])

    assert said == {"code": "busy"}, "what was checked is no longer what the KeyRing holds"
    assert ident.read_codes() == {DAM: NEWER}
    assert _entry(gw)[DAM]["email_masked"] == "b***@example.com", "the entry is the one the buyer's claim left"


def test_a_claim_nobody_interrupts_still_records_the_entry_with_no_code(gw, monkeypatch):
    ident = gw.identity
    _older_file(gw, {DAM: OTHER})
    ident.migrate_codes_to_keyring()
    monkeypatch.setattr(ident, "verify_shard", lambda shard, timeout=15.0: ANSWER)

    said = ident.claim_held_code([DAM])

    assert said["code"] is None and said["email_masked"] == "x***@example.com"
    assert _entry(gw)[DAM]["email_masked"] == "x***@example.com" and "shard" not in _entry(gw)[DAM]
    assert ident.read_codes() == {DAM: OTHER}


def test_the_busy_lines_name_what_holds_the_lock_and_say_no_more_than_is_true(gw, monkeypatch):
    ident = gw.identity
    monkeypatch.setattr(ident, "_CLAIM_WAIT", 0.2)
    os.makedirs(ident.COREFORGED_DIR, exist_ok=True)
    holding, release = threading.Event(), threading.Event()

    def hold_the_lock():  # as a move of a code, or a claim, or an unclaim holds it
        with ident._identity_locked(5.0, create=True):
            holding.set()
            release.wait(10)

    holder = threading.Thread(target=hold_the_lock)
    holder.start()
    assert holding.wait(5)
    try:
        with pytest.raises(ValueError) as claim_busy:
            ident.claim(CODE)
        with pytest.raises(ValueError) as unclaim_busy:
            ident.unclaim(KEYRING)
    finally:
        release.set()
        holder.join(10)
    for words in (str(claim_busy.value), str(unclaim_busy.value)):
        assert "unclaim" in words and "move of a code" in words and "claim" in words, words
        assert "corporate@coreforged.com" in words and "Activation code" in words and "shard" not in words.lower(), words
    assert "nothing was claimed" in str(claim_busy.value) and "nothing was removed" in str(unclaim_busy.value)
    assert not str(claim_busy.value).startswith("Another claim of an Activation code is still running")
