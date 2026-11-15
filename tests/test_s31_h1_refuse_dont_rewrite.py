# INTENT: code does say 'download it again from coreforged.com/download' in the damaged hint; check expects 'Download it again'; spec says DG2, his ninth batch, 2026-11-14, first-hand in Sofer's session: 'Approve all six (Recommended)' and 'Use DG4 (Recommended)'
"""BIAB-261 S-31 H1, second pass: claim and decode rewrite a file only when its whole
envelope parsed and decrypted, and a refused scan touches nothing.

test_s31_h1_scan_containment.py pins the first pass (unclosed marker, marker-text-only
file, bounded walk). Probing the 1.2.0 tree afterwards turned up more ways to damage
a file, each reproduced before it was fixed:

  * a file with ENCRYPTED and WATERMARK lines but no ciphertext was rewritten with the
    watermark stripped, and reported "decoded";
  * a whole-file envelope with its tail cut off was rewritten as "decoded", with the
    wrapper comments left in;
  * a walk refused at the entry cap had already rewritten the guides it passed;
  * claim's .gbk pass overwrote a same-named .md that someone else wrote, and wrote
    straight over it (no temp file), and reported a plaintext .gbk as "decoded";
  * a symlinked GUIDE.md was replaced by a regular file;
  * rewriting a zip in place dropped the archive comment, and stripped a watermark line
    from a zip entry that held no ciphertext.

Everything here is fabricated: made-up shards, files under tmp_path, and a scratch
HOME for the CLI tests. guidebook_decode.py is loaded from src/ by path (see
tests/dam_fixtures.py for why a dotted import can't be trusted here).
"""
import importlib.util
import os
import sys
import types
import zipfile
from pathlib import Path

import pytest

from dam_fixtures import load_guidebook_decode

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
SHARD = "a" * 64
PRODUCT = "digital-analytics-manager"

INLINE_SOURCE = (
    "intro line\n"
    "<!-- ENCRYPTED: shard-required -->\n"
    "secret line 1\n"
    "<!-- /ENCRYPTED -->\n"
    "outro line\n"
)
GUIDE_TEXT = "# Real guide\n\nline one\nline two\n"


@pytest.fixture
def gmod():
    return load_guidebook_decode("_s31_h1b_gbk")


def _whole_file(gmod, text=GUIDE_TEXT, filename="GUIDE.md"):
    """A whole-file envelope in the shape the download service emits: eight lines, no trailing newline."""
    ct = gmod._fernet_encrypt(text.encode("utf-8"), gmod.derive_key(SHARD, PRODUCT)).decode("ascii")
    return "\n".join([
        "<!-- GUIDEBOOK-FORMAT: afm-journey v2 -->",
        "<!-- ENCRYPTED: shard-required -->",
        f"<!-- Source: {filename} — whole-file encrypted for per-buyer delivery -->",
        "<!-- CIPHERTEXT:1 -->",
        ct,
        "<!-- /CIPHERTEXT:1 -->",
        "<!-- WATERMARK: 0123456789abcdef -->",
        "<!-- /ENCRYPTED -->",
    ])


def _put(path: Path, text: str) -> bytes:
    """Write exact bytes (no newline translation) and return them."""
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


# ── a file is rewritten only when its whole envelope parsed and decrypted ──

