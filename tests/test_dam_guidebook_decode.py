# INTENT: code does read the code through cfmcp_identity.read_codes and has no IDENTITY_FILE or _load_shard_from_keyring of its own; check patches those two names on the decoder; spec says S-40 criterion 3, every reader gets the code through one KeyRing seam
"""Tests for the gUIdebook decrypt seam DAM rides on (EPIC-BIAB-261 S-02).

Target: src/coreforged_mcp/guidebook_decode.py

This is the OTHER half of item 4's "identity.py shard derivation (HMAC-SHA256)"
ask -- the actual local, derivable, pin-able key-derivation function in the
gateway is here, not in identity.py (see test_dam_identity.py's finding on
that). derive_key() is plain SHA-256 of f"{shard}:{product_slug}" (not HMAC),
fed through base64; pinned below with an independently-computed fixed vector.
"""
import base64
import hashlib
import io
import json
import urllib.error
import urllib.request

import sys

import pytest

from dam_fixtures import load_guidebook_decode, load_identity


@pytest.fixture
def gmod(tmp_path, monkeypatch):
    mod = load_guidebook_decode()
    monkeypatch.setattr(mod, "GUIDES_DIR", str(tmp_path / "guides"))
    return mod


@pytest.fixture
def imod(tmp_path, monkeypatch):
    """The identity module on scratch paths, where the decoder's call-time import finds it: the decoder reads the code
    through cfmcp_identity.read_codes (S-40), and no longer opens identity.json itself."""
    mod = load_identity("_s40_identity")
    monkeypatch.setattr(mod, "COREFORGED_DIR", str(tmp_path))
    monkeypatch.setattr(mod, "IDENTITY_FILE", str(tmp_path / "identity.json"))
    monkeypatch.setattr(mod, "KEYRING_SECRETS_PATH", str(tmp_path / "keyring" / ".secrets.json"))
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_identity", mod)
    return mod


class TestDeriveKeyFixedVector:
    # Computed independently: base64.urlsafe_b64encode(sha256(b"abc123:keyring").digest())
    FIXED_VECTOR = b"cx1SUvVlVg6JHHK61f6DUYjTA6q_jJWXoXgQQFV4Q40="

    def test_matches_precomputed_literal(self, gmod):
        assert gmod.derive_key("abc123", "keyring") == self.FIXED_VECTOR

    def test_matches_independent_computation(self, gmod):
        expected = base64.urlsafe_b64encode(hashlib.sha256(b"shardZ:digital-analytics-manager").digest())
        assert gmod.derive_key("shardZ", "digital-analytics-manager") == expected

    def test_different_product_slug_changes_key(self, gmod):
        assert gmod.derive_key("sameshard", "productA") != gmod.derive_key("sameshard", "productB")


class TestFernetRoundTrip:
    def test_encrypt_then_decrypt_recovers_plaintext(self, gmod):
        key = gmod.derive_key("shard1", "prod1")
        token = gmod._fernet_encrypt(b"hello world", key)
        assert gmod.fernet_decrypt(token, key) == b"hello world"

    def test_wrong_shard_key_is_refused(self, gmod):
        key_a = gmod.derive_key("shardA", "prod1")
        key_b = gmod.derive_key("shardB", "prod1")
        token = gmod._fernet_encrypt(b"secret", key_a)
        with pytest.raises(ValueError, match="wrong shard or corrupted file"):
            gmod.fernet_decrypt(token, key_b)

    def test_tampered_ciphertext_is_refused(self, gmod):
        key = gmod.derive_key("shard1", "prod1")
        token = gmod._fernet_encrypt(b"secret", key)
        raw = bytearray(base64.urlsafe_b64decode(token))
        raw[-1] ^= 0xFF  # flip a byte inside the trailing HMAC signature
        tampered = base64.urlsafe_b64encode(bytes(raw))
        with pytest.raises(ValueError, match="wrong shard or corrupted file"):
            gmod.fernet_decrypt(tampered, key)


