"""UNBOXING-228 S-40: the KeyRing alone keeps each Activation code (criteria 1 to 3 and the leak checks).

His rulings of 2026-11-14: "So the Coreforged Menu should put the activation codes to the KeyRing", and a damaged file
keeps every product off. identity.json kept each code in plain text, where any program running as the buyer reads it.

- a claim, at the command line or in code, keeps the code on the KeyRing and writes the product, the masked email, the time
  and the capabilities to identity.json, and no code, and no result, output or log line carries the code;
- a code an older claim left in identity.json moves onto the KeyRing at the next start and leaves the file, and when the
  KeyRing can't be written the file keeps it, nothing is lost, and the next start tries again;
- every reader of the code gets it from one function, cfmcp_identity.read_codes, and no other module names the store's
  code keys or identity.json's path.

Every code here is made up (DC-1). The online check is the fixture's stand-in (guide_cli_fixtures.py).
"""
import json
import logging
import os
from pathlib import Path

import pytest

from guide_cli_fixtures import load_gateway, run

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
KEYRING, DAM = "coreforgedmcp-keyring", "digital-analytics-manager"
CODE = "7e" * 32  # made up  # pragma: allowlist secret
OTHER = "9d" * 32  # made up  # pragma: allowlist secret


@pytest.fixture
def gw(monkeypatch):
    return load_gateway(monkeypatch)  # the check answers the KeyRing for any code


def _store(gw) -> dict:
    path = gw.identity.KEYRING_SECRETS_PATH
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return gw.crypto.decrypt_store(f.read())


def _file_text(gw) -> str:
    path = gw.identity.IDENTITY_FILE
    return Path(path).read_text(encoding="utf-8") if os.path.exists(path) else ""


def _older_file(gw, codes: dict) -> None:
    """The identity.json 1.5.3 and earlier wrote: each product's entry holds its code in plain text."""
    products = {slug: {"shard": code, "email_masked": "b***@example.com", "activated_at": "2026-11-01T00:00:00Z",
                       "capabilities": ["read"]} for slug, code in codes.items()}
    os.makedirs(gw.identity.COREFORGED_DIR, exist_ok=True)
    Path(gw.identity.IDENTITY_FILE).write_text(json.dumps({"products": products}, indent=2), encoding="utf-8")


# --- criterion 1: a claim keeps the code on the KeyRing only ---------------------------------------------------------

def test_a_claim_keeps_the_code_on_the_keyring_and_the_file_holds_only_what_is_not_secret(gw, caplog):
    caplog.set_level(logging.DEBUG)
    result = gw.identity.claim(CODE)

    assert _store(gw)[f"identity-shard-{KEYRING}"] == CODE, "the KeyRing keeps the code"
    assert CODE not in _file_text(gw), "identity.json holds no code"
    entry = json.loads(_file_text(gw))["products"][KEYRING]
    assert entry == {"email_masked": "b***@example.com", "activated_at": "2026-10-11T00:00:00Z", "capabilities": []}
    assert CODE not in json.dumps(result) and "shard" not in result, "what claim hands back carries no code"
    assert CODE not in caplog.text


def test_the_command_lines_claim_keeps_the_code_off_the_file_the_output_and_the_log(gw, monkeypatch, capsys, tmp_path,
                                                                                     caplog):
    caplog.set_level(logging.DEBUG)
    empty = tmp_path / "empty"
    empty.mkdir()
    code, out, err = run(gw, monkeypatch, capsys, "claim", CODE, cwd=empty)

    assert code == 0 and out.startswith("Claimed!"), out + err
    assert CODE not in out + err + caplog.text, "no output or log line carries the code"
    assert CODE not in _file_text(gw)
    assert _store(gw)[f"identity-shard-{KEYRING}"] == CODE
    assert gw.identity.read_codes() == {KEYRING: CODE}, "and it is still the buyer's: the KeyRing gives it back"


def test_a_claim_the_keyring_cannot_keep_is_refused_whole_and_writes_no_file(gw, monkeypatch):
    def refused(*args, **kwargs):
        raise OSError("the store would not take the write")

    monkeypatch.setattr(gw.crypto, "update_store", refused)
    with pytest.raises(ValueError) as refusal:
        gw.identity.claim(CODE)

    assert CODE not in str(refusal.value)
    assert not os.path.exists(gw.identity.IDENTITY_FILE), "the code has nowhere else to live, so nothing is claimed"


# --- criterion 2: a code in identity.json moves onto the KeyRing and leaves the file ---------------------------------

