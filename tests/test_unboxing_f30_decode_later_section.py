# INTENT: code does print a damaged guide in decode's summary as 'damaged (unzip the kit again into the same folder and replace the files when asked)'; check expects the bare word 'damaged'; spec says DG4, his ninth batch, 2026-11-14, first-hand in Sofer's session: 'Approve all six (Recommended)' and 'Use DG4 (Recommended)'
"""UNBOXING-228, Gauge's F30 (E-1765): a guide a claimed code opens in its first section but not in a later one is damaged.

_decode_whole, with the claimed codes (`choices`), found the record that opens the guide's first section and then called a
later section's failure "wrong_shard", the same as a guide no code opened. The buyer read `locked (no Activation code on this
computer opened it)` (or the all-locked hint), and the kit folder told K2, "locked with a different Activation code", neither
of which is true: a code did open the guide. With a code the buyer typed (`choices` None) the status stays wrong_shard.
His answer, 2026-11-14, first-hand in the lead's session: "Fix it in 1.5.4 (Recommended)".
"""
from coreforged_mcp import cfmcp_cli
from coreforged_mcp import cfmcp_guidebook_decode as decoder
from coreforged_mcp import cfmcp_kit_guides as kit_guides

SLUG = "keyring"
CLAIMED = "a1" * 32  # pragma: allowlist secret
OTHER = "b2" * 32  # pragma: allowlist secret

GUIDE = ("# A guide\n<!-- ENCRYPTED: shard-required -->\nthe first section\n<!-- /ENCRYPTED -->\nbetween\n"
         "<!-- ENCRYPTED: shard-required -->\nthe second section\n<!-- /ENCRYPTED -->\nthe end\n")


def sealed(first_for: str, second_for: str) -> str:
    """GUIDE with its first section locked for one code and its second for another."""
    first = decoder.encode_guide(GUIDE, first_for, SLUG).split("\n")
    second = decoder.encode_guide(GUIDE, second_for, SLUG).split("\n")
    for i, line in enumerate(first):
        if line == "<!-- CIPHERTEXT:2 -->":
            first[i + 1] = second[i + 1]
    return "\n".join(first)


def test_a_later_section_a_claimed_code_cannot_open_makes_the_guide_damaged():
    source = sealed(CLAIMED, OTHER)

    assert decoder._opener(source, [(CLAIMED, SLUG)]) == (CLAIMED, SLUG), "a claimed code opens the first section"
    assert decoder._decode_whole(source, "", "", choices=[(CLAIMED, SLUG)]) == (None, "damaged")


def test_with_a_code_the_buyer_typed_the_same_guide_is_still_wrong_shard():
    assert decoder._decode_whole(sealed(CLAIMED, OTHER), CLAIMED, SLUG) == (None, "wrong_shard")


def test_a_guide_no_claimed_code_opens_is_still_wrong_shard():
    assert decoder._decode_whole(sealed(OTHER, OTHER), "", "", choices=[(CLAIMED, SLUG)]) == (None, "wrong_shard")


def test_a_guide_every_section_of_which_opens_is_decoded():
    cleartext, status = decoder._decode_whole(sealed(CLAIMED, CLAIMED), "", "", choices=[(CLAIMED, SLUG)])

    assert status == "decoded" and "the first section" in cleartext and "the second section" in cleartext


def test_decode_in_a_folder_leaves_the_file_and_says_damaged_not_locked(tmp_path):
    source = sealed(CLAIMED, OTHER)
    guide = tmp_path / "CFKR_RefinedWisdom1.md"
    guide.write_text(source, encoding="utf-8", newline="")

    results = decoder.decode_path(str(tmp_path), "", "", choices=[(CLAIMED, SLUG)])

    assert [r["status"] for r in results] == ["damaged"] and results[0]["hint"] == decoder._DAMAGED_HINT
    assert cfmcp_cli._decode_status_word(results[0]["status"], False) == cfmcp_cli.DECODE_DAMAGED
    assert guide.read_text(encoding="utf-8") == source, "left byte for byte as it was"


def test_the_kit_folder_tells_it_with_the_damaged_line_not_the_other_code_line():
    status = decoder._decode_whole(sealed(CLAIMED, OTHER), "", "", choices=[(CLAIMED, SLUG)])[1]
    cause = kit_guides._CAUSE_OF_STATUS[status]

    assert cause == "damaged" and kit_guides._LINES[cause] == kit_guides.DAMAGED_LINE
