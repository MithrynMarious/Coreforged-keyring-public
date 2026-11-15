# INTENT: code does print no WARNING above a v3 guide that reads damaged (_decode_whole passes warn=False to decode_guide, DG3/code); check expects the v2 warning's words on stderr; spec says DG3/code, his ninth batch, 2026-11-14, first-hand in Sofer's session: 'Approve all six (Recommended)' and 'Use DG4 (Recommended)'. Built on proposed_154_v3's copy, which it supersedes
# INTENT: code does read a v3 file whose key check names a claimed record but whose tag fails as damaged (decode's status, and the kit folder's unzip-again line); check expects wrong_shard for it; spec says his answer of 2026-11-14, first-hand in Sofer's session, 'Yes, in 1.5.4 (Recommended)': a damaged v3 guide whose code check passes reads damaged, and v2 guides stay as they are
# INTENT: code does print locked (no Activation code on this computer opened it) in place of wrong_shard in decode's summary (WS1, WS1b; F22), and the claim lines without --shard or <activation-code> (CL3, D1b to D1e); check expects the old status word and lines; spec says his sixth batch (WS1, WS1b, D1b) and his fourth (CL3, D1d, D1e).
"""The v3 guide envelope: AES-256-GCM, keys from HKDF-SHA256, and a key check that picks the buyer's record
(LAUNCHTRAIN-266 S-08, bullet S08v3; the envelope-v3 spec, and the Magistrate's ruling of 2026-10-12).

The gateway decodes v3 and goes on decoding v2. A v3 file is v2's whole-file envelope with one more header line,
KEY-CHECK, and one AES-256-GCM blob in place of v2's token. The header values are bound into the tag as associated
data, and the key check, a second HKDF output, says which claimed record owns the file without decrypting anything.
tests/data/envelope_v3_vectors.json is the copy of the vectors the download service's tests pin too: four envelopes
computed in Python and again in Node with WebCrypto, byte for byte the same, and 15 negative cases that each name where
the v3 path and the untouched v2 path refuse them. Every shard here is made up (the vectors' own), and every case runs
under the test's scratch HOME.

Pinned here:
- the vectors file (its hash); then each vector, which the encoder reproduces with its fixed nonce and the decoder
  opens as saved, after a CRLF save and after a BOM;
- each negative case is refused at the stage it declares (parse, key-check or aead) by the v3 path and by the v2
  path, and no refusal says anything the decoder didn't already say;
- the record choice: the owner among several records in any order, never touching AES-GCM, and what a key-check
  miss and a failed tag do to _decode_whole;
- the doors: a folder holding v2 and v3 guides, a zip, `coreforged-mcp decode`, claim, the decoder run by itself;
- content after the closing marker, and one valid file's blob pasted under another's header, are refused;
- the encoder's refusals and fresh nonces, and v2 still decoding;
- the source files: no invisible BOM in the decoder, the identity module, this file or the vectors copy, and the
  identity docstring's account of how the shard is minted.
"""
import ast
import base64
import hashlib
import itertools
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from checkout_fixtures import child_env
from dam_fixtures import GATEWAY_DIR, load_guidebook_decode
from guide_cli_fixtures import load_gateway, per_section, put, run, whole_file

DATA = Path(__file__).resolve().parent / "data" / "envelope_v3_vectors.json"
VECTORS_SHA256 = "5a4bc50b1ca61a2f3713e494b528940c0167ac449c0f6e74e306c2a78d4b1a5e"
FILE = json.loads(DATA.read_bytes().decode("utf-8"))
VECTORS = {vector["name"]: vector for vector in FILE["vectors"]}
NEGATIVES = FILE["negative"]
FAILED = FILE["constants"]["failure_text"]  # the text fernet_decrypt raises for a signature that doesn't verify
SHOWN = FAILED.replace("wrong shard", "wrong Activation code")  # what the decoder prints of it, worded for the buyer

KEYRING_GUIDE = VECTORS["keyring-guide-lf"]
DAM_JOURNEY = VECTORS["dam-journey-nonascii-crlf"]
PMM_LONG = VECTORS["pmm-refinedwisdom-long"]
KEYRING_EMPTY = VECTORS["keyring-journey-empty"]  # the same buyer as KEYRING_GUIDE, so the same key check
S1, KEYRING = KEYRING_GUIDE["shard"], KEYRING_GUIDE["product"]
S2, DAM = DAM_JOURNEY["shard"], DAM_JOURNEY["product"]
S3, PMM = PMM_LONG["shard"], PMM_LONG["product"]
JOURNEY_NAME = os.path.join("journey", "02-plateforme-données.md")  # DAM_JOURNEY's source, as a path on this platform
EMPTY_NAME = os.path.join("journey", "00-empty.md")
NOT_IN_UTF8 = b"\xff\xfe a made-up guide that is not text \x80"

# What a buyer's machine can do to a file in a save, and the envelope must survive.
SAVES = {
    "as saved": lambda text: text,
    "after a CRLF save": lambda text: text.replace("\n", "\r\n"),
    "after a BOM": lambda text: "\ufeff" + text,
    "after a CRLF save and a BOM": lambda text: "\ufeff" + text.replace("\n", "\r\n"),
}


@pytest.fixture
def gmod():
    return load_guidebook_decode("_guide_envelope_v3")


def negative(name: str) -> dict:
    return next(case for case in NEGATIVES if case["name"] == name)


def blob_of(envelope: str) -> str:
    return envelope.split("\n")[5]


def with_blob(envelope: str, blob: str) -> str:
    lines = envelope.split("\n")
    lines[5] = blob
    return "\n".join(lines)


