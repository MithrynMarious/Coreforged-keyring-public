"""EPIC-BIAB-261 S-31 H1 -- claim/decode_path scan containment + refuse-don't-wipe.

Reproduces, then pins the fix for, the Delta-Judge's three H1 probes against
src/coreforged_mcp/guidebook_decode.py:
  (i)   an unclosed `<!-- CIPHERTEXT:1 -->` marker truncated a file (128->41
        bytes in the Judge's probe) and was reported "decoded" instead of
        refused.
  (ii)  a cleartext file merely mentioning an ENCRYPTED marker (no real
        section) was rewritten -- content-identical but with its line endings
        churned (read as LF, written back as CRLF on Windows).
  (iii) an unbounded recursive walk from a broad directory (home, a drive
        root) could run for tens of thousands of entries and reach into
        site-packages.

Repro-first: before this fix, probe (i) shrank a 92-byte fixture to 46 bytes
and reported "decoded"; probe (ii) flipped LF to CRLF on a pure-cleartext file
and also reported "decoded". Confirmed against the unfixed code via a scratch
script before these tests were written.

Loaded fresh from src/ by file path -- never `import coreforged_mcp...` (see
tests/dam_fixtures.py's module docstring for why that resolves to a stale
site-packages copy in this environment).
"""
import os

import pytest

from dam_fixtures import load_guidebook_decode

GUIDE_SOURCE = (
    "intro line\n"
    "<!-- ENCRYPTED: shard-required -->\n"
    "secret line 1\n"
    "<!-- /ENCRYPTED -->\n"
    "outro line\n"
)


@pytest.fixture
def gmod():
    return load_guidebook_decode("_s31_h1_gbk")


# ── (i) unclosed CIPHERTEXT marker must refuse, not truncate ──

class TestUnclosedMarkerRefuses:
    def _truncate(self, gmod):
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        open_idx = encoded.index("<!-- CIPHERTEXT:1 -->")
        return encoded[: open_idx + len("<!-- CIPHERTEXT:1 -->\n")] + "not-even-complete-b64"

    def test_unclosed_section_reports_failure_not_truncated_content(self, gmod):
        truncated = self._truncate(gmod)

        decoded = gmod.decode_guide(truncated, "realshard", "digital-analytics-manager")

        assert "[DECRYPTION FAILED" in decoded, (
            "an unclosed section must report failure, not silently drop the content"
        )

    def test_file_in_place_is_refused_not_overwritten_shorter(self, gmod, tmp_path):
        truncated = self._truncate(gmod)
        p = tmp_path / "GUIDE.md"
        p.write_text(truncated, encoding="utf-8")
        before = p.read_bytes()

        result = gmod._decode_file_in_place(str(p), "realshard", "digital-analytics-manager")

        assert result["status"] != "decoded"
        assert p.read_bytes() == before, "a malformed envelope must never be written back shorter"


# ── (ii) a cleartext file that merely mentions the marker text is left alone ──

class TestNoOpNeverRewrites:
    def test_cleartext_mentioning_marker_text_is_byte_identical_after(self, gmod, tmp_path):
        # Documentation-style content: describes the marker, has no actual
        # CIPHERTEXT section for decode_guide to act on.
        content = "# About encryption\n\nLook for `<!-- ENCRYPTED: shard-required -->` markers.\n"
        p = tmp_path / "GUIDE.md"
        p.write_bytes(content.encode("utf-8"))  # exact bytes, LF only, no CRLF surprises
        before = p.read_bytes()

        result = gmod._decode_file_in_place(str(p), "anyshard", "anyproduct")

        assert result["status"] == "not_encrypted"
        assert p.read_bytes() == before, "a no-op decode must never rewrite the file (line-ending churn risk)"

    def test_real_section_still_decodes_and_writes(self, gmod, tmp_path):
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        p = tmp_path / "GUIDE.md"
        p.write_text(encoded, encoding="utf-8")

        result = gmod._decode_file_in_place(str(p), "realshard", "digital-analytics-manager")

        assert result["status"] == "decoded"
        assert "secret line 1" in p.read_text(encoding="utf-8")

    def test_atomic_write_leaves_no_tmp_file_behind(self, gmod, tmp_path):
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        p = tmp_path / "GUIDE.md"
        p.write_text(encoded, encoding="utf-8")

        gmod._decode_file_in_place(str(p), "realshard", "digital-analytics-manager")

        leftovers = [f for f in os.listdir(tmp_path) if f != "GUIDE.md"]
        assert leftovers == [], f"temp files left behind: {leftovers}"