def test_a_code_an_older_claim_left_in_identity_json_moves_onto_the_keyring_and_leaves_the_file(gw):
    _older_file(gw, {KEYRING: CODE, DAM: OTHER})

    moved = gw.identity.migrate_codes_to_keyring()

    assert sorted(moved["moved"]) == sorted([KEYRING, DAM]) and moved["kept"] == []
    store = _store(gw)
    assert store[f"identity-shard-{KEYRING}"] == CODE and store[f"identity-shard-{DAM}"] == OTHER
    text = _file_text(gw)
    assert CODE not in text and OTHER not in text, "the file no longer holds either code"
    products = json.loads(text)["products"]
    assert products[KEYRING]["email_masked"] == "b***@example.com" and products[KEYRING]["capabilities"] == ["read"]
    assert gw.identity.read_codes() == {KEYRING: CODE, DAM: OTHER}
    assert gw.identity.migrate_codes_to_keyring() == {"moved": [], "kept": []}, "a second start finds nothing to move"


def test_a_flat_identity_file_from_the_first_release_moves_too(gw):
    os.makedirs(gw.identity.COREFORGED_DIR, exist_ok=True)
    Path(gw.identity.IDENTITY_FILE).write_text(json.dumps(
        {"shard": CODE, "product": KEYRING, "email_masked": "b***@example.com"}), encoding="utf-8")

    gw.identity.migrate_codes_to_keyring()

    assert CODE not in _file_text(gw) and _store(gw)[f"identity-shard-{KEYRING}"] == CODE


def test_nothing_is_lost_when_the_keyring_cannot_be_written_and_the_next_start_tries_again(gw, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    _older_file(gw, {KEYRING: CODE})
    before = _file_text(gw)
    real = gw.crypto.update_store

    def refused(*args, **kwargs):
        raise OSError("the store would not take the write")

    monkeypatch.setattr(gw.crypto, "update_store", refused)
    kept = gw.identity.migrate_codes_to_keyring()

    assert kept == {"moved": [], "kept": [KEYRING]}
    assert _file_text(gw) == before, "the file is as it was: the code stays where it was"
    assert gw.identity.read_codes() == {KEYRING: CODE}, "and every reader still gets it"
    assert CODE not in caplog.text

    monkeypatch.setattr(gw.crypto, "update_store", real)
    assert gw.identity.migrate_codes_to_keyring() == {"moved": [KEYRING], "kept": []}
    assert CODE not in _file_text(gw) and _store(gw)[f"identity-shard-{KEYRING}"] == CODE


def test_the_file_is_left_alone_when_the_keyring_does_not_hold_what_was_written(gw, monkeypatch):
    _older_file(gw, {KEYRING: CODE})
    before = _file_text(gw)
    monkeypatch.setattr(gw.crypto, "update_store", lambda *args, **kwargs: {})  # said yes, kept nothing

    assert gw.identity.migrate_codes_to_keyring() == {"moved": [], "kept": [KEYRING]}
    assert _file_text(gw) == before


# --- criterion 3: one seam for every reader --------------------------------------------------------------------------

def test_every_reader_gets_the_code_from_read_codes_and_from_nothing_else(gw, monkeypatch):
    gw.identity.claim(CODE)
    calls = []
    real = gw.identity.read_codes
    monkeypatch.setattr(gw.identity, "read_codes", lambda *a, **k: calls.append(1) or real(*a, **k))

    readers = {
        "load_identity": lambda: gw.identity.load_identity(KEYRING)["shard"],
        "load_all_identities": lambda: gw.identity.load_all_identities(write_back=False)[KEYRING]["shard"],
        "claimed_records": lambda: gw.decode.claimed_records()[0][0][0],
        "load_auto_identity": lambda: gw.decode.load_auto_identity()[0],
    }
    for name, reader in readers.items():
        calls.clear()
        assert reader() == CODE, name
        assert calls, f"{name} did not read the code through read_codes"


def test_a_newer_keyring_store_leaves_only_the_code_the_file_still_holds(gw, monkeypatch):
    """The store can't be read: the seam says so, and the one reader that goes on (claimed_records) goes on with what the
    file still holds, the code that couldn't be moved."""
    _older_file(gw, {KEYRING: CODE})

    class Newer(Exception):
        needs_gateway_update = True

    monkeypatch.setattr(gw.identity, "_load_shards_from_keyring", lambda: (_ for _ in ()).throw(Newer("newer")))

    records, newer = gw.decode.claimed_records()
    assert records == [(CODE, KEYRING)] and isinstance(newer, Newer)
    with pytest.raises(Newer):
        gw.identity.read_codes()


@pytest.mark.parametrize("name", ["cfmcp_guidebook_decode.py", "cfmcp_kit_signature.py", "cfmcp_kit_guides.py",
                                  "cfmcp_product_install.py", "cfmcp_meter.py", "cfmcp_gateway.py", "cfmcp_cli.py",
                                  "cfmcp_welcome_page.py", "cfmcp_product_pipeline.py", "cfmcp_setup_wizard.py"])
def test_no_module_but_the_identity_one_names_the_stores_code_keys_or_identity_jsons_path(name):
    text = (PACKAGE / name).read_text(encoding="utf-8")
    assert "identity-shard" not in text and "IDENTITY_FILE" not in text, name