def v2_failures(gmod, capsys) -> dict:
    """What decode_guide says today, as (the text it returns, its stderr), for a v2 guide locked for another shard: the
    whole-file branch's failure, and the generic per-line pass's. A v3 file may fail in no other words."""
    capsys.readouterr()
    whole = whole_file(gmod, b"# a v2 guide\n", shard=S2, product=KEYRING).decode("utf-8")
    shown = {"whole-file": (gmod.decode_guide(whole, S1, KEYRING), capsys.readouterr().err)}
    sections = per_section(gmod, shard=S2, product=KEYRING).decode("utf-8")
    shown["section"] = (gmod.decode_guide(sections, S1, KEYRING), capsys.readouterr().err)
    assert shown["whole-file"][0] == f"[DECRYPTION FAILED — whole-file: {SHOWN}]" and shown["whole-file"][1]
    assert f"[DECRYPTION FAILED — section 1: {SHOWN}]" in shown["section"][0] and shown["section"][1]
    return shown


def spy(monkeypatch, gmod) -> list:
    """Record how far the v3 path gets: ("key-check", matched) each time it compares a key check, and ("aead", None)
    when it asks AES-GCM to decrypt. AESGCM itself is wrapped, not replaced, so a decryption is a real one."""
    from cryptography.hazmat.primitives.ciphers import aead

    events, real_check, real_aesgcm = [], gmod._v3_key_check_matches, aead.AESGCM

    def check(key_check, shard, product_slug):
        matched = real_check(key_check, shard, product_slug)
        events.append(("key-check", matched))
        return matched

    class WatchedAESGCM:
        def __init__(self, key):
            self._real = real_aesgcm(key)

        def decrypt(self, nonce, data, associated_data):
            events.append(("aead", None))
            return self._real.decrypt(nonce, data, associated_data)

    monkeypatch.setattr(gmod, "_v3_key_check_matches", check)
    monkeypatch.setattr(aead, "AESGCM", WatchedAESGCM)
    return events


def v3_stage(gmod, monkeypatch, envelope: str, shard: str, product: str) -> str:
    """Where the gateway's v3 path stops with ``envelope``: "parse" (before any key is looked at), "key-check" (the
    KEY-CHECK line is another record's, and nothing was decrypted), "aead" (the key check passed and the tag failed),
    or "opens"."""
    events = spy(monkeypatch, gmod)
    try:
        gmod.decrypt_whole_file_v3(envelope, shard, product)
    except ValueError as e:
        assert str(e) == FAILED
    else:
        return "opens"
    if not events:
        return "parse"
    if events[-1] == ("key-check", False):
        return "key-check"
    return "aead" if events[-1] == ("aead", None) else f"stopped oddly after {events}"


def v2_stage(gmod, envelope: str, shard: str, product: str) -> str:
    """What the untouched v2 path does with ``envelope``, built from v2's own pieces the way decode_guide's v2 branch
    uses them: its whole-file pattern, else the first CIPHERTEXT block, then fernet_decrypt."""
    whole_file_match = gmod.WHOLE_FILE_ENVELOPE.match(envelope)
    token = gmod._first_ciphertext(envelope)
    if token is None:
        return "v2-no-section"
    try:
        gmod.fernet_decrypt(token.encode("ascii"), gmod.derive_key(shard, product))
    except ValueError:
        return "v2-whole-file-hmac" if whole_file_match else "v2-generic-hmac"
    return "opens"


# --- the vectors ---------------------------------------------------------------------------------------------------

