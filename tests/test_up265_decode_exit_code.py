# INTENT: code does print a damaged guide in decode's summary as 'damaged (unzip the kit again into the same folder and replace the files when asked)'; check expects the bare word 'damaged'; spec says DG4, his ninth batch, 2026-11-14, first-hand in Sofer's session: 'Approve all six (Recommended)' and 'Use DG4 (Recommended)'
# INTENT: code does print locked (no Activation code on this computer opened it) in place of wrong_shard in decode's summary (WS1, WS1b; F22), and the claim lines without --shard or <activation-code> (CL3, D1b to D1e); check expects the old status word and lines; spec says his sixth batch (WS1, WS1b, D1b) and his fourth (CL3, D1d, D1e).
"""`coreforged-mcp decode` exits 1 when decryption fails (LAUNCHTRAIN-266 S-08, bullet S08d item 1; CipherWard's review, F-1).

decode_guide doesn't raise for a wrong shard: it returns the text with "[DECRYPTION FAILED — ...]" where each part it
couldn't decrypt was, and warns on stderr. decode wrote that text to stdout and exited 0, so an agent or a script that ran
`coreforged-mcp decode guide.gbk` with the wrong shard read success, and a folder decoded with a named --product exited 0
when every file in it failed. Now:

- one file: decode writes what it always wrote, then exits 1 when the text says decryption failed;
- a folder or a zip: the run prints its summary, then exits 1 when any file it tried was left encrypted (wrong_shard,
  damaged or error), whether the product was named or defaulted. With no product named, a folder where nothing opens gets
  the hint on stderr and exit 1, with no summary. A file with nothing encrypted in it is not one decode tried, so it fails
  nothing.

The shapes, on both paths: the whole-file envelope the product download writes for GUIDE.md, and encode_guide's sections,
each with the right shard (0) and locked for another shard (1). Every case runs main() under the test's scratch HOME
(guide_cli_fixtures.py).
"""
import json
import os
import zipfile

import pytest

from guide_cli_fixtures import OTHER_SHARD, PRODUCT, SHARD, load_gateway, per_section, put, run, whole_file

GUIDE = b"# Made-up guide\n\nThe first step.\nThe second step.\n"
NAMED = ("--shard", SHARD, "--product", PRODUCT)
SHAPES = ("whole-file envelope", "sections")
CASES = [(shape, locked_for, code) for shape in SHAPES for locked_for, code in ((SHARD, 0), (OTHER_SHARD, 1))]
IDS = [f"{shape}, {'the right shard' if code == 0 else 'locked for another shard'}" for shape, _, code in CASES]


@pytest.fixture
def gateway(monkeypatch):
    return load_gateway(monkeypatch)


def _guide(gateway, shape, locked_for, filename="GUIDE.md") -> bytes:
    if shape == "whole-file envelope":
        return whole_file(gateway.decode, GUIDE, shard=locked_for, filename=filename)
    return per_section(gateway.decode, shard=locked_for)


def _claimed(gateway, **products):
    """identity.json as claim leaves it, holding a made-up shard for each product named."""
    put(gateway.home / ".coreforged" / "identity.json",
        json.dumps({"products": {slug: {"shard": shard} for slug, shard in products.items()}}).encode("utf-8"))


# --- one file -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("shape,locked_for,expected", CASES, ids=IDS)
def test_one_file_exits_1_when_its_text_says_decryption_failed(gateway, monkeypatch, capsys, tmp_path,
                                                                shape, locked_for, expected):
    path = tmp_path / "guide.gbk"
    source = put(path, _guide(gateway, shape, locked_for)).decode("utf-8")
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path), *NAMED)
    assert code == expected, err
    if expected:
        assert out == gateway.decode.decode_guide(source, SHARD, PRODUCT), "what it wrote before, failure marks and all"
        assert "[DECRYPTION FAILED" in out and "Check that the Activation code and product slug are correct." in err
    else:
        assert "[DECRYPTION FAILED" not in out and "CIPHERTEXT" not in out and err == ""
        assert (out == GUIDE.decode("utf-8")) if shape == "whole-file envelope" else ("The locked step, made up." in out)


@pytest.mark.parametrize("locked_for,expected", [(SHARD, 0), (OTHER_SHARD, 1)], ids=["the claimed shard", "another shard"])
def test_one_file_decoded_with_the_claimed_identity_exits_1_when_it_is_not_that_identitys(
        gateway, monkeypatch, capsys, tmp_path, locked_for, expected):
    """The case F-1 names: `coreforged-mcp decode guide.gbk`, the shard taken from what claim stored."""
    _claimed(gateway, **{PRODUCT: SHARD})
    path = tmp_path / "guide.gbk"
    put(path, per_section(gateway.decode, shard=locked_for))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(path))
    assert code == expected, err
    assert ("[DECRYPTION FAILED" in out) == bool(expected)


