"""`claim` suppresses the .gbk advice when files were skipped for shard mismatch (KEYRING-220 S-106).

When a buyer claims shard A in a folder that has GUIDE.md locked for shard B, claim
skips the file and prints the skip line.  Before S-106, it also printed "No guidebook
files found … .gbk" — telling the buyer to download a file they already have.  S-106
suppresses that advice when the skip proves the buyer has guidebook files.

Every value here is made up.
"""
import pytest

from guide_cli_fixtures import OTHER_SHARD, SHARD, load_gateway, put, run, whole_file

GUIDE = b"# Made-up KeyRing guide\n\nStep one.\nStep two.\n"


@pytest.fixture
def gateway(monkeypatch):
    return load_gateway(monkeypatch)


@pytest.fixture
def gbk_gateway(monkeypatch):
    """A product whose download is a .gbk: one the gateway has no kit for. The KeyRing's guide comes inside its zip, so claim
    names that guide in place of the advice (test_k1_claim_names_the_guide_in_the_zip.py)."""
    return load_gateway(monkeypatch, product="some-old-seidrbook")


def test_claim_with_a_shard_mismatch_skip_does_not_print_the_gbk_advice(
        gateway, monkeypatch, capsys, tmp_path):
    """A folder with GUIDE.md locked for another shard: the skip proves the buyer has
    guidebook files, so the 'download a .gbk' advice is suppressed."""
    where = tmp_path / "somewhere"
    put(where / "GUIDE.md", whole_file(gateway.decode, GUIDE, shard=OTHER_SHARD))
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(where))
    assert code == 0, err
    assert "Claimed!" in out
    assert "No guidebook files found" not in out
    assert ".gbk" not in out
    assert "coreforged.com/download" not in out
    assert "Skipped 1 file(s) that didn't match this Activation code/product: GUIDE.md" in out


def test_claim_with_no_files_at_all_still_shows_the_gbk_advice(
        gbk_gateway, monkeypatch, capsys, tmp_path):
    """An empty folder: no skip, no decoded file — the advice is still shown."""
    gateway = gbk_gateway
    where = tmp_path / "somewhere"
    where.mkdir()
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(where))
    assert code == 0, err
    assert "No guidebook files found" in out
