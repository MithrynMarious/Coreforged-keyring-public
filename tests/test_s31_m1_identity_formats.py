# INTENT: code does read identity.json only through cfmcp_identity, which reads flat keys beside an empty products map as no claims; check expects the decoder to read those flat keys itself; spec says S-40 criterion 3, one seam, and no writer makes that shape
"""EPIC-BIAB-261 S-31 M1 -- decode reads the migrated products[slug] identity.

Before this fix, guidebook_decode.load_auto_identity() only understood the
legacy flat identity.json shape ({"shard": ..., "product": ...}). identity.py's
claim() has written the migrated multi-product shape
({"products": {slug: {"shard": ...}}}) since multi-product support shipped; a
buyer whose keyring-store write didn't happen (crypto import unavailable, or
refused per S-31 H2) has ONLY the file in the new shape, and `coreforged-mcp
decode` (or auto_decode_guides' --auto path) would silently fail to find their
identity even though `claim` reported success -- no re-claim should be needed.

Does not touch tests/test_dam_guidebook_decode.py's existing
TestLoadAutoIdentity (lines 109-128): its legacy-flat-format and corrupt-file
cases pass unchanged under this fix (verified), and its author owns adding a
dedicated products[slug] case there per this story's lane rules.
"""
import json
import sys

import pytest

from dam_fixtures import load_guidebook_decode, load_identity


@pytest.fixture
def gmod(tmp_path, monkeypatch):
    imod = load_identity("_s31_m1_identity")  # the decoder reads identity.json through cfmcp_identity (S-40)
    monkeypatch.setattr(imod, "COREFORGED_DIR", str(tmp_path))
    monkeypatch.setattr(imod, "IDENTITY_FILE", str(tmp_path / "identity.json"))
    monkeypatch.setattr(imod, "_load_shards_from_keyring", lambda: {})
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_identity", imod)
    return load_guidebook_decode("_s31_m1_gbk")


def test_reads_migrated_products_format(gmod, tmp_path):
    (tmp_path / "identity.json").write_text(
        json.dumps({"products": {"digital-analytics-manager": {
            "shard": "p" * 64, "email_masked": "a@b.com",
        }}}),
        encoding="utf-8",
    )
    assert gmod.load_auto_identity() == ("p" * 64, "digital-analytics-manager")


def test_picks_first_product_when_several_registered(gmod, tmp_path):
    (tmp_path / "identity.json").write_text(
        json.dumps({"products": {
            "keyring": {"shard": "k" * 64},
            "digital-analytics-manager": {"shard": "d" * 64},
        }}),
        encoding="utf-8",
    )
    assert gmod.load_auto_identity() == ("k" * 64, "keyring")


def test_legacy_flat_format_still_works(gmod, tmp_path):
    (tmp_path / "identity.json").write_text(
        json.dumps({"shard": "f" * 64, "product": "keyring"}), encoding="utf-8",
    )
    assert gmod.load_auto_identity() == ("f" * 64, "keyring")


def test_products_format_with_no_shard_returns_none(gmod, tmp_path):
    (tmp_path / "identity.json").write_text(
        json.dumps({"products": {"keyring": {}}}), encoding="utf-8",
    )
    assert gmod.load_auto_identity() is None


def test_empty_products_dict_falls_through_to_flat_keys(gmod, tmp_path):
    (tmp_path / "identity.json").write_text(
        json.dumps({"products": {}, "shard": "z" * 64, "product": "keyring"}),
        encoding="utf-8",
    )
    assert gmod.load_auto_identity() is None  # no writer makes this shape, and cfmcp_identity reads it as no claims