class TestRewriteNeedsACompleteValidEnvelope:
    def test_encrypted_and_watermark_lines_with_no_ciphertext_are_left_alone(self, gmod, tmp_path):
        p = tmp_path / "GUIDE.md"
        before = _put(p, "# notes\n<!-- ENCRYPTED: shard-required -->\nplain\n"
                         "<!-- WATERMARK: abc123 -->\n<!-- /ENCRYPTED -->\n")

        result = gmod._decode_file_in_place(str(p), SHARD, PRODUCT)

        assert result["status"] == "not_encrypted"
        assert p.read_bytes() == before, "nothing was decrypted, so nothing may be rewritten"

    def test_a_whole_file_envelope_with_its_tail_cut_off_is_refused(self, gmod, tmp_path):
        whole = _whole_file(gmod)
        cut = whole[: whole.rindex("<!-- /ENCRYPTED -->")]
        p = tmp_path / "GUIDE.md"
        before = _put(p, cut)

        result = gmod._decode_file_in_place(str(p), SHARD, PRODUCT)

        assert result["status"] == "damaged"
        assert "download it again" in result["hint"]
        assert p.read_bytes() == before

    def test_a_valid_section_beside_an_unclosed_one_leaves_the_whole_file_alone(self, gmod, tmp_path):
        good = gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT)
        p = tmp_path / "GUIDE.md"
        before = _put(p, good + "\n<!-- CIPHERTEXT:9 -->\nnever-closed\n")

        result = gmod._decode_file_in_place(str(p), SHARD, PRODUCT)

        assert result["status"] == "damaged"
        assert p.read_bytes() == before

    def test_a_section_that_closes_under_another_number_is_refused(self, gmod, tmp_path):
        good = gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT)
        skewed = good.replace("<!-- /CIPHERTEXT:1 -->", "<!-- /CIPHERTEXT:2 -->")
        assert skewed != good
        p = tmp_path / "GUIDE.md"
        before = _put(p, skewed)

        result = gmod._decode_file_in_place(str(p), SHARD, PRODUCT)

        assert result["status"] == "damaged"
        assert p.read_bytes() == before

    def test_an_encrypted_marker_with_no_closing_marker_is_refused(self, gmod, tmp_path):
        good = gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT)
        no_close = good.replace("<!-- /ENCRYPTED -->", "")
        assert no_close != good
        p = tmp_path / "GUIDE.md"
        before = _put(p, no_close)

        result = gmod._decode_file_in_place(str(p), SHARD, PRODUCT)

        assert result["status"] == "damaged"
        assert p.read_bytes() == before

    def test_the_shapes_the_download_service_emits_still_decode(self, gmod, tmp_path):
        """Positive controls: the check must not refuse a genuine file."""
        whole = tmp_path / "journey" / "01-discovery.md"
        _put(whole, _whole_file(gmod, filename="journey/01-discovery.md"))
        inline = tmp_path / "GUIDE.md"
        _put(inline, gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT))

        assert gmod._decode_file_in_place(str(whole), SHARD, PRODUCT)["status"] == "decoded"
        assert gmod._decode_file_in_place(str(inline), SHARD, PRODUCT)["status"] == "decoded"
        assert whole.read_bytes().decode("utf-8").replace("\r\n", "\n") == GUIDE_TEXT, (
            "a whole-file envelope decodes to the original bytes, with no wrapper left in")
        assert "secret line 1" in inline.read_text(encoding="utf-8")

    def test_the_section_check_counts_what_the_encoder_wrote(self, gmod):
        two = ("a\n<!-- ENCRYPTED: shard-required -->\nx\n<!-- /ENCRYPTED -->\n"
               "b\n<!-- ENCRYPTED: shard-required -->\ny\n<!-- /ENCRYPTED -->\n")
        assert gmod._section_check(gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT)) == (1, None)
        assert gmod._section_check(gmod.encode_guide(two, SHARD, PRODUCT)) == (2, None)
        assert gmod._section_check("no markers at all\n") == (0, None)
        assert gmod._section_check("<!-- ENCRYPTED: shard-required -->\nx\n") == (0, None), (
            "an ENCRYPTED marker with no ciphertext is nothing to decrypt, not damage")


# ── claim's .gbk pass ──

@pytest.fixture
def guides(gmod, tmp_path, monkeypatch):
    d = tmp_path / "guides"
    d.mkdir()
    monkeypatch.setattr(gmod, "GUIDES_DIR", str(d))
    return d


