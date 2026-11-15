# INTENT: code does print 'WARNING: whole-file decryption failed — wrong Activation code or corrupted file. Check that the Activation code and product slug are correct.' for a v2 and a v3 whole-file guide; check expects the reason to open with 'Decryption failed — ' as well; spec says DG3b, his ninth batch, 2026-11-14, first-hand in Sofer's session: 'Approve all six (Recommended)' and 'Use DG4 (Recommended)'
"""The decode failure warning ends its first sentence with one full stop (1.4.1, S-100).

fernet_decrypt's failure text, "Decryption failed — wrong shard or corrupted file.", already ends in a full stop, and the
warning put another after it: "...corrupted file.. Check that the shard and product slug are correct." Both whole-file
branches said it that way, the v2 envelope's and the v3 envelope's. Now each says the failure's own text and then one full
stop, whether or not that text ended in one. Nothing else in the sentence changes, and neither does the text returned in
place of the guide.
"""
import pytest

from dam_fixtures import load_guidebook_decode
from guide_cli_fixtures import OTHER_SHARD, PRODUCT, SHARD, per_section, whole_file

FAILED = "Decryption failed — wrong Activation code or corrupted file."
CHECK = "Check that the Activation code and product slug are correct."
REASON = "wrong Activation code or corrupted file."  # what the WARNING says, without the decoder's own opening
# A v2 whole-file envelope whose ciphertext is three characters: base64 raises "Incorrect padding", which has no full stop.
BAD_PADDING = "\n".join([
    "<!-- GUIDEBOOK-FORMAT: afm-journey v2 -->", "<!-- ENCRYPTED: shard-required -->",
    "<!-- Source: GUIDE.md — whole-file encrypted for per-buyer delivery -->", "<!-- CIPHERTEXT:1 -->", "abc",
    "<!-- /CIPHERTEXT:1 -->", "<!-- WATERMARK: 0123456789abcdef -->", "<!-- /ENCRYPTED -->"])


@pytest.fixture
def gmod():
    return load_guidebook_decode("_s100_warning_full_stop")


def _warning(gmod, capsys, source: str) -> tuple[str, str]:
    capsys.readouterr()
    returned = gmod.decode_guide(source, SHARD, PRODUCT)
    return returned, capsys.readouterr().err


def test_the_v2_whole_file_warning_has_one_full_stop(gmod, capsys):
    source = whole_file(gmod, b"# a guide\n", shard=OTHER_SHARD).decode("utf-8")
    returned, err = _warning(gmod, capsys, source)
    assert err == f"WARNING: whole-file decryption failed — {REASON} {CHECK}\n"
    assert returned == f"[DECRYPTION FAILED — whole-file: {FAILED}]"


def test_the_v3_whole_file_warning_has_one_full_stop(gmod, capsys):
    source = gmod.encode_whole_file_v3(b"# a guide\n", OTHER_SHARD, PRODUCT, "GUIDE.md")
    returned, err = _warning(gmod, capsys, source)
    assert err == f"WARNING: whole-file decryption failed — {REASON} {CHECK}\n"
    assert returned == f"[DECRYPTION FAILED — whole-file: {FAILED}]"


def test_a_failure_whose_text_has_no_full_stop_still_gets_exactly_one(gmod, capsys):
    returned, err = _warning(gmod, capsys, BAD_PADDING)
    assert err == f"WARNING: whole-file decryption failed — Incorrect padding. {CHECK}\n"
    assert returned == "[DECRYPTION FAILED — whole-file: binascii.Error]"


def test_the_section_warning_is_as_it_was(gmod, capsys):
    source = per_section(gmod, shard=OTHER_SHARD).decode("utf-8")
    returned, err = _warning(gmod, capsys, source)
    assert err == f"WARNING: 1 section(s) failed to decrypt. {CHECK}\n"
    assert f"[DECRYPTION FAILED — section 1: {FAILED}]" in returned


@pytest.mark.parametrize("kind", ["v2", "v3", "padding", "sections"])
def test_no_warning_has_a_doubled_full_stop(gmod, capsys, kind):
    sources = {
        "v2": lambda: whole_file(gmod, b"x", shard=OTHER_SHARD).decode("utf-8"),
        "v3": lambda: gmod.encode_whole_file_v3(b"x", OTHER_SHARD, PRODUCT, "GUIDE.md"),
        "padding": lambda: BAD_PADDING,
        "sections": lambda: per_section(gmod, shard=OTHER_SHARD).decode("utf-8"),
    }
    _, err = _warning(gmod, capsys, sources[kind]())
    assert err and ".." not in err