def test_the_vectors_file_is_the_one_both_repos_pin():
    """The download service's tests pin this hash, so the two copies can't drift apart. A checkout that turns LF into
    CRLF (core.autocrlf) is taken back first: the file holds no CR of its own, its CRs are the escape \\r in strings."""
    assert hashlib.sha256(DATA.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == VECTORS_SHA256
    assert len(FILE["vectors"]) == len(VECTORS) == 4 and len(NEGATIVES) == 15


@pytest.mark.parametrize("name", VECTORS)
def test_the_encoder_reproduces_each_vector_byte_for_byte(gmod, name):
    vector = VECTORS[name]
    plaintext = vector["plaintext"].encode("utf-8")
    assert len(plaintext) == vector["plaintext_bytes"]
    aead_key, key_check = gmod.derive_keys_v3(vector["shard"], vector["product"])
    assert (aead_key.hex(), key_check.hex()) == (vector["aead_key_hex"], vector["key_check_hex"])
    aad = gmod._aad_v3(vector["product"], vector["source"], vector["key_check_hex"], vector["watermark"])
    assert aad.hex() == vector["aad_hex"]
    envelope = gmod.encode_whole_file_v3_for_tests_only(
        plaintext, vector["shard"], vector["product"], vector["source"], bytes.fromhex(vector["nonce_hex"]))
    assert envelope == vector["envelope"]
    assert hashlib.sha256(envelope.encode("utf-8")).hexdigest() == vector["envelope_sha256"]
    assert "\r" not in envelope and not envelope.startswith("\ufeff") and not envelope.endswith("\n")


@pytest.mark.parametrize("save", SAVES)
@pytest.mark.parametrize("name", VECTORS)
def test_the_decoder_opens_each_vector_as_saved_and_after_a_crlf_save_and_a_bom(gmod, capsys, name, save):
    vector = VECTORS[name]
    saved = SAVES[save](vector["envelope"])
    assert gmod.WHOLE_FILE_ENVELOPE_V3.match(saved)
    assert gmod.decode_guide(saved, vector["shard"], vector["product"]) == vector["plaintext"]
    assert capsys.readouterr().err == ""
    assert gmod.decrypt_whole_file_v3(saved, vector["shard"], vector["product"]) == vector["plaintext"].encode("utf-8")


@pytest.mark.parametrize("name", VECTORS)
def test_the_header_values_come_from_the_parsed_lines(gmod, name):
    vector = VECTORS[name]
    parsed = gmod.WHOLE_FILE_ENVELOPE_V3.match(vector["envelope"].replace("\n", "\r\n"))
    assert (parsed.group("source"), parsed.group("key_check"), parsed.group("watermark")) == (
        vector["source"], vector["key_check_hex"], vector["watermark"])
    assert gmod.WHOLE_FILE_ENVELOPE.match(vector["envelope"]) is None, "v2's pattern never matches a v3 file"


# --- the negative cases --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("case", NEGATIVES, ids=lambda case: case["name"])
def test_a_negative_case_is_refused_at_the_stage_it_declares(gmod, monkeypatch, case):
    """The v3 path stops at the stage the case names, and the untouched v2 path gives the outcome it names. Stages
    are watched, not guessed: "parse" means no key check was compared, "key-check" that one was compared, missed, and
    AES-GCM never ran, and "aead" that the key check matched and AES-GCM refused the tag."""
    envelope, shard, product = case["envelope"], case["shard"], case["product"]
    assert v3_stage(gmod, monkeypatch, envelope, shard, product) == case["v3_path"]
    assert v2_stage(gmod, envelope, shard, product) == case["v2_path"]


@pytest.mark.parametrize("case", NEGATIVES, ids=lambda case: case["name"])
def test_a_negative_case_opens_only_where_one_of_the_paths_opens_it(gmod, capsys, case):
    """Through _decode_whole, which every door goes through: a refused file is wrong_shard with no cleartext, and
    says so in words decode_guide already used for v2. The two genuine files in the set (a v3 file given to the v2
    path and a v2 file given to the v3 path) open, each by its own path."""
    shown = v2_failures(gmod, capsys)
    decoded, status = gmod._decode_whole(case["envelope"], case["shard"], case["product"])
    err = capsys.readouterr().err
    if "opens" in (case["v3_path"], case["v2_path"]):
        assert status == "decoded" and err == ""
        assert decoded == (KEYRING_GUIDE["plaintext"] if case["v3_path"] == "opens" else "# made-up v2 guide\n")
        return
    assert (decoded, status) == (None, "wrong_shard")
    assert err in (shown["whole-file"][1], shown["section"][1]), "no new stderr line"
    text = gmod.decode_guide(case["envelope"], case["shard"], case["product"])
    capsys.readouterr()
    marker = shown["whole-file"][0] if err == shown["whole-file"][1] else f"[DECRYPTION FAILED — section 1: {SHOWN}]"
    assert marker in text, "no new failure mark"


def test_a_v3_blob_handed_straight_to_fernet_decrypt_raises_todays_valueerror(gmod):
    with pytest.raises(ValueError) as refused:
        gmod.fernet_decrypt(blob_of(KEYRING_GUIDE["envelope"]).encode("ascii"), gmod.derive_key(S1, KEYRING))
    assert str(refused.value) == FAILED
    with pytest.raises(ValueError) as v3_refused:
        gmod.decrypt_whole_file_v3(KEYRING_GUIDE["envelope"], S2, KEYRING)
    assert str(v3_refused.value) == str(refused.value), "one text for every way a file fails to open"


@pytest.mark.parametrize("blob,why", [
    ("A" * 41, "41 characters, not a multiple of 4"),
    (blob_of(KEYRING_GUIDE["envelope"])[:-1], "the real blob with its last character cut"),
    (base64.urlsafe_b64encode(bytes(27)).decode("ascii"), "27 bytes, one short of a nonce and a tag"),
], ids=["41-characters", "last-character-cut", "27-bytes"])
def test_a_blob_that_is_not_base64url_of_a_nonce_and_a_tag_is_refused_before_any_key_is_looked_at(
        gmod, monkeypatch, capsys, blob, why):
    broken = with_blob(KEYRING_GUIDE["envelope"], blob)
    assert gmod.WHOLE_FILE_ENVELOPE_V3.match(broken), "the pattern takes it; the blob checks refuse it"
    assert v3_stage(gmod, monkeypatch, broken, S1, KEYRING) == "parse", why
    assert gmod._decode_whole(broken, S1, KEYRING) == (None, "wrong_shard")
    assert "WARNING: whole-file decryption failed" in capsys.readouterr().err


def test_a_blob_in_the_standard_alphabet_is_not_a_v3_blob(gmod):
    blob = blob_of(PMM_LONG["envelope"])
    assert "-" in blob or "_" in blob, "the long vector's blob uses the url-safe characters"
    standard = blob.replace("-", "+", 1) if "-" in blob else blob.replace("_", "/", 1)
    assert gmod.WHOLE_FILE_ENVELOPE_V3.match(with_blob(PMM_LONG["envelope"], standard)) is None


def test_a_cut_off_v3_file_is_damaged(gmod):
    envelope = KEYRING_GUIDE["envelope"]
    assert gmod._decode_whole(envelope, S1, KEYRING) == (KEYRING_GUIDE["plaintext"], "decoded")
    cut_before_the_end = envelope[: envelope.rindex("<!-- /ENCRYPTED -->")]
    cut_inside_the_ciphertext = envelope[: envelope.index("<!-- /CIPHERTEXT:1 -->")]
    for cut in (cut_before_the_end, cut_inside_the_ciphertext):
        assert gmod._decode_whole(cut, S1, KEYRING) == (None, "damaged")


def test_a_v3_envelope_counts_as_one_complete_section_whatever_the_pairing_pass_says(gmod, monkeypatch):
    """_decode_whole takes a v3 envelope the way it takes v2's: one section, complete, without asking _section_check. A
    well-formed one passes that pass too, so only a pass that says otherwise shows it isn't consulted."""
    monkeypatch.setattr(gmod, "_section_check", lambda source: (0, "made up for this test"))
    assert gmod._decode_whole(KEYRING_GUIDE["envelope"], S1, KEYRING) == (KEYRING_GUIDE["plaintext"], "decoded")
    assert gmod._decode_whole(negative("v2-file-to-v3-path")["envelope"], S1, KEYRING)[1] == "decoded"
    neither = "not an envelope\n<!-- CIPHERTEXT:1 -->\nx\n<!-- /CIPHERTEXT:1 -->"
    assert gmod._decode_whole(neither, S1, KEYRING)[1] == "damaged", "the patched pass is the one a non-envelope meets"


def _swap(envelope: str, old: str, new: str) -> str:
    assert old in envelope and old != new
    return envelope.replace(old, new)


def _resized(line: str, delta: int) -> str:
    """A header line that ends in a hex value and " -->", with the value one character shorter (-1) or longer (+1)."""
    value = line[: -len(" -->")]
    return (value[:-1] if delta < 0 else value + "0") + " -->"


KEY_CHECK_LINE = f"<!-- KEY-CHECK: {KEYRING_GUIDE['key_check_hex']} -->"
WATERMARK_LINE = f"<!-- WATERMARK: {KEYRING_GUIDE['watermark']} -->"
STRICT = {
    "an upper-case key check": lambda e: _swap(e, KEY_CHECK_LINE, KEY_CHECK_LINE.upper()),
    "a key check of 63 characters": lambda e: _swap(e, KEY_CHECK_LINE, _resized(KEY_CHECK_LINE, -1)),
    "a key check of 65 characters": lambda e: _swap(e, KEY_CHECK_LINE, _resized(KEY_CHECK_LINE, +1)),
    "an upper-case watermark": lambda e: _swap(e, WATERMARK_LINE, WATERMARK_LINE.upper()),
    "a watermark of 15 characters": lambda e: _swap(e, WATERMARK_LINE, _resized(WATERMARK_LINE, -1)),
    "a watermark of 17 characters": lambda e: _swap(e, WATERMARK_LINE, _resized(WATERMARK_LINE, +1)),
    "a no-break space after the last line": lambda e: e + "\u00a0",
    "a U+FEFF after the last line": lambda e: e + "\ufeff",
    "a blank line before the ciphertext": lambda e: _swap(e, "<!-- CIPHERTEXT:1 -->\n", "<!-- CIPHERTEXT:1 -->\n\n"),
}


@pytest.mark.parametrize("what", STRICT)
def test_the_pattern_is_strict_about_values_and_tail_and_decode_refuses_what_it_rejects(gmod, capsys, what):
    broken = STRICT[what](KEYRING_GUIDE["envelope"])
    assert gmod.WHOLE_FILE_ENVELOPE_V3.match(broken) is None
    assert "[DECRYPTION FAILED" in gmod.decode_guide(broken, S1, KEYRING)
    capsys.readouterr()


def test_the_tail_tolerates_spaces_tabs_and_line_breaks_and_nothing_else(gmod):
    envelope = KEYRING_GUIDE["envelope"]
    for tail in ("\n", " \t\r\n\n", "   "):
        assert gmod.decode_guide(envelope + tail, S1, KEYRING) == KEYRING_GUIDE["plaintext"]


@pytest.mark.parametrize("append,status", [
    (lambda e: e + " and some words", "damaged"),
    (lambda e: e + "\n## An appended section\nWritten by someone else.\n", "wrong_shard"),
    (lambda e: e + "\n" + DAM_JOURNEY["envelope"], "wrong_shard"),
], ids=["words-on-the-closing-markers-line", "a-plaintext-section-after-it", "a-second-envelope-after-it"])
def test_content_after_the_closing_marker_beyond_whitespace_is_refused(gmod, capsys, append, status):
    """CipherWard's V-6: the pattern ends in [ \\t\\r\\n]*\\Z, so only whitespace may follow <!-- /ENCRYPTED -->. A file
    with anything else after it is not a v3 envelope. It doesn't open, with the right record or among the claimed
    ones, and the marker pairing pass sorts it into damaged (a closing marker it can't read) or wrong_shard."""
    appended = append(KEYRING_GUIDE["envelope"])
    assert gmod.WHOLE_FILE_ENVELOPE_V3.match(appended) is None
    assert "[DECRYPTION FAILED" in gmod.decode_guide(appended, S1, KEYRING)
    assert gmod._decode_whole(appended, S1, KEYRING) == (None, status)
    assert gmod._decode_whole(appended, S1, KEYRING, choices=[(S2, DAM), (S1, KEYRING)]) == (None, status)
    assert gmod._opener(appended, [(S1, KEYRING)]) is None, "and no claimed record owns it"
    capsys.readouterr()


SWAPS = [
    pytest.param(KEYRING_GUIDE, KEYRING_EMPTY, (S1, KEYRING), "aead", id="same-buyer-another-file"),
    pytest.param(KEYRING_EMPTY, KEYRING_GUIDE, (S1, KEYRING), "aead", id="same-buyer-the-other-way"),
    pytest.param(KEYRING_GUIDE, DAM_JOURNEY, (S1, KEYRING), "aead", id="another-buyers-blob-the-headers-record"),
    pytest.param(KEYRING_GUIDE, DAM_JOURNEY, (S2, DAM), "key-check", id="another-buyers-blob-the-blobs-record"),
    pytest.param(DAM_JOURNEY, KEYRING_GUIDE, (S2, DAM), "aead", id="the-same-two-swapped-the-headers-record"),
    pytest.param(DAM_JOURNEY, KEYRING_GUIDE, (S1, KEYRING), "key-check", id="the-same-two-swapped-the-blobs-record"),
    pytest.param(KEYRING_GUIDE, PMM_LONG, (S1, KEYRING), "aead", id="a-long-blob-from-another-product"),
]


@pytest.mark.parametrize("header,blob,record,stage", SWAPS)
def test_a_blob_swapped_between_two_valid_files_fails(gmod, monkeypatch, capsys, header, blob, record, stage):
    """CipherWard's V-6, the cut-and-paste case: one valid file's blob under another valid file's header. The result
    is a well-formed envelope, so only the keys and the tag can refuse it. Between one buyer's files the Source line
    differs, so the associated data does. Between two buyers' files the key check differs: tried with the header's
    record it passes and the tag fails, and tried with the blob's record it misses."""
    pasted = with_blob(header["envelope"], blob_of(blob["envelope"]))
    assert gmod.WHOLE_FILE_ENVELOPE_V3.match(pasted)
    assert v3_stage(gmod, monkeypatch, pasted, *record) == stage
    assert "[DECRYPTION FAILED" in gmod.decode_guide(pasted, *record)
    assert gmod._decode_whole(pasted, *record) == (None, "wrong_shard")
    capsys.readouterr()


def test_a_blob_swapped_between_files_this_module_encoded_fails_unless_every_bound_value_is_the_same(gmod, capsys):
    """The tag binds the product, the source, the key check and the watermark. Two of one buyer's files with different
    sources can't trade blobs. Two with the same source can, because nothing else tells them apart: the associated
    data holds no package version (CipherWard's V-7). The control shows the refusals are down to the bound values."""
    first = gmod.encode_whole_file_v3(b"first\n", S1, KEYRING, "journey/01-first.md")
    second = gmod.encode_whole_file_v3(b"second\n", S1, KEYRING, "journey/02-second.md")
    same_source = gmod.encode_whole_file_v3(b"older text\n", S1, KEYRING, "journey/01-first.md")
    assert gmod.decode_guide(first, S1, KEYRING) == "first\n" and gmod.decode_guide(second, S1, KEYRING) == "second\n"
    assert gmod.decode_guide(with_blob(first, blob_of(second)), S1, KEYRING).startswith("[DECRYPTION FAILED")
    assert gmod.decode_guide(with_blob(second, blob_of(first)), S1, KEYRING).startswith("[DECRYPTION FAILED")
    capsys.readouterr()
    assert gmod.decode_guide(with_blob(first, blob_of(same_source)), S1, KEYRING) == "older text\n"


def test_a_tag_that_verifies_over_bytes_that_are_not_utf8_opens_as_bytes_and_fails_as_text(gmod, capsys):
    """v2 decodes its plaintext as UTF-8 inside the same try, so the v3 branch does too: the failure mark and the exit
    status are the ones an undecryptable file gets, and the file is reported as wrong_shard. A new download can't fix
    that, because the guide's own bytes are the problem (the comment in decode_guide says so)."""
    envelope = gmod.encode_whole_file_v3(NOT_IN_UTF8, S1, KEYRING, "journey/03-bytes.md")
    assert gmod.decrypt_whole_file_v3(envelope, S1, KEYRING) == NOT_IN_UTF8
    shown = gmod.decode_guide(envelope, S1, KEYRING)
    assert shown.startswith("[DECRYPTION FAILED — whole-file: ") and "UnicodeDecodeError" in shown
    assert gmod._decode_whole(envelope, S1, KEYRING) == (None, "wrong_shard")
    assert "WARNING: whole-file decryption failed" in capsys.readouterr().err


# --- choosing the record -------------------------------------------------------------------------------------------

def refuse_aesgcm(monkeypatch):
    from cryptography.hazmat.primitives.ciphers import aead

    class NoAESGCM:
        def __init__(self, *args, **kwargs):
            raise AssertionError("AES-GCM was asked for something while a record was being chosen")

    monkeypatch.setattr(aead, "AESGCM", NoAESGCM)


@pytest.mark.parametrize("name", VECTORS)
def test_the_owner_is_chosen_among_several_records_in_any_order_and_aesgcm_is_never_called(gmod, monkeypatch, name):
    vector = VECTORS[name]
    owner = (vector["shard"], vector["product"])
    others = [(S2, DAM), (S3, PMM), (S1, PMM), (S3, KEYRING)]  # strangers, and the owner's shard under another product
    records = [owner] + [record for record in others if record != owner]
    refuse_aesgcm(monkeypatch)
    for order in itertools.permutations(records):
        assert gmod._opener(vector["envelope"], list(order)) == owner
        assert gmod.pick_identity_for(vector["envelope"], list(order)) == owner
    strangers = [record for record in records if record != owner]
    assert gmod._opener(vector["envelope"], strangers) is None
    assert gmod.pick_identity_for(vector["envelope"], strangers) == strangers[0], "none opens it: the first, as for v2"
    assert gmod._decode_whole(vector["envelope"], *strangers[0], choices=strangers) == (None, "wrong_shard")
    with pytest.raises(AssertionError, match="AES-GCM was asked"):  # the patch bites: decrypting does reach AES-GCM
        gmod.decrypt_whole_file_v3(vector["envelope"], *owner)


@pytest.mark.parametrize("save", SAVES)
def test_the_record_is_chosen_the_same_way_after_a_crlf_save_and_a_bom(gmod, save):
    saved = SAVES[save](DAM_JOURNEY["envelope"])
    assert gmod._opener(saved, [(S1, KEYRING), (S2, DAM)]) == (S2, DAM)


def test_a_key_check_miss_is_wrong_shard_with_nothing_on_stderr(gmod, capsys):
    claimed = [(S2, DAM), (S3, PMM)]  # neither owns the KeyRing guide
    assert gmod._decode_whole(KEYRING_GUIDE["envelope"], *claimed[0], choices=claimed) == (None, "wrong_shard")
    assert capsys.readouterr().err == ""


def test_a_failed_tag_is_damaged_with_nothing_on_stderr(gmod, capsys):
    v2_failures(gmod, capsys)  # v2 still prints its WARNING
    claimed = [(S2, DAM), (S1, KEYRING)]  # the key check names the KeyRing record; its tag then fails
    for name in ("tampered-ciphertext", "tampered-source", "truncated-tag"):
        assert gmod._decode_whole(negative(name)["envelope"], *claimed[0], choices=claimed) == (None, "damaged")
        assert capsys.readouterr().err == "", name


def test_an_explicit_shard_that_misses_the_key_check_warns_as_v2_does(gmod, capsys):
    shown = v2_failures(gmod, capsys)
    assert gmod._decode_whole(KEYRING_GUIDE["envelope"], S2, KEYRING) == (None, "wrong_shard")
    assert capsys.readouterr().err == shown["whole-file"][1]
    assert gmod.decode_guide(KEYRING_GUIDE["envelope"], S2, KEYRING) == shown["whole-file"][0]


# --- the doors -----------------------------------------------------------------------------------------------------

def test_a_folder_holding_a_v2_guide_and_v3_guides_decodes_all_of_them_in_place(gmod, tmp_path, capsys):
    folder = tmp_path / "unzipped"
    v2_guide = negative("v2-file-to-v3-path")["envelope"]
    put(folder / "GUIDE.md", v2_guide.encode("utf-8"))
    put(folder / JOURNEY_NAME, SAVES["after a CRLF save"](DAM_JOURNEY["envelope"]).encode("utf-8"))
    put(folder / EMPTY_NAME, SAVES["after a BOM"](KEYRING_EMPTY["envelope"]).encode("utf-8"))
    stranger = put(folder / "journey" / "03-other.md", PMM_LONG["envelope"].encode("utf-8"))
    put(folder / "LEXICON.md", b"# Never locked\n")
    claimed = [(S2, DAM), (S1, KEYRING)]

    results = gmod.decode_path(str(folder), *claimed[0], choices=claimed)

    assert {result["file"]: result["status"] for result in results} == {
        "GUIDE.md": "decoded", JOURNEY_NAME: "decoded", EMPTY_NAME: "decoded",
        os.path.join("journey", "03-other.md"): "wrong_shard"}
    assert (folder / "GUIDE.md").read_bytes() == b"# made-up v2 guide\n"
    assert (folder / JOURNEY_NAME).read_bytes() == DAM_JOURNEY["plaintext"].encode("utf-8"), "CRLF and non-ASCII kept"
    assert (folder / EMPTY_NAME).read_bytes() == b""
    assert (folder / "journey" / "03-other.md").read_bytes() == stranger, "no claimed record opens it: left as it was"
    assert capsys.readouterr().err == "", "and no WARNING for it"


def test_a_zip_with_v3_entries_is_rewritten_in_place(gmod, tmp_path, capsys):
    archive = tmp_path / "product.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.comment = b"made up"
        z.writestr("GUIDE.md", KEYRING_GUIDE["envelope"])
        z.writestr("journey/02-plateforme-données.md", SAVES["after a CRLF save"](DAM_JOURNEY["envelope"]))
        z.writestr("journey/03-other.md", PMM_LONG["envelope"])
        z.writestr("AGENTS.md", "# Never locked\n")
    claimed = [(S1, KEYRING), (S2, DAM)]

    results = gmod.decode_path(str(archive), *claimed[0], choices=claimed)

    assert {result["file"]: result["status"] for result in results} == {
        "GUIDE.md": "decoded", "journey/02-plateforme-données.md": "decoded", "journey/03-other.md": "wrong_shard"}
    with zipfile.ZipFile(archive) as z:
        assert z.comment == b"made up"
        assert z.read("GUIDE.md") == KEYRING_GUIDE["plaintext"].encode("utf-8")
        assert z.read("journey/02-plateforme-données.md") == DAM_JOURNEY["plaintext"].encode("utf-8")
        assert z.read("journey/03-other.md") == PMM_LONG["envelope"].encode("utf-8")
        assert z.read("AGENTS.md") == b"# Never locked\n"
    assert capsys.readouterr().err == ""


def test_the_guidebooks_folder_pass_decodes_a_v3_gbk_with_the_record_that_opens_it(gmod, tmp_path, monkeypatch):
    guides = tmp_path / "guides"
    put(guides / "keyring.gbk", KEYRING_GUIDE["envelope"].encode("utf-8"))
    put(guides / "dam.gbk", DAM_JOURNEY["envelope"].encode("utf-8"))
    put(guides / "pmm.gbk", PMM_LONG["envelope"].encode("utf-8"))
    monkeypatch.setattr(gmod, "GUIDES_DIR", str(guides))

    results = gmod.auto_decode_guides(S1, KEYRING, choices=[(S1, KEYRING), (S2, DAM)])

    assert {result["file"]: result["status"] for result in results} == {
        "dam.gbk": "decoded", "keyring.gbk": "decoded", "pmm.gbk": "wrong_shard"}
    assert (guides / "keyring.md").read_bytes() == KEYRING_GUIDE["plaintext"].encode("utf-8")
    assert (guides / "dam.md").read_bytes() == DAM_JOURNEY["plaintext"].encode("utf-8")
    assert not (guides / "pmm.md").exists()


NAMED = ("--shard", S1, "--product", KEYRING)


@pytest.fixture
def gateway(monkeypatch):
    return load_gateway(monkeypatch, product=KEYRING)


def claimed(gateway, **products):
    """identity.json as claim leaves it, with a made-up shard for each product named."""
    put(gateway.home / ".coreforged" / "identity.json",
        json.dumps({"products": {slug: {"shard": shard} for slug, shard in products.items()}}).encode("utf-8"))


def test_decode_of_a_v3_file_writes_its_cleartext_to_stdout_exactly(gateway, monkeypatch, capsys, tmp_path):
    for vector, args in ((KEYRING_GUIDE, NAMED), (DAM_JOURNEY, ("--shard", S2, "--product", DAM))):
        path = tmp_path / "guide.gbk"
        put(path, vector["envelope"].encode("utf-8"))
        code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), *args)
        assert (code, err) == (0, ""), vector["name"]
        assert out.encode("utf-8") == vector["plaintext"].encode("utf-8"), "CRLF, non-ASCII, no last newline: kept"


