"""His ninth batch's terminal lines for a damaged guide (DG1, DG2, DG3b, DG3/code and DG4), 2026-11-14, first-hand in Sofer's
session: "Approve all six (Recommended)" and "Use DG4 (Recommended)".

- DG1: claim's closing line for files decode calls damaged names both cures and the address.
- DG2: _DAMAGED_HINT says the same, for one file.
- DG3: the per-section WARNING keeps its words.
- DG3b: the whole-file WARNING says "whole-file decryption failed" once, not twice (v3 and v2).
- DG3/code: decode_guide(..., warn=True) guards its three prints, and _decode_whole passes warn=choices is None or v2_whole_file,
  so no WARNING shows above a guide that reads damaged; a typed code and a v2 whole-file guide keep every WARNING.
- DG4: decode prints a damaged guide as `damaged (unzip the kit again into the same folder and replace the files when asked)`;
  the status stays "damaged" inside the code.

(The first draft of the folder test named its guides CUT.md and PARTLY.md, which the folder scan doesn't take as guides; this
file names them as the scan knows them. Nothing else in the tests changed.)
"""
import json

from guide_cli_fixtures import OTHER_SHARD, PRODUCT, SHARD, load_gateway, per_section, put, run, whole_file

from coreforged_mcp import cfmcp_cli
from coreforged_mcp import cfmcp_guidebook_decode as decoder

CURES = ("If they came in a kit you unzipped, unzip the kit again into the same folder and replace the files when asked. "
         "If one came as a single file you downloaded, download it again from coreforged.com/download. "
         "If it happens again, write to corporate@coreforged.com.")
DG2 = ("The encrypted part of this file is incomplete or damaged, so it was left exactly as it is. If it came in a kit you "
       "unzipped, unzip the kit again into the same folder and replace the files when asked. If it came as a single file you "
       "downloaded, download it again from coreforged.com/download. If it happens again, write to corporate@coreforged.com.")
DG3 = "WARNING: 1 section(s) failed to decrypt. Check that the Activation code and product slug are correct.\n"
DG3B = ("WARNING: whole-file decryption failed — wrong Activation code or corrupted file. "
        "Check that the Activation code and product slug are correct.\n")
DG4 = "damaged (unzip the kit again into the same folder and replace the files when asked)"

GUIDE = ("# A guide\n<!-- ENCRYPTED: shard-required -->\nthe first section\n<!-- /ENCRYPTED -->\nbetween\n"
         "<!-- ENCRYPTED: shard-required -->\nthe second section\n<!-- /ENCRYPTED -->\nthe end\n")


def sealed(first_for: str, second_for: str) -> str:
    """GUIDE with its first section locked for one code and its second for another."""
    first = decoder.encode_guide(GUIDE, first_for, PRODUCT).split("\n")
    second = decoder.encode_guide(GUIDE, second_for, PRODUCT).split("\n")
    for i, line in enumerate(first):
        if line == "<!-- CIPHERTEXT:2 -->":
            first[i + 1] = second[i + 1]
    return "\n".join(first)


def v3(shard: str = SHARD, tag_fails: bool = False) -> str:
    envelope = decoder.encode_whole_file_v3(b"# a guide\n", shard, PRODUCT, "CFKR_RefinedWisdom1.md")
    if not tag_fails:
        return envelope
    lines = envelope.split("\n")
    blob = lines[5]
    at = len(blob) // 2
    lines[5] = blob[:at] + ("A" if blob[at] != "A" else "B") + blob[at + 1:]
    return "\n".join(lines)


def v2(shard: str = SHARD) -> str:
    return whole_file(decoder, b"# a v2 guide\n", shard=shard, product=PRODUCT).decode("utf-8")


def stderr_of(capsys) -> str:
    return capsys.readouterr().err


# --- DG1 --------------------------------------------------------------------------------------------------------------------

def test_claims_closing_line_for_damaged_files_names_both_cures_and_the_address(monkeypatch, capsys, tmp_path):
    gateway = load_gateway(monkeypatch)
    cut = per_section(gateway.decode)
    put(gateway.home / ".coreforged" / "guides" / "cut.gbk", cut[:cut.index(b"<!-- /CIPHERTEXT:1 -->")])
    somewhere = tmp_path / "somewhere"
    somewhere.mkdir()

    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(somewhere))

    assert code == 0, err
    assert f"\n1 file(s) look cut off or damaged and were left exactly as they are: cut.gbk. {CURES}\n" in out


# --- DG2 --------------------------------------------------------------------------------------------------------------------

def test_the_damaged_hint_names_both_cures_and_the_address():
    assert decoder._DAMAGED_HINT == DG2


# --- DG3 and DG3b: the words, from a direct decode (the named-file decode and the module's main call it so) -------------------

