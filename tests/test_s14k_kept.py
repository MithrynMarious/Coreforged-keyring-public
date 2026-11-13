"""The standing yes's write path reads its file once (S-14k item 4): `_kept` checks the signature on the very bytes it
parsed, as the read does since S-14j, so a planted file swapped in around a write's parse is never signed into the
file. And a file a newer gateway wrote is never written over, signed or not.

Safety: the homes, signing key, terminal and ledger are test_s14i_standing_hold's stand-ins (its fresh fixture): a
temp home, a test key that exists only in the test and is never shown, and no keystore read or written.
"""
import json
import os
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_docked as docked
from test_s14i_standing_hold import OTHER, PRODUCT, _standing, fresh  # noqa: F401  (fresh is a fixture)

THIRD = sorted({p for p in docked._products()[0]} - {PRODUCT, OTHER})[0]


def test_a_file_swapped_in_around_a_writes_parse_is_never_signed_into_the_file(fresh, monkeypatch):
    fresh.adopt_if_fresh()
    docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    signed = _standing().read_bytes()
    doc = json.loads(signed.decode("utf-8"))
    doc["products"][OTHER] = dict(doc["products"][PRODUCT])
    planted, real, calls = json.dumps(doc).encode("utf-8"), docked._load_file, []

    def swapped_once(path, *args, **kwargs):  # a writer swaps a planted file in for the write's first parse only
        if os.path.basename(path) != docked.STANDING_FILE or calls:
            return real(path, *args, **kwargs)
        calls.append(path)
        Path(path).write_bytes(planted)
        try:
            return real(path, *args, **kwargs)
        finally:
            Path(path).write_bytes(signed)

    monkeypatch.setattr(docked, "_load_file", swapped_once)
    monkeypatch.setattr(docked, "_load", swapped_once)
    try:
        docked.allow_at_a_terminal(THIRD, once=False, until=None)
    except docked.StandingYesRefused:
        pass  # refusing the write is safe too
    assert calls, "the write never parsed the file"
    assert OTHER not in docked.read_standing()[0], "a product swapped in around the write's parse was signed and counts"


def test_an_unsigned_file_a_newer_gateway_wrote_is_never_written_over(fresh):
    fresh.adopt_if_fresh()
    _standing().parent.mkdir(parents=True, exist_ok=True)
    newer = json.dumps({"version": 99, "products": {"a-newer-gateways-product": {"since": "x", "by": "y"}}})
    _standing().write_text(newer, encoding="utf-8")
    with pytest.raises(docked.StandingYesRefused) as refused:
        docked.allow_at_a_terminal(PRODUCT, once=False, until=None)
    assert refused.value.code == "newer" and _standing().read_text(encoding="utf-8") == newer
