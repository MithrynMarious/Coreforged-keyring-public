# INTENT: code does return the claim's entry without the Activation code, which the KeyRing alone keeps; check expects the entry with "shard"; spec says S-40 criterion 1, identity.json keeps only the product, the masked email, the time and the capabilities
"""Tests for the gateway identity-shard seam DAM rides on (EPIC-BIAB-261 S-02).

Target: src/coreforged_mcp/identity.py

# finding: the dispatch brief asked to pin "shard derivation (HMAC-SHA256 of
# email+license_key+product_slug)" in this file with a fixed test vector.
# There is no such function anywhere in identity.py (confirmed by full read
# and by `grep -rn hmac src/coreforged_mcp`: the only HMAC usage in the whole
# package is in guidebook_decode.py, for a *different* purpose -- see
# test_dam_guidebook_decode.py). identity.py only ever receives an
# already-issued shard string and verifies it remotely against a Supabase
# Edge Function (verify_shard); it never derives one locally. There is nothing
# to pin a test vector against. What this file actually does -- multi-product
# shard storage, migration, and verification error handling -- is covered
# below instead.
#
# Separately, and more load-bearing: the pip-installed `coreforged_mcp` in
# site-packages is NOT this repo's src/coreforged_mcp. A byte diff shows the
# installed identity.py is the pre-multi-product, single-shard version (no
# `products` dict, no KEYRING_SECRETS_PATH, no _migrate_identity, a different
# Supabase project URL even). Anything that does `import coreforged_mcp...`
# instead of loading by src/ path -- as this suite does -- silently tests or
# runs the wrong, older code.
"""
import json
import urllib.error
import urllib.request

import pytest

from dam_fixtures import load_identity, install_fake_keyring_crypto


def _http_error(code, body: bytes):
    import io
    return urllib.error.HTTPError(url="https://verify.test", code=code, msg="err", hdrs=None, fp=io.BytesIO(body))


@pytest.fixture
def imod(tmp_path, monkeypatch):
    mod = load_identity()
    monkeypatch.setattr(mod, "COREFORGED_DIR", str(tmp_path))
    monkeypatch.setattr(mod, "IDENTITY_FILE", str(tmp_path / "identity.json"))
    monkeypatch.setattr(mod, "KEYRING_SECRETS_PATH", str(tmp_path / "keyring" / ".secrets.json"))
    install_fake_keyring_crypto(monkeypatch)
    return mod


class TestLoadWhenEmpty:
    def test_load_identity_none_when_unregistered(self, imod):
        assert imod.load_identity() is None

    def test_load_all_identities_empty_dict(self, imod):
        assert imod.load_all_identities() == {}


class TestClaimAndLoad:
    def _claim(self, imod, monkeypatch, shard="s" * 64, product="digital-analytics-manager", email="a***@b.com"):
        monkeypatch.setattr(imod, "verify_shard", lambda s: {
            "product": product, "email_masked": email, "activated_at": "2026-01-01T00:00:00Z", "capabilities": ["read"],
        })
        return imod.claim(shard)

    def test_claim_returns_stored_entry(self, imod, monkeypatch):
        result = self._claim(imod, monkeypatch)
        assert result == {
            "email_masked": "a***@b.com",
            "activated_at": "2026-01-01T00:00:00Z", "capabilities": ["read"],
            "product": "digital-analytics-manager",
        }

    def test_claim_persists_to_identity_file(self, imod, monkeypatch):
        self._claim(imod, monkeypatch)
        with open(imod.IDENTITY_FILE, encoding="utf-8") as f:
            on_disk = json.load(f)
        assert "digital-analytics-manager" in on_disk["products"]

    def test_claim_persists_to_keyring(self, imod, monkeypatch):
        self._claim(imod, monkeypatch, shard="k" * 64)
        with open(imod.KEYRING_SECRETS_PATH, encoding="utf-8") as f:
            on_disk = json.load(f)
        assert on_disk["identity-shard-digital-analytics-manager"] == "k" * 64
        assert on_disk["identity-shard"] == "k" * 64  # legacy key mirrors most recent claim

    def test_second_product_does_not_overwrite_first(self, imod, monkeypatch):
        self._claim(imod, monkeypatch, shard="a" * 64, product="keyring")
        self._claim(imod, monkeypatch, shard="b" * 64, product="digital-analytics-manager")
        all_ids = imod.load_all_identities()
        assert set(all_ids) == {"keyring", "digital-analytics-manager"}
        assert all_ids["keyring"]["shard"] == "a" * 64
        assert all_ids["digital-analytics-manager"]["shard"] == "b" * 64

    def test_load_identity_with_no_product_arg_returns_first_claimed(self, imod, monkeypatch):
        self._claim(imod, monkeypatch, shard="a" * 64, product="keyring")
        self._claim(imod, monkeypatch, shard="b" * 64, product="digital-analytics-manager")
        assert imod.load_identity()["product"] == "keyring"

    def test_load_identity_unknown_product_returns_none(self, imod, monkeypatch):
        self._claim(imod, monkeypatch)
        assert imod.load_identity("nope") is None