class TestGbkPassNeverDestroysAFile:
    def test_a_gbk_with_no_ciphertext_is_not_reported_decoded_and_writes_nothing(self, gmod, guides):
        _put(guides / "plain.gbk", "# just text\nno markers\n")

        results = gmod.auto_decode_guides(SHARD, PRODUCT)

        assert results == [{"file": "plain.gbk", "status": "not_encrypted"}]
        assert not (guides / "plain.md").exists()

    def test_a_cut_off_gbk_is_reported_damaged_and_writes_nothing(self, gmod, guides):
        good = gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT)
        _put(guides / "cut.gbk", good[: good.index("<!-- /CIPHERTEXT:1 -->")])

        results = gmod.auto_decode_guides(SHARD, PRODUCT)

        assert [r["status"] for r in results] == ["damaged"]
        assert not (guides / "cut.md").exists()

    def test_a_different_md_already_there_is_kept_as_a_backup(self, gmod, guides):
        _put(guides / "notes.gbk", gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT))
        mine = _put(guides / "notes.md", "MY OWN NOTES, not generated\n")

        results = gmod.auto_decode_guides(SHARD, PRODUCT)

        assert results == [{"file": "notes.gbk", "status": "decoded", "output": "notes.md",
                            "backup": "notes.md.bak"}]
        assert (guides / "notes.md.bak").read_bytes() == mine, "the file that was there must survive"
        assert "secret line 1" in (guides / "notes.md").read_text(encoding="utf-8")

    def test_running_again_changes_nothing_and_adds_no_backup(self, gmod, guides):
        _put(guides / "notes.gbk", gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT))
        gmod.auto_decode_guides(SHARD, PRODUCT)
        first = (guides / "notes.md").read_bytes()

        results = gmod.auto_decode_guides(SHARD, PRODUCT)

        assert results == [{"file": "notes.gbk", "status": "decoded", "output": "notes.md"}]
        assert (guides / "notes.md").read_bytes() == first
        assert not (guides / "notes.md.bak").exists()

    def test_a_write_that_fails_leaves_the_old_md_whole(self, gmod, guides, monkeypatch):
        _put(guides / "notes.gbk", gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT))
        old = _put(guides / "notes.md", "the previous decode\n")

        def refuse(src, dst):
            raise OSError("the swap failed (simulated)")

        monkeypatch.setattr(gmod.os, "replace", refuse)

        results = gmod.auto_decode_guides(SHARD, PRODUCT)

        assert results[0]["status"] == "error"
        assert (guides / "notes.md").read_bytes() == old, "a failed write must not truncate the old file"
        assert [f for f in os.listdir(guides) if f.startswith(".guide-decode-")] == [], "no temp file left behind"


# ── a refused scan touches nothing; symlinks are not rewritten ──

class TestScansNeverLeaveAHalfDecodedFolder:
    def test_a_walk_refused_at_the_entry_cap_has_rewritten_nothing(self, gmod, tmp_path, monkeypatch):
        monkeypatch.setattr(gmod, "_MAX_SCAN_ENTRIES", 20)
        root = tmp_path / "unzipped-product"
        guide = root / "GUIDE.md"
        before = _put(guide, gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT))
        for i in range(40):
            _put(root / "zz-sub" / f"file-{i}.txt", "x")

        with pytest.raises(gmod.ScanRefused):
            gmod.decode_path(str(root), SHARD, PRODUCT)

        assert guide.read_bytes() == before, "the guide the walk passed before refusing must still be encrypted"

    def test_a_symlinked_guide_is_not_scanned(self, gmod, tmp_path):
        target = tmp_path / "elsewhere.md"
        before = _put(target, gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT))
        root = tmp_path / "unzipped-product"
        root.mkdir()
        try:
            os.symlink(target, root / "GUIDE.md")
        except (OSError, NotImplementedError):
            pytest.skip("this machine can't create symlinks")

        results = gmod.decode_path(str(root), SHARD, PRODUCT)

        assert results == []
        assert os.path.islink(root / "GUIDE.md"), "the link must not be replaced by a regular file"
        assert target.read_bytes() == before

    def test_a_named_symlink_is_written_through_and_stays_a_link(self, gmod, tmp_path):
        target = tmp_path / "elsewhere.md"
        _put(target, gmod.encode_guide(INLINE_SOURCE, SHARD, PRODUCT))
        link = tmp_path / "GUIDE.md"
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            pytest.skip("this machine can't create symlinks")

        result = gmod.decode_path(str(link), SHARD, PRODUCT)

        assert [r["status"] for r in result] == ["decoded"]
        assert os.path.islink(link)
        assert "secret line 1" in target.read_text(encoding="utf-8")


# ── the zip route ──

def _zip_with(path: Path, entries: dict, comment: bytes = b""):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in entries.items():
            z.writestr(name, text)
        z.comment = comment