# ── (iii) bounded, filename-restricted, site-packages-safe directory walk ──

class TestScanContainment:
    def test_unsafe_home_root_refuses_before_walking(self, gmod, tmp_path, monkeypatch):
        fake_home = tmp_path / "homedir"
        fake_home.mkdir()
        monkeypatch.setenv("HOME", str(fake_home))
        monkeypatch.setenv("USERPROFILE", str(fake_home))

        with pytest.raises(gmod.ScanRefused):
            gmod.decode_path(str(fake_home), "anyshard", "anyproduct")

    def test_drive_root_refuses(self, gmod):
        root = os.path.splitdrive(os.path.abspath("."))[0] + os.sep
        with pytest.raises(gmod.ScanRefused):
            gmod.decode_path(root, "anyshard", "anyproduct")

    def test_claim_defaulting_to_cwd_in_a_safe_folder_still_works(self, gmod, tmp_path, monkeypatch):
        """The common buyer path: no --path, cwd IS the unzipped product folder."""
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        (tmp_path / "GUIDE.md").write_text(encoded, encoding="utf-8")
        monkeypatch.chdir(tmp_path)

        results = gmod.decode_path(os.getcwd(), "realshard", "digital-analytics-manager")

        assert [r["status"] for r in results] == ["decoded"]

    def test_legitimate_product_folder_still_decodes(self, gmod, tmp_path):
        root = tmp_path / "unzipped-product"
        journey = root / "journey"
        journey.mkdir(parents=True)
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        (root / "GUIDE.md").write_text(encoded, encoding="utf-8")
        (journey / "01-discovery.md").write_text(encoded, encoding="utf-8")
        (root / "AGENTS.md").write_text("# plain, never touched\n", encoding="utf-8")

        results = gmod.decode_path(str(root), "realshard", "digital-analytics-manager")

        decoded_files = {r["file"] for r in results if r["status"] == "decoded"}
        assert decoded_files == {"GUIDE.md", os.path.join("journey", "01-discovery.md")}

    def test_non_guide_filename_is_not_touched_even_if_it_looks_encrypted(self, gmod, tmp_path):
        root = tmp_path / "unzipped-product"
        root.mkdir()
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        # Same ciphertext shape, wrong filename/location -- must be left alone.
        (root / "random-notes.md").write_text(encoded, encoding="utf-8")

        results = gmod.decode_path(str(root), "realshard", "digital-analytics-manager")

        assert results == []
        assert "CIPHERTEXT" in (root / "random-notes.md").read_text(encoding="utf-8")

    def test_site_packages_subtree_is_skipped(self, gmod, tmp_path):
        root = tmp_path / "unzipped-product"
        sp = root / "vendor" / "site-packages" / "journey"
        sp.mkdir(parents=True)
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        (sp / "GUIDE.md").write_text(encoded, encoding="utf-8")

        results = gmod.decode_path(str(root), "realshard", "digital-analytics-manager")

        assert results == []

    def test_huge_flat_directory_refuses_past_the_entry_cap(self, gmod, tmp_path, monkeypatch):
        monkeypatch.setattr(gmod, "_MAX_SCAN_ENTRIES", 20)
        root = tmp_path / "unzipped-product"
        root.mkdir()
        for i in range(30):
            (root / f"file-{i}.txt").write_text("x", encoding="utf-8")

        with pytest.raises(gmod.ScanRefused):
            gmod.decode_path(str(root), "anyshard", "anyproduct")

    def test_deeply_nested_guide_beyond_depth_cap_is_not_reached(self, gmod, tmp_path, monkeypatch):
        monkeypatch.setattr(gmod, "_MAX_SCAN_DEPTH", 2)
        root = tmp_path / "unzipped-product"
        deep = root / "a" / "b" / "c" / "journey"
        deep.mkdir(parents=True)
        encoded = gmod.encode_guide(GUIDE_SOURCE, "realshard", "digital-analytics-manager")
        (deep / "01-discovery.md").write_text(encoded, encoding="utf-8")

        results = gmod.decode_path(str(root), "realshard", "digital-analytics-manager")

        assert results == []

    def test_nothing_to_decrypt_returns_empty_list_quietly(self, gmod, tmp_path):
        root = tmp_path / "unzipped-product"
        root.mkdir()
        (root / "README.md").write_text("nothing encrypted here\n", encoding="utf-8")

        assert gmod.decode_path(str(root), "anyshard", "anyproduct") == []