def test_decode_of_a_v3_file_with_the_wrong_shard_exits_1_in_the_words_it_used_for_v2(
        gateway, monkeypatch, capsys, tmp_path):
    shown = v2_failures(gateway.decode, capsys)
    path = tmp_path / "guide.gbk"
    put(path, KEYRING_GUIDE["envelope"].encode("utf-8"))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), "--shard", S2, "--product", KEYRING)
    assert code == 1
    assert (out, err) == shown["whole-file"]


def test_decode_picks_the_claimed_record_a_v3_file_names(gateway, monkeypatch, capsys, tmp_path):
    claimed(gateway, **{KEYRING: S1, DAM: S2})
    path = tmp_path / "guide.gbk"
    put(path, DAM_JOURNEY["envelope"].encode("utf-8"))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path))
    assert (code, err) == (0, "")
    assert out.encode("utf-8") == DAM_JOURNEY["plaintext"].encode("utf-8")


def test_decode_of_a_folder_with_a_v2_and_a_v3_guide_decrypts_both(gateway, monkeypatch, capsys, tmp_path):
    folder = tmp_path / "unzipped"
    put(folder / "GUIDE.md", negative("v2-file-to-v3-path")["envelope"].encode("utf-8"))
    put(folder / EMPTY_NAME, KEYRING_EMPTY["envelope"].encode("utf-8"))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), *NAMED)
    assert (code, err) == (0, "")
    assert out == f"Decrypted 2 of 2 file(s):\n  GUIDE.md: decoded\n  {EMPTY_NAME}: decoded\n"
    assert (folder / "GUIDE.md").read_bytes() == b"# made-up v2 guide\n"