class TestZipRoute:
    def test_an_entry_with_a_watermark_but_no_ciphertext_leaves_the_zip_alone(self, gmod, tmp_path):
        zp = tmp_path / "product.zip"
        _zip_with(zp, {"GUIDE.md": "# notes\n<!-- ENCRYPTED: shard-required -->\nkept\n"
                                   "<!-- WATERMARK: abc -->\n<!-- /ENCRYPTED -->\n"})
        before = zp.read_bytes()

        results = gmod.decode_path(str(zp), SHARD, PRODUCT)

        assert results == []
        assert zp.read_bytes() == before

    def test_the_archive_comment_survives_an_in_place_decode(self, gmod, tmp_path):
        zp = tmp_path / "product.zip"
        _zip_with(zp, {"GUIDE.md": _whole_file(gmod), "README.txt": "hi"}, comment=b"buyer-zip-comment")

        results = gmod.decode_path(str(zp), SHARD, PRODUCT)

        assert [r["status"] for r in results] == ["decoded"]
        with zipfile.ZipFile(zp) as z:
            assert z.comment == b"buyer-zip-comment"
            assert z.read("GUIDE.md").decode("utf-8") == GUIDE_TEXT
            assert z.read("README.txt") == b"hi"

    def test_a_cut_off_entry_is_reported_and_the_zip_is_left_as_it_was(self, gmod, tmp_path):
        whole = _whole_file(gmod)
        zp = tmp_path / "product.zip"
        _zip_with(zp, {"GUIDE.md": whole[: whole.rindex("<!-- /ENCRYPTED -->")]})
        before = zp.read_bytes()

        results = gmod.decode_path(str(zp), SHARD, PRODUCT)

        assert [r["status"] for r in results] == ["damaged"]
        assert zp.read_bytes() == before


# ── what the buyer reads at the end of `claim` ──

def _load_as(monkeypatch, dotted_name, path):
    spec = importlib.util.spec_from_file_location(dotted_name, path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, dotted_name, mod)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def claim_cli(monkeypatch, tmp_path):
    """cli.py, identity.py and guidebook_decode.py loaded from src/ under a scratch HOME,
    with the shard check stubbed (same pattern as test_s39_polish.py's _scratch_cli)."""
    home = tmp_path / "home"
    home.mkdir()
    real_expanduser = os.path.expanduser
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(home) if p == "~" else real_expanduser(p))
    gb = _load_as(monkeypatch, "coreforged_mcp.cfmcp_guidebook_decode", SRC / "cfmcp_guidebook_decode.py")
    ident = _load_as(monkeypatch, "coreforged_mcp.cfmcp_identity", SRC / "cfmcp_identity.py")
    cli = _load_as(monkeypatch, "_s31_h1b_cli", SRC / "cfmcp_cli.py")
    monkeypatch.setattr(ident, "claim", lambda shard: {
        "shard": SHARD, "email_masked": "b***@example.com", "product": PRODUCT, "capabilities": []})
    monkeypatch.setattr(ident, "load_all_identities", lambda: {PRODUCT: {}})
    return cli, gb, home


class TestClaimOutput:
    def test_a_cut_off_guide_in_the_folder_is_left_alone_and_the_buyer_is_told_to_redownload(
            self, claim_cli, tmp_path, capsys):
        cli, gb, _home = claim_cli
        whole = _whole_file(gb)
        folder = tmp_path / "unzipped-product"
        before = _put(folder / "GUIDE.md", whole[: whole.rindex("<!-- /ENCRYPTED -->")])

        cli.cmd_claim(types.SimpleNamespace(shard=SHARD, force=False, path=str(folder)))

        out = capsys.readouterr().out
        assert (folder / "GUIDE.md").read_bytes() == before
        assert "look cut off or damaged and were left exactly as they are: GUIDE.md" in out
        assert "didn't match this Activation code/product" not in out, "a cut-off file is not a wrong shard"

    def test_a_plaintext_gbk_is_not_listed_as_a_file_that_failed_to_match(self, claim_cli, tmp_path, capsys):
        cli, gb, home = claim_cli
        guides_dir = home / ".coreforged" / "guides"
        _put(guides_dir / "plain.gbk", "# just text\n")
        empty = tmp_path / "cwd"
        empty.mkdir()

        cli.cmd_claim(types.SimpleNamespace(shard=SHARD, force=False, path=str(empty)))

        out = capsys.readouterr().out
        assert "plain.gbk" not in out
        assert "Skipped" not in out

    def test_the_backup_of_a_replaced_md_is_named_in_the_output(self, claim_cli, tmp_path, capsys):
        cli, gb, home = claim_cli
        guides_dir = home / ".coreforged" / "guides"
        _put(guides_dir / "notes.gbk", gb.encode_guide(INLINE_SOURCE, SHARD, PRODUCT))
        _put(guides_dir / "notes.md", "mine\n")
        empty = tmp_path / "cwd"
        empty.mkdir()

        cli.cmd_claim(types.SimpleNamespace(shard=SHARD, force=False, path=str(empty)))

        out = capsys.readouterr().out
        assert "notes.gbk -> notes.md" in out
        assert "kept as notes.md.bak" in out
