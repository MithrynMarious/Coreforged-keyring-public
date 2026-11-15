# INTENT: code does end claim's line for damaged files with 'If they came in a kit you unzipped, unzip the kit again into the same folder and replace the files when asked. If one came as a single file you downloaded, download it again from coreforged.com/download. If it happens again, write to corporate@coreforged.com.'; check expects '... Download them again from coreforged.com/download.'; spec says DG1, his ninth batch, 2026-11-14, first-hand in Sofer's session: 'Approve all six (Recommended)' and 'Use DG4 (Recommended)'. Built on proposed_154_f30's copy, which it supersedes
# INTENT: code does report a guide whose first section a claimed code opens but whose second fails as damaged (claim's line for cut-off or damaged files, and the status damaged); check expects it as wrong_shard, in the Skipped line; spec says his answer of 2026-11-14, first-hand in the lead's session, 'Fix it in 1.5.4 (Recommended)', on Gauge's F30 (E-1765)
"""claim's guidebook lines agree with each other, and a leftover guide is named where it sits (1.4.1, finding F-124).

A claim run from a DAM download folder printed "Found 1 guidebook(s) ready for decoding." and, at the end, "Skipped 1 file(s)
that didn't match this Activation code/product: GUIDE.guidebook". The file was a leftover in ~/.coreforged/guides/, outside the folder
the buyer was in. The first line counted the guidebook files in that folder, whether or not any claimed product's key opens
them. It now counts what opens, which is what it says and what the "Decoded" line lists next. A guidebook in the guides folder
that no claimed product opens also gets a line of its own, before the closing "Skipped" line, that says where it is, why it
was skipped, that claim left it alone and what to do next: claim its product if it is for one not claimed yet, or delete it.
claim deletes nothing.

Each test runs `coreforged-mcp claim` through main() under the test's scratch HOME (guide_cli_fixtures.py).
"""
import os
import re

import pytest

from guide_cli_fixtures import OTHER_SHARD, PRODUCT, SHARD, load_gateway, per_section, put, run, whole_file

GUIDE = b"# Made-up KeyRing guide\n\nStep one.\nStep two.\n"
TWO_SECTIONS = (
    "# Made-up guide\n"
    "Read this part first.\n"
    "<!-- ENCRYPTED: shard-required -->\n"
    "The first locked step, made up.\n"
    "<!-- /ENCRYPTED -->\n"
    "Between the two.\n"
    "<!-- ENCRYPTED: shard-required -->\n"
    "The second locked step, made up.\n"
    "<!-- /ENCRYPTED -->\n"
    "The last plain line.\n"
)
FOUND = re.compile(r"Found (\d+) guidebook\(s\) ready for decoding\.")
DECODED = re.compile(r"Decoded (\d+) guide\(s\):")
SKIPPED = re.compile(r"^Skipped (\d+) file\(s\) that didn't match this Activation code/product: (.*)$", re.MULTILINE)
DAMAGED = re.compile(r"^(\d+) file\(s\) look cut off or damaged and were left exactly as they are: (.*?)\. If they came in a kit you unzipped",
                     re.MULTILINE)


@pytest.fixture
def gateway(monkeypatch):
    return load_gateway(monkeypatch)


def _leftover_line(gateway, name: str) -> str:
    """The Magistrate's approved wording ("all as recommended", with this revision of the line), word for word."""
    path = os.path.join(gateway.decode.GUIDES_DIR, name)
    return (f"{path} doesn't open for any product you have claimed, so claim left it alone. "
            "If it's for a product you haven't claimed yet, claim that one too; if not, you can delete it.")


def _guide_of_kind(gateway, kind: str) -> bytes:
    decode = gateway.decode
    if kind == "opens":
        return per_section(decode)
    if kind == "other":  # locked for a shard the buyer never claimed
        return whole_file(decode, GUIDE, shard=OTHER_SHARD)
    if kind == "other v3":
        return decode.encode_whole_file_v3(GUIDE, OTHER_SHARD, PRODUCT, "GUIDE.md").encode("utf-8")
    if kind == "damaged":  # the closing marker of its one section is missing
        whole = per_section(decode)
        return whole[:whole.index(b"<!-- /CIPHERTEXT:1 -->")]
    if kind == "partly":  # the first section opens with the claimed key, the second fails its check
        lines = decode.encode_guide(TWO_SECTIONS, SHARD, PRODUCT).split("\n")
        at = lines.index("<!-- CIPHERTEXT:2 -->") + 1
        lines[at] = lines[at][:30] + ("A" if lines[at][30] != "A" else "B") + lines[at][31:]
        return "\n".join(lines).encode("utf-8")
    if kind == "plain":
        return b"# Notes with nothing locked in them\n"
    raise AssertionError(kind)