def test_decode_of_a_folder_exits_1_for_a_v3_guide_locked_for_another_product(gateway, monkeypatch, capsys, tmp_path):
    folder = tmp_path / "unzipped"
    put(folder / "GUIDE.md", KEYRING_GUIDE["envelope"].encode("utf-8"))
    before = put(folder / JOURNEY_NAME, DAM_JOURNEY["envelope"].encode("utf-8"))
    code, out, _ = run(gateway, monkeypatch, capsys, "decode", str(folder), *NAMED)
    assert code == 1
    assert out == f"Decrypted 1 of 2 file(s):\n  GUIDE.md: decoded\n  {JOURNEY_NAME}: locked (the Activation code you typed didn't open it)\n"
    assert (folder / JOURNEY_NAME).read_bytes() == before


def test_claim_decrypts_a_v3_guide_in_place_and_skips_another_products_without_a_warning(
        gateway, monkeypatch, capsys, tmp_path):
    kit = tmp_path / "CF_KeyRing_V_1_4_0"
    put(kit / "GUIDE.md", KEYRING_GUIDE["envelope"].encode("utf-8"))
    before = put(kit / JOURNEY_NAME, DAM_JOURNEY["envelope"].encode("utf-8"))
    code, out, err = run(gateway, monkeypatch, capsys, "claim", S1, cwd=kit)
    assert code == 0, err
    assert "Decrypted 1 file(s)" in out and "Skipped 1 file(s) that didn't match this Activation code/product" in out
    assert (kit / "GUIDE.md").read_bytes() == KEYRING_GUIDE["plaintext"].encode("utf-8")
    assert (kit / JOURNEY_NAME).read_bytes() == before
    assert "WARNING" not in err and "WARNING" not in out