# --- a folder, or a zip -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("shape,locked_for,expected", CASES, ids=IDS)
def test_a_folder_with_a_named_product_exits_1_after_its_summary_when_its_guide_failed(
        gateway, monkeypatch, capsys, tmp_path, shape, locked_for, expected):
    folder = tmp_path / "unzipped"
    before = put(folder / "GUIDE.md", _guide(gateway, shape, locked_for))
    put(folder / "AGENTS.md", b"# Never locked\n")
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), *NAMED)
    assert code == expected, err
    status = "locked (the Activation code you typed didn't open it)" if expected else "decoded"
    assert out == f"Decrypted {1 - expected} of 1 file(s):\n  GUIDE.md: {status}\n", "the summary comes first, as before"
    # INTENT: code does print the folder hint ("... don't open for any product claimed on this machine") only when no product
    # was named; check expected "stored identity is for" absent from stderr, words the hint no longer has, so the check
    # would pass for any hint; spec says the Magistrate's approval of addendum item 10 (2026-10-12).
    assert "don't open for any product claimed on this machine" not in err, "a named product gets no folder hint"
    if expected:
        assert (folder / "GUIDE.md").read_bytes() == before, "a guide it couldn't open is left as it was"


@pytest.mark.parametrize("product", ["named", "defaulted"])
def test_a_folder_where_one_of_several_guides_failed_exits_1_after_its_summary(
        gateway, monkeypatch, capsys, tmp_path, product):
    folder = tmp_path / "unzipped"
    put(folder / "GUIDE.md", whole_file(gateway.decode, GUIDE))
    journey = os.path.join("journey", "01-start.md")
    before = put(folder / journey, whole_file(gateway.decode, GUIDE, shard=OTHER_SHARD, filename="journey/01-start.md"))
    if product == "defaulted":
        _claimed(gateway, **{PRODUCT: SHARD})
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder), *(NAMED if product == "named" else ()))
    assert code == 1, err
    word = ("locked (the Activation code you typed didn't open it)" if product == "named"
            else "locked (no Activation code on this computer opened it)")
    assert out == f"Decrypted 1 of 2 file(s):\n  GUIDE.md: decoded\n  {journey}: {word}\n"
    # INTENT: code does print the folder hint ("... don't open for any product claimed on this machine") only when no file in
    # the folder opened, and one did; check expected "stored identity is for" absent from stderr, words the hint no longer
    # has, so the check would pass for any hint; spec says the Magistrate's approval of addendum item 10 (2026-10-12).
    assert "don't open for any product claimed on this machine" not in err, "the hint is for a folder that opens nothing"
    assert (folder / "GUIDE.md").read_bytes().replace(b"\r\n", b"\n") == GUIDE and (folder / journey).read_bytes() == before


def test_a_folder_no_claimed_product_opens_gets_the_hint_and_its_exit(gateway, monkeypatch, capsys, tmp_path):
    # INTENT: code does say the guide files in the folder don't open for any product claimed on this machine, and tell the
    # buyer to claim the folder's product or pass --shard with --product; check expected (this test, named
    # ..._a_defaulted_product_that_opens_nothing_keeps_its_message_and_its_exit) "This machine's stored identity is for
    # 'prod-x'; pass --product <slug> or run claim for the product you're decoding."; spec says the Magistrate's approval
    # of addendum item 10 (2026-10-12).
    _claimed(gateway, **{"prod-x": OTHER_SHARD})
    folder = tmp_path / "unzipped"
    put(folder / "GUIDE.md", whole_file(gateway.decode, GUIDE))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(folder))
    assert code == 1
    assert err == (f"\nThe guide files in '{folder}' don't open for any product claimed on this machine. "
                   "Run 'coreforged-mcp claim' for the product this folder holds.\n"
                   "  Products claimed on this machine: prod-x\n")
    assert "Decrypted" not in out, "it stops before the summary, as it always did"


def test_a_folder_whose_guide_is_cut_off_exits_1(gateway, monkeypatch, capsys, tmp_path):
    folder = tmp_path / "unzipped"
    whole = whole_file(gateway.decode, GUIDE)
    put(folder / "GUIDE.md", whole[: whole.rindex(b"<!-- /ENCRYPTED -->")])
    code, out, _ = run(gateway, monkeypatch, capsys, "decode", str(folder), *NAMED)
    assert code == 1
    assert out == "Decrypted 0 of 1 file(s):\n  GUIDE.md: damaged (unzip the kit again into the same folder and replace the files when asked)\n"


def test_a_folder_with_nothing_encrypted_fails_nothing(gateway, monkeypatch, capsys, tmp_path):
    folder = tmp_path / "unzipped"
    put(folder / "GUIDE.md", b"# A guide nobody locked\n")
    put(folder / "AGENTS.md", b"# Never locked\n")
    code, out, _ = run(gateway, monkeypatch, capsys, "decode", str(folder), *NAMED)
    assert code == 0
    assert out == f"No encrypted guide files found under {folder}\n"


@pytest.mark.parametrize("journey_for,expected", [(SHARD, 0), (OTHER_SHARD, 1)], ids=["both open", "one fails"])
def test_a_zip_exits_1_when_an_entry_failed(gateway, monkeypatch, capsys, tmp_path, journey_for, expected):
    archive = tmp_path / "product.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("GUIDE.md", whole_file(gateway.decode, GUIDE))
        z.writestr("journey/01-start.md", whole_file(gateway.decode, GUIDE, shard=journey_for,
                                                     filename="journey/01-start.md"))
    code, out, err = run(gateway, monkeypatch, capsys, "decode", str(archive), *NAMED)
    assert code == expected, err
    assert out.startswith(f"Decrypted {2 - expected} of 2 file(s):\n")