GUIDE_SOURCE = (
    "intro line\n"
    "<!-- ENCRYPTED: shard-required -->\n"
    "secret line 1\n"
    "secret line 2\n"
    "<!-- /ENCRYPTED -->\n"
    "outro line\n"
)


class TestDecodeGuideEndToEnd:
    def test_correct_shard_recovers_plaintext(self, gmod):
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        assert "CIPHERTEXT" in encoded  # sanity: it actually got encrypted

        decoded = gmod.decode_guide(encoded, "realshard", "digital-analytics-manager")

        assert "secret line 1" in decoded
        assert "secret line 2" in decoded
        assert "intro line" in decoded and "outro line" in decoded
        assert "CIPHERTEXT" not in decoded
        assert "WATERMARK" not in decoded

    def test_wrong_shard_fails_closed_with_marker(self, gmod, capsys):
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")

        decoded = gmod.decode_guide(encoded, "wrongshard", "digital-analytics-manager")

        assert "[DECRYPTION FAILED" in decoded
        assert "secret line 1" not in decoded
        assert "secret line 2" not in decoded
        err = capsys.readouterr().err
        assert "failed to decrypt" in err.lower()

    def test_wrong_product_slug_also_fails_closed(self, gmod):
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        decoded = gmod.decode_guide(encoded, "realshard", "keyring")
        assert "[DECRYPTION FAILED" in decoded


class TestLoadAutoIdentity:
    def test_prefers_keyring_when_present(self, gmod, imod, monkeypatch):
        monkeypatch.setattr(imod, "_load_shards_from_keyring", lambda: {"keyring": ("kr-shard", "keyring")})
        assert gmod.load_auto_identity() == ("kr-shard", "keyring")

    def test_falls_back_to_identity_file(self, gmod, imod, monkeypatch, tmp_path):
        monkeypatch.setattr(imod, "_load_shards_from_keyring", lambda: {})
        (tmp_path / "identity.json").write_text(
            json.dumps({"shard": "file-shard", "product": "digital-analytics-manager"}), encoding="utf-8",
        )
        assert gmod.load_auto_identity() == ("file-shard", "digital-analytics-manager")

    def test_none_when_neither_exists(self, gmod, imod, monkeypatch):
        monkeypatch.setattr(imod, "_load_shards_from_keyring", lambda: {})
        assert gmod.load_auto_identity() is None

    def test_corrupt_identity_file_returns_none(self, gmod, imod, monkeypatch, tmp_path):
        monkeypatch.setattr(imod, "_load_shards_from_keyring", lambda: {})
        (tmp_path / "identity.json").write_text("{not json", encoding="utf-8")
        assert gmod.load_auto_identity() is None


class TestAutoDecodeGuides:
    def test_decodes_matching_shard_and_writes_md(self, gmod, tmp_path):
        guides_dir = tmp_path / "guides"
        guides_dir.mkdir()
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        (guides_dir / "setup.guidebook").write_text(encoded, encoding="utf-8")

        results = gmod.auto_decode_guides("realshard", "digital-analytics-manager")

        assert results == [{"file": "setup.guidebook", "status": "decoded", "output": "setup.md"}]
        assert "secret line 1" in (guides_dir / "setup.md").read_text(encoding="utf-8")

    def test_wrong_shard_reports_status_without_writing_secret(self, gmod, tmp_path):
        guides_dir = tmp_path / "guides"
        guides_dir.mkdir()
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        (guides_dir / "setup.guidebook").write_text(encoded, encoding="utf-8")

        results = gmod.auto_decode_guides("wrongshard", "digital-analytics-manager")

        assert results[0]["status"] == "wrong_shard"
        assert not (guides_dir / "setup.md").exists()

    def test_no_guides_dir_returns_empty_list(self, gmod):
        assert gmod.auto_decode_guides("anyshard", "anyproduct") == []