def test_claim_decodes_a_v3_gbk_in_the_guides_folder(gateway, monkeypatch, capsys, tmp_path):
    guides = gateway.home / ".coreforged" / "guides"
    put(guides / "keyring.gbk", KEYRING_GUIDE["envelope"].encode("utf-8"))
    elsewhere = tmp_path / "somewhere"
    elsewhere.mkdir()
    code, out, err = run(gateway, monkeypatch, capsys, "claim", S1, "--path", str(elsewhere))
    assert code == 0, err
    assert "keyring.gbk -> keyring.md" in out
    assert (guides / "keyring.md").read_bytes() == KEYRING_GUIDE["plaintext"].encode("utf-8")


@pytest.mark.parametrize("shard,product,expected", [(S2, DAM, 0), (S1, KEYRING, 1)],
                         ids=["the record it was locked for", "another record"])
def test_the_decoder_run_by_itself_opens_a_v3_file_and_exits_1_when_it_does_not(tmp_path, shard, product, expected):
    """A child process, so the import of `cryptography` and the bytes written to stdout are the real ones."""
    home = tmp_path / "home"
    home.mkdir()
    path = tmp_path / "guide.gbk"
    put(path, DAM_JOURNEY["envelope"].encode("utf-8"))
    proc = subprocess.run([sys.executable, "-m", "coreforged_mcp.cfmcp_guidebook_decode", str(path), shard, product],
                          env=child_env(home), capture_output=True, timeout=120)
    assert proc.returncode == expected, proc.stderr
    if expected == 0:
        assert proc.stdout == DAM_JOURNEY["plaintext"].encode("utf-8") and proc.stderr == b""
    else:
        assert b"[DECRYPTION FAILED" in proc.stdout
        assert b"Check that the Activation code and product slug are correct." in proc.stderr