class TestUnclaim:
    def test_unclaim_specific_product_leaves_others(self, imod, monkeypatch):
        monkeypatch.setattr(imod, "verify_shard", lambda s: {"product": "keyring", "email_masked": "e"})
        imod.claim("a" * 64)
        monkeypatch.setattr(imod, "verify_shard", lambda s: {"product": "digital-analytics-manager", "email_masked": "e"})
        imod.claim("b" * 64)

        existed = imod.unclaim("keyring")

        assert existed is True
        assert "keyring" not in imod.load_all_identities()
        assert "digital-analytics-manager" in imod.load_all_identities()

    def test_unclaim_all_removes_identity_file_entirely(self, imod, monkeypatch):
        monkeypatch.setattr(imod, "verify_shard", lambda s: {"product": "keyring", "email_masked": "e"})
        imod.claim("a" * 64)
        import os
        assert imod.unclaim() is True
        assert not os.path.isfile(imod.IDENTITY_FILE)

    def test_unclaim_when_nothing_claimed_returns_false(self, imod):
        assert imod.unclaim() is False


class TestMigration:
    def test_old_single_shard_file_auto_migrates_on_disk(self, imod):
        old_format = {"shard": "z" * 64, "product": "keyring", "email_masked": "e", "activated_at": "t", "capabilities": []}
        with open(imod.IDENTITY_FILE, "w", encoding="utf-8") as f:
            json.dump(old_format, f)

        loaded = imod.load_identity()

        assert loaded["product"] == "keyring"
        assert loaded["shard"] == "z" * 64
        with open(imod.IDENTITY_FILE, encoding="utf-8") as f:
            on_disk = json.load(f)
        assert "products" in on_disk and "keyring" in on_disk["products"]

    def test_already_new_format_passes_through_unchanged(self, imod):
        new_format = {"products": {"keyring": {"shard": "z" * 64}}}
        assert imod._migrate_identity(new_format) is new_format

    def test_malformed_old_format_migrates_to_empty(self, imod):
        assert imod._migrate_identity({"shard": "z" * 64}) == {"products": {}}  # missing "product"


class TestVerifyShard:
    def test_success(self, imod, monkeypatch):
        body = json.dumps({"valid": True, "product": "keyring"}).encode()
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=15: _OkResp(body))
        assert imod.verify_shard("x" * 64) == {"valid": True, "product": "keyring"}

    def test_404_reports_shard_not_recognized(self, imod, monkeypatch):
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=15: (_ for _ in ()).throw(_http_error(404, b'{"error": "shard_not_found"}')))
        with pytest.raises(ValueError, match="not recognized \\(shard_not_found\\)"):
            imod.verify_shard("x" * 64)

    def test_non_404_http_error(self, imod, monkeypatch):
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=15: (_ for _ in ()).throw(_http_error(500, b"")))
        with pytest.raises(ValueError, match="HTTP 500"):
            imod.verify_shard("x" * 64)

    def test_url_error_unreachable(self, imod, monkeypatch):
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=15: (_ for _ in ()).throw(urllib.error.URLError("dns failure")))
        with pytest.raises(ValueError, match="Could not reach verification server"):
            imod.verify_shard("x" * 64)

    def test_valid_false_raises_server_message(self, imod, monkeypatch):
        body = json.dumps({"valid": False, "error": "revoked"}).encode()
        monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=15: _OkResp(body))
        with pytest.raises(ValueError, match="revoked"):
            imod.verify_shard("x" * 64)


class _OkResp:
    def __init__(self, body: bytes):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body


class TestFormatting:
    def test_format_identity_line_unregistered(self, imod):
        assert "Not registered" in imod.format_identity_line(None)

    def test_format_identity_line_known_product_display_name(self, imod):
        line = imod.format_identity_line({"email_masked": "a***@b.com", "product": "digital-analytics-manager"})
        assert line == "Registered to: a***@b.com — Digital Analytics Manager"

    def test_friendly_product_unknown_slug_title_cased(self, imod):
        assert imod._friendly_product("some-random-product") == "Some Random Product"

    def test_format_all_identities_line_lists_each_product(self, imod, monkeypatch):
        monkeypatch.setattr(imod, "verify_shard", lambda s: {"product": "keyring", "email_masked": "k@e"})
        imod.claim("a" * 64)
        line = imod.format_all_identities_line()
        assert "CoreforgedMCP KeyRing" in line and "k@e" in line

    def test_shard_value_never_appears_in_formatted_output(self, imod, monkeypatch):
        secret_shard = "deadbeef" * 8
        monkeypatch.setattr(imod, "verify_shard", lambda s: {"product": "keyring", "email_masked": "k@e"})
        imod.claim(secret_shard)
        line = imod.format_all_identities_line()
        assert secret_shard not in line
