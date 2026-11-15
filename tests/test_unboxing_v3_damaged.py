# INTENT: code does print a damaged guide in decode's summary as 'damaged (unzip the kit again into the same folder and replace the files when asked)'; check expects the bare word 'damaged'; spec says DG4, his ninth batch, 2026-11-14, first-hand in Sofer's session: 'Approve all six (Recommended)' and 'Use DG4 (Recommended)'
"""A v3 guide whose key check names a claimed record but whose tag fails is damaged, as a sectioned guide a record half opens is.

_decode_whole, given the claimed codes (`choices`), found the record a v3 file's KEY-CHECK names and then called a failed tag
"wrong_shard", the same as a file no claimed record's key check matched. The buyer read `locked (no Activation code on this
computer opened it)`, which is untrue: the code is on this computer, and the file is what is wrong. It reads "damaged" now,
which sends the buyer to unzip the kit again. A v2 whole-file envelope and a code the buyer typed (no `choices`) keep
"wrong_shard". His answer, 2026-11-14, first-hand in Sofer's session: "Yes, in 1.5.4 (Recommended)". The download seals the
KeyRing, EOM, Business Plan Builder and Financial Foundation guides as v3.
"""
from guide_cli_fixtures import whole_file

from coreforged_mcp import cfmcp_cli
from coreforged_mcp import cfmcp_guidebook_decode as decoder
from coreforged_mcp import cfmcp_kit_guides as kit_guides

SLUG = "keyring"
CLAIMED = "a1" * 32  # pragma: allowlist secret
OTHER = "b2" * 32  # pragma: allowlist secret
SOURCE = "CFKR_RefinedWisdom1.md"


def v3(shard: str = CLAIMED, tag_fails: bool = False) -> str:
    """A v3 whole-file envelope for ``shard``. With ``tag_fails`` one character of its blob is changed, so the key check still
    matches and the tag doesn't."""
    envelope = decoder.encode_whole_file_v3(b"# a guide\n", shard, SLUG, SOURCE)
    if not tag_fails:
        return envelope
    lines = envelope.split("\n")
    blob = lines[5]
    at = len(blob) // 2
    lines[5] = blob[:at] + ("A" if blob[at] != "A" else "B") + blob[at + 1:]
    return "\n".join(lines)


def test_a_v3_file_whose_key_check_names_a_claimed_record_but_whose_tag_fails_is_damaged():
    envelope = v3(tag_fails=True)

    assert decoder.WHOLE_FILE_ENVELOPE_V3.match(envelope), "it is still a v3 file"
    assert decoder._opener(envelope, [(CLAIMED, SLUG)]) == (CLAIMED, SLUG), "its key check names the claimed record"
    assert decoder._decode_whole(envelope, "", "", choices=[(CLAIMED, SLUG)]) == (None, "damaged")


def test_with_a_code_the_buyer_typed_the_same_v3_file_is_still_wrong_shard():
    assert decoder._decode_whole(v3(tag_fails=True), CLAIMED, SLUG) == (None, "wrong_shard")


def test_a_v3_file_no_claimed_key_check_matches_is_still_wrong_shard():
    for envelope in (v3(OTHER), v3(OTHER, tag_fails=True)):
        assert decoder._decode_whole(envelope, "", "", choices=[(CLAIMED, SLUG)]) == (None, "wrong_shard")


def test_a_v3_file_whose_tag_holds_is_decoded():
    cleartext, status = decoder._decode_whole(v3(), "", "", choices=[(CLAIMED, SLUG)])

    assert status == "decoded" and cleartext == "# a guide\n"


def test_a_v2_whole_file_envelope_no_claimed_code_opens_is_still_wrong_shard():
    envelope = whole_file(decoder, b"# a v2 guide\n", shard=OTHER, product=SLUG).decode("utf-8")

    assert decoder._decode_whole(envelope, "", "", choices=[(CLAIMED, SLUG)]) == (None, "wrong_shard")
    assert decoder._decode_whole(envelope, CLAIMED, SLUG) == (None, "wrong_shard")


def test_decode_in_a_folder_leaves_the_v3_file_and_says_damaged_not_locked(tmp_path):
    source = v3(tag_fails=True)
    guide = tmp_path / SOURCE
    guide.write_text(source, encoding="utf-8", newline="")

    results = decoder.decode_path(str(tmp_path), "", "", choices=[(CLAIMED, SLUG)])

    assert [r["status"] for r in results] == ["damaged"]
    assert cfmcp_cli._decode_status_word(results[0]["status"], False) == cfmcp_cli.DECODE_DAMAGED
    assert guide.read_text(encoding="utf-8") == source, "left byte for byte as it was"


def test_the_kit_folder_tells_a_damaged_v3_guide_with_the_damaged_line_not_the_other_code_line():
    status = decoder._decode_whole(v3(tag_fails=True), "", "", choices=[(CLAIMED, SLUG)])[1]
    cause = kit_guides._CAUSE_OF_STATUS[status]

    assert cause == "damaged" and kit_guides._LINES[cause] == kit_guides.DAMAGED_LINE