def _claim(gateway, monkeypatch, capsys, tmp_path):
    """`claim` from a folder with nothing in it, so only the guides folder has files to read."""
    somewhere = tmp_path / "somewhere"
    somewhere.mkdir(exist_ok=True)
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(somewhere))
    assert code == 0, err
    return out


def _stock(gateway, files: dict) -> dict:
    """Put each file in the guides folder; return {name: bytes}."""
    folder = gateway.home / ".coreforged" / "guides"
    return {name: put(folder / name, _guide_of_kind(gateway, kind)) for name, kind in files.items()}


# --- the two lines can't disagree ----------------------------------------------------------------------------------------

def test_a_guidebook_nothing_claimed_opens_is_not_called_ready_and_is_named_where_it_sits(
        gateway, monkeypatch, capsys, tmp_path):
    before = _stock(gateway, {"GUIDE.guidebook": "other"})
    out = _claim(gateway, monkeypatch, capsys, tmp_path)
    assert "Found" not in out and "ready for decoding" not in out
    assert _leftover_line(gateway, "GUIDE.guidebook") in out.splitlines()
    assert out.endswith("\nSkipped 1 file(s) that didn't match this Activation code/product: GUIDE.guidebook\n")
    assert out.index(_leftover_line(gateway, "GUIDE.guidebook")) < out.index("Skipped 1 file(s)")
    assert (gateway.home / ".coreforged" / "guides" / "GUIDE.guidebook").read_bytes() == before["GUIDE.guidebook"], (
        "claim says what to do and deletes nothing")


def test_a_guide_that_opens_is_counted_and_a_leftover_beside_it_is_not(gateway, monkeypatch, capsys, tmp_path):
    _stock(gateway, {"keyring.gbk": "opens", "GUIDE.guidebook": "other"})
    out = _claim(gateway, monkeypatch, capsys, tmp_path)
    assert "Found 1 guidebook(s) ready for decoding." in out and "Decoded 1 guide(s):" in out
    assert "keyring.gbk -> keyring.md" in out
    assert out.count(_leftover_line(gateway, "GUIDE.guidebook")) == 1
    assert SKIPPED.search(out).groups() == ("1", "GUIDE.guidebook")


@pytest.mark.parametrize("files", [
    pytest.param({"GUIDE.guidebook": "other"}, id="a leftover alone"),
    pytest.param({"keyring.gbk": "opens", "GUIDE.guidebook": "other"}, id="a guide and a leftover"),
    pytest.param({"a.gbk": "opens", "b.guidebook": "opens"}, id="two guides"),
    pytest.param({"keyring.gbk": "opens", "cut.gbk": "damaged"}, id="a guide and a cut-off one"),
    pytest.param({"cut.gbk": "damaged"}, id="a cut-off one alone"),
    pytest.param({"keyring.gbk": "opens", "notes.gbk": "plain"}, id="a guide and a file with nothing locked"),
    pytest.param({"half.gbk": "partly"}, id="a guide whose second section fails"),
    pytest.param({"new.guidebook": "other v3", "keyring.gbk": "opens"}, id="a leftover locked the newer way"),
    pytest.param({"a.gbk": "opens", "b.gbk": "other", "c.gbk": "partly", "d.gbk": "damaged", "e.gbk": "plain",
                  "f.seidrbook": "other v3"}, id="every kind"),
])
def test_the_found_line_the_decoded_line_and_the_skipped_line_never_disagree(
        gateway, monkeypatch, capsys, tmp_path, files):
    before = _stock(gateway, files)
    out = _claim(gateway, monkeypatch, capsys, tmp_path)
    opens = sorted(name for name, kind in files.items() if kind == "opens")
    skipped = sorted(name for name, kind in files.items() if kind in ("other", "other v3"))
    leftovers = sorted(name for name, kind in files.items() if kind in ("other", "other v3"))
    damaged = sorted(name for name, kind in files.items() if kind in ("damaged", "partly"))

    found, decoded = FOUND.search(out), DECODED.search(out)
    assert (int(found.group(1)) if found else 0) == (int(decoded.group(1)) if decoded else 0) == len(opens)
    for name in opens:
        assert f"  {name} -> {name.rsplit('.', 1)[0]}.md" in out
    summary = SKIPPED.search(out)
    assert (sorted(summary.group(2).split(", ")) if summary else []) == skipped
    assert not set(opens) & set(skipped), "a file is never both ready and skipped"
    for name in files:
        said = _leftover_line(gateway, name) in out.splitlines()
        assert said == (name in leftovers), f"{name}: a leftover line for exactly the files no claimed product opens"
    shown = DAMAGED.search(out)
    assert (sorted(shown.group(2).split(", ")) if shown else []) == damaged
    for name, data in before.items():
        assert (gateway.home / ".coreforged" / "guides" / name).read_bytes() == data, f"{name} is left as it was"


