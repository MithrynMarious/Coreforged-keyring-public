"""The .zip lines stay quiet when claim skipped a guide, as the .gbk advice does (Gauge's LOW 1 on the 1.5.1 head).

cmd_claim prints the .gbk advice, and the two .zip lines after it, only when four things hold (cfmcp_cli.py:1296): no
guidebook waits in the guides folder, none in the guides folder was skipped, none in the scanned folder was skipped, and
nothing there was decrypted. test_claim_zip_lines_after_the_advice.py holds the first and the last: a guidebook waiting in
the guides folder, and a guide decrypted in place. This file holds the two skip conditions, so the two files together cover all
four. A guide locked for another shard that the scan skipped shows the buyer has the file and needs the shard that came with it,
so neither the advice nor the .zip lines are for them.

Gauge's mutant moved the lines to a condition of their own without the two skip clauses. The tests of the scanned folder fail
on it. The test of the guides folder can't: a skipped guide there is a guidebook waiting there, which the first clause already
covers, so dropping the guides-folder skip clause alone changes nothing a buyer sees.

Each test runs `coreforged-mcp claim` through main() under the test's scratch HOME (guide_cli_fixtures.py).
"""
import pytest

from guide_cli_fixtures import OTHER_SHARD, SHARD, load_gateway, per_section, put, run, whole_file

GUIDE = b"# Made-up KeyRing guide\n\nStep one.\nStep two.\n"


@pytest.fixture
def gateway(monkeypatch):
    return load_gateway(monkeypatch)


@pytest.mark.parametrize("how", ["--path", "from inside the folder"])
def test_a_guide_in_the_scanned_folder_locked_for_another_shard_gets_neither_the_advice_nor_the_zip_lines(
        gateway, monkeypatch, capsys, tmp_path, how):
    where = tmp_path / "somewhere"
    put(where / "GUIDE.md", whole_file(gateway.decode, GUIDE, shard=OTHER_SHARD))
    args = ("claim", SHARD, "--path", str(where)) if how == "--path" else ("claim", SHARD)
    code, out, err = run(gateway, monkeypatch, capsys, *args, cwd=None if how == "--path" else where)
    assert code == 0, err
    assert "Skipped 1 file(s) that didn't match this Activation code/product: GUIDE.md" in out
    assert "No guidebook files found" not in out
    assert ".zip" not in out and "PATH_TO_THE_ZIP" not in out


def test_a_guidebook_in_the_guides_folder_locked_for_another_shard_gets_neither_the_advice_nor_the_zip_lines(
        gateway, monkeypatch, capsys, tmp_path):
    put(gateway.home / ".coreforged" / "guides" / "other.gbk", per_section(gateway.decode, shard=OTHER_SHARD))
    empty = tmp_path / "somewhere"
    empty.mkdir()
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(empty))
    assert code == 0, err
    assert "other.gbk" in out, "claim names the guide it left alone"
    assert "No guidebook files found" not in out
    assert ".zip" not in out and "PATH_TO_THE_ZIP" not in out