def test_the_per_section_warning_keeps_its_words(capsys):
    text = decoder.decode_guide(sealed(SHARD, OTHER_SHARD), SHARD, PRODUCT)

    assert "[DECRYPTION FAILED — section 2" in text and stderr_of(capsys) == DG3


def test_the_whole_file_warning_says_it_failed_once_for_v3_and_for_v2(capsys):
    for envelope in (v3(OTHER_SHARD), v2(OTHER_SHARD)):
        capsys.readouterr()
        decoder.decode_guide(envelope, SHARD, PRODUCT)
        assert stderr_of(capsys) == DG3B


# --- DG3/code: the warn flag ----------------------------------------------------------------------------------------------

def test_decode_guide_prints_nothing_when_asked_not_to_and_returns_the_same_text(capsys):
    for envelope in (v3(OTHER_SHARD), v2(OTHER_SHARD), sealed(SHARD, OTHER_SHARD)):
        loud = decoder.decode_guide(envelope, SHARD, PRODUCT)
        capsys.readouterr()
        quiet = decoder.decode_guide(envelope, SHARD, PRODUCT, warn=False)
        assert quiet == loud and stderr_of(capsys) == ""


def test_no_warning_shows_above_a_guide_that_reads_damaged(capsys):
    claimed = [(SHARD, PRODUCT)]
    capsys.readouterr()
    for source in (v3(tag_fails=True), sealed(SHARD, OTHER_SHARD)):
        assert decoder._decode_whole(source, "", "", choices=claimed) == (None, "damaged")
        assert stderr_of(capsys) == ""


def test_a_typed_code_and_a_v2_whole_file_guide_keep_every_warning(capsys):
    capsys.readouterr()
    assert decoder._decode_whole(v3(tag_fails=True), SHARD, PRODUCT) == (None, "wrong_shard")
    assert stderr_of(capsys) == DG3B
    assert decoder._decode_whole(sealed(SHARD, OTHER_SHARD), SHARD, PRODUCT) == (None, "wrong_shard")
    assert stderr_of(capsys) == DG3
    assert decoder._decode_whole(v2(OTHER_SHARD), SHARD, PRODUCT) == (None, "wrong_shard")
    assert stderr_of(capsys) == DG3B


def test_decode_whole_asks_for_a_warning_exactly_when_the_guide_will_not_read_damaged(monkeypatch):
    seen = []
    real = decoder.decode_guide

    def spy(source, shard, product_slug, **kwargs):
        seen.append(kwargs.get("warn", True))
        return real(source, shard, product_slug, **kwargs)

    monkeypatch.setattr(decoder, "decode_guide", spy)
    claimed = [(SHARD, PRODUCT)]
    for source, choices, warn in ((v2(), claimed, True), (v3(), claimed, False), (sealed(SHARD, SHARD), claimed, False),
                                  (v2(), None, True), (v3(), None, True), (sealed(SHARD, SHARD), None, True)):
        seen.clear()
        decoder._decode_whole(source, SHARD, PRODUCT, choices=choices)
        assert seen == [warn], (choices, warn)


# --- DG4: what decode prints, and the whole run ----------------------------------------------------------------------------

def test_decode_prints_a_damaged_guide_with_its_cure_and_leaves_the_other_words_as_they_were():
    assert cfmcp_cli._decode_status_word("damaged", False) == DG4 == cfmcp_cli._decode_status_word("damaged", True)
    assert cfmcp_cli.DECODE_DAMAGED == DG4
    assert cfmcp_cli._decode_status_word("wrong_shard", False) == cfmcp_cli.DECODE_LOCKED
    assert cfmcp_cli._decode_status_word("wrong_shard", True) == cfmcp_cli.DECODE_LOCKED_TYPED
    assert cfmcp_cli._decode_status_word("decoded", False) == "decoded"


def test_decode_of_a_folder_prints_the_cure_beside_damaged_and_no_warning(monkeypatch, capsys, tmp_path):
    gateway = load_gateway(monkeypatch)
    put(gateway.home / ".coreforged" / "identity.json",
        json.dumps({"products": {PRODUCT: {"shard": SHARD}}}).encode("utf-8"))
    kit = tmp_path / "kit"
    kit.mkdir()
    cut = per_section(gateway.decode)
    put(kit / "CFKR_RefinedWisdom1.md", cut[:cut.index(b"<!-- /CIPHERTEXT:1 -->")])
    put(kit / "DAM_RefinedWisdom1.md", sealed(SHARD, OTHER_SHARD).encode("utf-8"))

    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(kit))

    assert code == 1
    assert f"  CFKR_RefinedWisdom1.md: {DG4}" in out and f"  DAM_RefinedWisdom1.md: {DG4}" in out and "locked (" not in out
    assert "WARNING" not in err