def test_two_leftovers_get_a_line_each_and_one_summary(gateway, monkeypatch, capsys, tmp_path):
    _stock(gateway, {"a-old.guidebook": "other", "b-old.gbk": "other"})
    out = _claim(gateway, monkeypatch, capsys, tmp_path)
    for name in ("a-old.guidebook", "b-old.gbk"):
        assert out.count(_leftover_line(gateway, name)) == 1
    assert out.endswith("Skipped 2 file(s) that didn't match this Activation code/product: a-old.guidebook, b-old.gbk\n")


def test_a_leftover_beside_a_kit_that_decrypts_says_where_it_is(gateway, monkeypatch, capsys, tmp_path):
    """The walk's case: claim from the unzipped download, with an old guidebook in the guides folder."""
    _stock(gateway, {"GUIDE.guidebook": "other"})
    kit = tmp_path / "CF_Kit"
    put(kit / "GUIDE.md", whole_file(gateway.decode, GUIDE))
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(kit))
    assert code == 0, err
    assert f"Decrypted 1 file(s) in {kit}:\n  GUIDE.md" in out
    assert "Found" not in out
    assert _leftover_line(gateway, "GUIDE.guidebook") in out.splitlines()
    assert out.endswith("Skipped 1 file(s) that didn't match this Activation code/product: GUIDE.guidebook\n")


# --- the line is for the guides folder only ------------------------------------------------------------------------------

def test_a_file_no_claimed_product_opens_in_the_folder_claim_scans_gets_no_leftover_line(
        gateway, monkeypatch, capsys, tmp_path):
    where = tmp_path / "somewhere"
    put(where / "GUIDE.md", whole_file(gateway.decode, GUIDE, shard=OTHER_SHARD))
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(where))
    assert code == 0, err
    assert "so claim left it alone" not in out and "you can delete it" not in out
    assert out.endswith("Skipped 1 file(s) that didn't match this Activation code/product: GUIDE.md\n")


# --- the flag the line is built from ------------------------------------------------------------------------------------

@pytest.mark.parametrize("choices_given", [True, False])
def test_auto_decode_guides_marks_the_files_no_record_opens_and_only_those(gateway, choices_given):
    _stock(gateway, {"a.gbk": "opens", "b.gbk": "other", "c.gbk": "partly", "d.gbk": "damaged", "e.gbk": "other v3"})
    choices = [(SHARD, PRODUCT)] if choices_given else None
    results = {r["file"]: r for r in gateway.decode.auto_decode_guides(SHARD, PRODUCT, choices=choices)}
    assert {name: r["status"] for name, r in results.items()} == {
        "a.gbk": "decoded", "b.gbk": "wrong_shard", "c.gbk": "damaged" if choices_given else "wrong_shard", "d.gbk": "damaged", "e.gbk": "wrong_shard"}
    assert sorted(name for name, r in results.items() if r.get("no_claimed_record")) == ["b.gbk", "e.gbk"]
