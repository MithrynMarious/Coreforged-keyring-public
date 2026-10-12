"""claim and unclaim refuse a store the KeyRing's writer refuses under its lock, in their own words, never with a traceback
(LAUNCHTRAIN-266 S-08, bullet S08d item 8).

claim and unclaim read the store once before they write, and refuse one they can't use: "KeyRing store at <path> cannot
be used: ..." for a newer KeyRing's store, "... could not be read (...)" for anything else, then "Refusing to touch it"
(claim) or "Refusing to modify it" (unclaim) "-- nothing was changed.". The write is update_store, which reads the store
again under its lock and raises StoreDecryptError (StoreVersionError for a newer KeyRing's) when the store changed into
one it can't use in between. claim and unclaim caught only OSError there, and the commands only ValueError, so the buyer
got a traceback. With the merge's UTF-8 guard that included a store that stopped being text, which before the guard
ended in "Claim failed: ..." and exit 1. They now give the refusal their own read gives, in the same words.

Each case runs `coreforged-mcp claim` or `unclaim` through main() under the test's scratch HOME (guide_cli_fixtures.py):
the store is healthy when the command reads it and changes in the window before the writer's read, as a store saved as
UTF-16 (what Notepad's "Unicode" does), one a newer KeyRing wrote, or one that no longer decrypts. Values are made up.
"""
import json
from pathlib import Path

import pytest

from guide_cli_fixtures import SHARD, load_gateway, run

UNREADABLE_CLAIM = (". Refusing to touch it -- nothing was changed. Run 'coreforged-mcp health' to check the store, or "
                    "back it up and remove it to start fresh.\n")
NEWER = ("cannot be used: a newer KeyRing wrote this store (store format 2; this one reads up to store format 1), so it "
         "was left as it is. Update the gateway (pipx upgrade coreforged-mcp), then try again. ")
CAUSE = {"not text": "store is not valid text: ", "undecryptable": "store could not be decrypted with the current master key"}
HOW = ["not text", "newer", "undecryptable"]


@pytest.fixture
def gateway(monkeypatch):
    return load_gateway(monkeypatch)


def _store(gateway) -> Path:
    return Path(gateway.identity.KEYRING_SECRETS_PATH)


def _changed(raw: bytes, how: str) -> bytes:
    if how == "not text":
        return raw.decode("utf-8").encode("utf-16")
    envelope = json.loads(raw)
    if how == "newer":
        envelope["v"] = 2
    else:
        envelope["data"] = envelope["data"][:-8] + "AAAAAAAA"  # the token no longer opens with the master key
    return json.dumps(envelope).encode("utf-8")


def _changes_before_the_writer_reads(gateway, monkeypatch, how) -> list:
    """The store changes after the command's own read and before update_store's read under its lock."""
    real, written = gateway.crypto.update_store, []

    def changes(path, changes=None, remove=(), **kw):
        written.append(_changed(Path(path).read_bytes(), how))
        Path(path).write_bytes(written[-1])
        return real(path, changes, remove, **kw)

    monkeypatch.setattr(gateway.crypto, "update_store", changes)
    return written


def _assert_refused(gateway, err, written, command):
    store = _store(gateway)
    assert "Traceback" not in err
    assert err.startswith(f"{command} failed: KeyRing store at {store} ")
    assert len(written) == 1 and store.read_bytes() == written[0], "the store is left byte for byte as it was"
    assert not list(store.parent.glob("*.tmp"))
    return err[len(f"{command} failed: KeyRing store at {store} "):]


@pytest.mark.parametrize("how", HOW)
def test_claim_refuses_a_store_the_writer_refuses_with_the_words_of_its_own_read(
        gateway, monkeypatch, capsys, tmp_path, how):
    gateway.crypto.update_store(str(_store(gateway)), {"alpha": "UP265-S08D-MADE-UP-ALPHA"})
    written = _changes_before_the_writer_reads(gateway, monkeypatch, how)
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(tmp_path))
    assert code == 1 and out == ""
    said = _assert_refused(gateway, err, written, "Claim")
    if how == "newer":
        assert said == NEWER + "Refusing to touch it -- nothing was changed.\n"
    else:
        assert said.startswith("could not be read (" + CAUSE[how]) and said.endswith(UNREADABLE_CLAIM)
    assert not Path(gateway.identity.IDENTITY_FILE).exists(), "no identity.json says claimed"


@pytest.mark.parametrize("how", HOW)
def test_unclaim_refuses_a_store_the_writer_refuses_with_the_words_of_its_own_read(
        gateway, monkeypatch, capsys, tmp_path, how):
    assert run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(tmp_path))[0] == 0
    identity_before = Path(gateway.identity.IDENTITY_FILE).read_bytes()
    written = _changes_before_the_writer_reads(gateway, monkeypatch, how)
    code, out, err = run(gateway, monkeypatch, capsys, "unclaim")
    assert code == 1 and out == ""
    said = _assert_refused(gateway, err, written, "Unclaim")
    if how == "newer":
        assert said == NEWER + "Refusing to modify it -- nothing was changed.\n"
    else:
        assert said.startswith("could not be read (" + CAUSE[how])
        assert said.endswith(". Refusing to modify it -- nothing was changed.\n")
    assert Path(gateway.identity.IDENTITY_FILE).read_bytes() == identity_before, "identity.json is as it was"


def test_claim_says_the_same_whether_its_own_read_or_the_writers_finds_a_newer_keyrings_store(
        gateway, monkeypatch, capsys, tmp_path):
    store = _store(gateway)
    gateway.crypto.update_store(str(store), {"alpha": "UP265-S08D-MADE-UP-ALPHA"})
    healthy = store.read_bytes()
    store.write_bytes(_changed(healthy, "newer"))
    own_read = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(tmp_path))
    store.write_bytes(healthy)
    _changes_before_the_writer_reads(gateway, monkeypatch, "newer")
    writers_read = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(tmp_path))
    assert own_read[0] == writers_read[0] == 1
    assert own_read[2] == writers_read[2]