# --- the encoder ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("product,source,nonce", [
    (KEYRING, "journey/a\nb.md", None), (KEYRING, "journey/a\rb.md", None), (KEYRING, "journey/a-->b.md", None),
    (KEYRING, "", None), ("bad\nslug", "KeyRing_Guide.md", None), ("bad\rslug", "KeyRing_Guide.md", None),
    ("", "KeyRing_Guide.md", None), (KEYRING, "KeyRing_Guide.md", bytes(11)), (KEYRING, "KeyRing_Guide.md", bytes(13)),
    (KEYRING, "KeyRing_Guide.md", b""),
], ids=["LF-in-source", "CR-in-source", "arrow-in-source", "empty-source", "LF-in-product", "CR-in-product",
        "empty-product", "11-byte-nonce", "13-byte-nonce", "empty-nonce"])
def test_the_encoder_refuses_what_it_cannot_write_on_one_line(gmod, product, source, nonce):
    with pytest.raises(ValueError):
        if nonce is None:  # the production encoder takes none
            gmod.encode_whole_file_v3(b"x", S1, product, source)
        else:
            gmod.encode_whole_file_v3_for_tests_only(b"x", S1, product, source, nonce)


def test_each_encoding_draws_a_fresh_nonce_and_a_given_nonce_is_used(gmod, monkeypatch):
    first = gmod.encode_whole_file_v3(b"same", S1, KEYRING, "KeyRing_Guide.md")
    second = gmod.encode_whole_file_v3(b"same", S1, KEYRING, "KeyRing_Guide.md")
    assert first != second
    assert gmod.decode_guide(first, S1, KEYRING) == gmod.decode_guide(second, S1, KEYRING) == "same"
    assert len(base64.urlsafe_b64decode(blob_of(first))) == 12 + len(b"same") + 16
    monkeypatch.setattr(gmod.os, "urandom", lambda n: bytes(range(n)))
    drawn = gmod.encode_whole_file_v3(b"same", S1, KEYRING, "KeyRing_Guide.md")
    assert drawn == gmod.encode_whole_file_v3_for_tests_only(b"same", S1, KEYRING, "KeyRing_Guide.md", bytes(range(12)))


