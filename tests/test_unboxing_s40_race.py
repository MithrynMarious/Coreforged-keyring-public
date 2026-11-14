"""UNBOXING-228 S-40 run 2: a claim that lands while the move of an older file's code is under way is kept.

migrate_codes_to_keyring reads identity.json, takes the codes out and swaps the file in. A claim that wrote its own entry
between that read and that swap was lost, since the swap put back the file as the move had read it. Both now hold the same
lock (the one cfmcp_docked keeps beside docked.json, beside identity.json) from their read to their swap, so the claim waits
for the swap and then reads the file as it is.

The claim lands from a thread of its own, started from inside the move's swap: the old code lets it run to its end, and the
new code makes it wait, which the test gives a second and a half to show. Every code is made up (DC-1).
"""
import json
import os
import threading
from pathlib import Path

import pytest

from guide_cli_fixtures import load_gateway

KEYRING, DAM = "coreforgedmcp-keyring", "digital-analytics-manager"
CODE = "7e" * 32  # made up  # pragma: allowlist secret
OTHER = "9d" * 32  # made up  # pragma: allowlist secret


def _older_file(gw, code):
    entry = {"shard": code, "email_masked": "b***@example.com", "activated_at": "t", "capabilities": []}
    os.makedirs(gw.identity.COREFORGED_DIR, exist_ok=True)
    Path(gw.identity.IDENTITY_FILE).write_text(json.dumps({"products": {KEYRING: entry}}), encoding="utf-8")


def test_a_claim_that_lands_between_the_moves_read_and_its_swap_is_kept(monkeypatch):
    gw = load_gateway(monkeypatch)
    _older_file(gw, CODE)
    real_swap = gw.identity._write_identity_file
    landing = {}

    def swap_after_a_claim_lands(data):
        if "thread" not in landing:  # the move's own swap, the first: a claim of a second product lands just before it
            monkeypatch.setattr(gw.identity, "verify_shard", lambda shard, timeout=15.0: {
                "product": DAM, "email_masked": "d***@example.com", "activated_at": "t", "capabilities": ["read"]})
            landing["thread"] = threading.Thread(target=lambda: landing.update(claimed=gw.identity.claim(OTHER)))
            landing["thread"].start()
            landing["thread"].join(timeout=1.5)  # the old code finishes here; the new waits for the lock the move holds
        real_swap(data)

    monkeypatch.setattr(gw.identity, "_write_identity_file", swap_after_a_claim_lands)
    moved = gw.identity.migrate_codes_to_keyring()
    landing["thread"].join(timeout=20)
    assert not landing["thread"].is_alive(), "the claim finished once the move let go"

    assert moved == {"moved": [KEYRING], "kept": []}
    products = json.loads(Path(gw.identity.IDENTITY_FILE).read_text(encoding="utf-8"))["products"]
    assert sorted(products) == sorted([KEYRING, DAM]), "the claim that landed is in the file"
    assert products[DAM]["email_masked"] == "d***@example.com"
    assert all("shard" not in entry for entry in products.values()), "and the file holds no code"
    assert gw.identity.read_codes() == {KEYRING: CODE, DAM: OTHER}


def test_two_claims_at_once_both_stay_in_the_file(monkeypatch):
    gw = load_gateway(monkeypatch)
    answers = {CODE: KEYRING, OTHER: DAM}
    monkeypatch.setattr(gw.identity, "verify_shard", lambda shard, timeout=15.0: {
        "product": answers[shard], "email_masked": "x***@example.com", "activated_at": "t", "capabilities": []})
    real_store = gw.identity._store_shard_on_keyring
    meeting = threading.Barrier(2, timeout=1.5)

    def store_when_both_have_read(shard, product):
        try:
            meeting.wait()  # each claim has read the file before either has written it
        except threading.BrokenBarrierError:
            pass  # the new code lets only one claim read at a time, so the second never arrives
        real_store(shard, product)

    monkeypatch.setattr(gw.identity, "_store_shard_on_keyring", store_when_both_have_read)
    threads = [threading.Thread(target=gw.identity.claim, args=(code,)) for code in (CODE, OTHER)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    products = json.loads(Path(gw.identity.IDENTITY_FILE).read_text(encoding="utf-8"))["products"]
    assert sorted(products) == sorted([KEYRING, DAM]), "neither claim was lost to the other"