def test_two_files_for_one_buyer_never_share_a_nonce_and_both_open(gmod, monkeypatch):
    """Gauge's M1: with no nonce passed, every call draws its own 12 bytes from os.urandom, and nothing is reused or
    kept per record. One key (a shard and product) seals all of a buyer's files, and a nonce repeated under one key
    breaks GCM."""
    def nonce_of(envelope):
        return base64.urlsafe_b64decode(blob_of(envelope))[:12]

    first = gmod.encode_whole_file_v3(b"first guide\n", S1, KEYRING, "journey/01-first.md")
    second = gmod.encode_whole_file_v3(b"second guide\n", S1, KEYRING, "journey/02-second.md")
    assert len(nonce_of(first)) == 12 and nonce_of(first) != nonce_of(second)
    assert gmod.decode_guide(first, S1, KEYRING) == "first guide\n"
    assert gmod.decode_guide(second, S1, KEYRING) == "second guide\n"

    drawn, real_urandom = [], os.urandom

    def watched(count):
        drawn.append(count)
        return real_urandom(count)

    monkeypatch.setattr(gmod.os, "urandom", watched)
    many = [gmod.encode_whole_file_v3(b"same", S1, KEYRING, "KeyRing_Guide.md") for _ in range(200)]
    assert drawn == [12] * 200, "one fresh draw of 12 bytes for each file"
    assert len({nonce_of(envelope) for envelope in many}) == 200
    assert all(gmod.decode_guide(envelope, S1, KEYRING) == "same" for envelope in many[:5])


# --- v2 still decodes ----------------------------------------------------------------------------------------------

def test_an_old_v2_whole_file_fixture_still_decodes(gmod, capsys):
    """The v2 file in the vectors was made by the designer's own v2 encoder, with a fixed IV and clock: not by this
    module."""
    old = negative("v2-file-to-v3-path")
    assert gmod.WHOLE_FILE_ENVELOPE.match(old["envelope"]) and not gmod.WHOLE_FILE_ENVELOPE_V3.match(old["envelope"])
    assert gmod.decode_guide(old["envelope"], old["shard"], old["product"]) == "# made-up v2 guide\n"
    assert gmod._decode_whole(old["envelope"], old["shard"], old["product"]) == ("# made-up v2 guide\n", "decoded")
    assert gmod._opener(old["envelope"], [(S2, DAM), (S1, KEYRING)]) == (S1, KEYRING)
    assert capsys.readouterr().err == ""


def test_v2_whole_file_and_per_section_guides_still_decode_beside_v3(gmod, capsys):
    guide = b"# Made-up guide\n\nThe first step.\n"
    assert gmod.decode_guide(whole_file(gmod, guide, shard=S1, product=KEYRING).decode("utf-8"), S1, KEYRING) \
        == guide.decode("utf-8")
    sectioned = per_section(gmod, shard=S1, product=KEYRING).decode("utf-8")
    assert "The locked step, made up." in gmod.decode_guide(sectioned, S1, KEYRING)
    assert gmod._opener(sectioned, [(S2, DAM), (S1, KEYRING)]) == (S1, KEYRING)
    assert capsys.readouterr().err == ""


# --- the source files ----------------------------------------------------------------------------------------------

def test_no_invisible_byte_order_mark_is_in_the_files_this_change_touches(gmod):
    """The optional BOM in WHOLE_FILE_ENVELOPE_V3 is written as the six ASCII characters of an escape (a backslash, then
    u, f, e, f, f), never as the character itself (CipherWard's V-5). A literal U+FEFF is invisible in review, dropped
    by some editors and tools, and flagged by hidden-text warnings. Checked by bytes and by code point in the
    decoder, the identity module, this file and the vectors copy, so a later edit can't slip one in. The escape and
    the character are built from numbers here so that this file holds neither."""
    escape = chr(92) + "ufeff"
    decoder = GATEWAY_DIR / "cfmcp_guidebook_decode.py"
    for path in (decoder, GATEWAY_DIR / "cfmcp_identity.py", Path(__file__), DATA):
        raw = path.read_bytes()
        assert bytes([0xEF, 0xBB, 0xBF]) not in raw, f"{path.name} holds the bytes of a literal U+FEFF"
        assert chr(0xFEFF) not in raw.decode("utf-8"), path.name
    assert decoder.read_text(encoding="utf-8").count(escape) == 1, "spelled once, in the pattern"
    assert escape in gmod.WHOLE_FILE_ENVELOPE_V3.pattern and chr(0xFEFF) not in gmod.WHOLE_FILE_ENVELOPE_V3.pattern


def test_the_identity_docstring_says_the_shard_is_a_keyed_hmac_and_names_no_secret_or_site_file():
    """The shard is minted on the server as an HMAC-SHA256 under a secret that stays there. The module once called it a
    plain hash of the license key, email and product, and the spec quoted that (CipherWard's V-1). A wheel module names
    neither the secret's variable nor a file of the site."""
    source = (GATEWAY_DIR / "cfmcp_identity.py").read_text(encoding="utf-8")
    doc = ast.get_docstring(ast.parse(source))
    assert "HMAC-SHA256 of email:license_key:product_slug" in doc and "server" in doc
    assert "SHA-256 hash" not in doc
    assert re.search(r"[A-Z][A-Z_]*SECRET[A-Z_]*", doc) is None, "no secret's variable name"
    assert re.search(r"\b\w+\.ts\b|_shared", doc) is None, "no file of the site"
