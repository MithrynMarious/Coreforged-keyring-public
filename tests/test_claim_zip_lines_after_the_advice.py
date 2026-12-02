# Earlier change: code does follow claim's advice with 'Run claim from the folder you unzipped it into, with nothing after it:' and 'coreforged-mcp claim' (CL1); check expects the two routes, the second naming --path and YOUR_ACTIVATION_CODE; spec says his fourth batch (2026-11-14), answer 1, CL1.
# Earlier change: code does '  Then run: coreforged-mcp claim' as the advice's last line; check expects '  Then run: coreforged-mcp claim YOUR_ACTIVATION_CODE'; spec says his fourth batch (2026-11-14), answer 1, CL4
"""claim names the .zip routes right after its .gbk advice, and only where that advice shows (the 1.5.1 claim line).

CipherWard's Windows round trip found that `claim <shard>`, run from a project folder, told an EOM buyer to download a .gbk
when EOM's download is a .zip. The advice keeps its words (test_up265_claim_guidebook_advice.py holds them). Two lines now
follow it, naming the two routes that decrypt a .zip: run claim from the folder it was unzipped into, or name the .zip after
--path. They show exactly where the advice shows, and nowhere else.

Each test runs `coreforged-mcp claim` through main() under the test's scratch HOME (guide_cli_fixtures.py).
"""
import pytest

from guide_cli_fixtures import SHARD, load_gateway, per_section, put, run, whole_file

GUIDE = b"# Made-up KeyRing guide\n\nStep one.\nStep two.\n"
LAST_ADVICE_LINE = "  Then run: coreforged-mcp claim\n\n"
ZIP_LINES = ("  Downloaded a .zip instead? Run claim from the folder you unzipped it into, with nothing after it:\n"
             "    coreforged-mcp claim\n")


@pytest.fixture
def gateway(monkeypatch):
    return load_gateway(monkeypatch)


@pytest.fixture
def gbk_gateway(monkeypatch):
    """A product whose download is a .gbk: one the gateway has no kit for. The KeyRing's guide comes inside its zip, so claim
    names that guide in place of the advice (test_k1_claim_names_the_guide_in_the_zip.py)."""
    return load_gateway(monkeypatch, product="some-old-seidrbook")


@pytest.mark.parametrize("folder", ["empty", "plain docs only"])
def test_claim_that_found_nothing_to_decrypt_names_the_zip_routes_right_after_the_advice(
        gbk_gateway, monkeypatch, capsys, tmp_path, folder):
    gateway = gbk_gateway
    where = tmp_path / "somewhere"
    where.mkdir()
    if folder == "plain docs only":
        put(where / "AGENTS.md", b"# Agents\n")
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(where))
    assert code == 0, err
    assert out.count(ZIP_LINES) == 1
    assert LAST_ADVICE_LINE + ZIP_LINES in out, "the two lines come straight after the advice's last line"


def test_the_zip_lines_come_before_a_refused_scans_message(gbk_gateway, monkeypatch, capsys):
    gateway = gbk_gateway
    code, out, _ = run(gateway, monkeypatch, capsys, "claim", SHARD, cwd=gateway.home)
    assert code == 0
    refusal = "is your home folder or a drive root, which is too broad to scan, so nothing was changed."
    assert out.count(ZIP_LINES) == 1 and refusal in out
    assert out.index(ZIP_LINES) < out.index(refusal)


@pytest.mark.parametrize("how", ["--path", "from inside the folder"])
def test_a_buyer_whose_guide_claim_decrypts_in_place_gets_no_zip_lines(gateway, monkeypatch, capsys, tmp_path, how):
    kit = tmp_path / "CF_KeyRing_V_1_4_0"
    put(kit / "GUIDE.md", whole_file(gateway.decode, GUIDE))
    args = ("claim", SHARD, "--path", str(kit)) if how == "--path" else ("claim", SHARD)
    code, out, err = run(gateway, monkeypatch, capsys, *args, cwd=None if how == "--path" else kit)
    assert code == 0, err
    assert f"Decrypted 1 file(s) in {kit}:" in out
    assert ".zip" not in out and "PATH_TO_THE_ZIP" not in out


def test_a_guidebook_waiting_in_the_guides_folder_gets_no_zip_lines(gateway, monkeypatch, capsys, tmp_path):
    put(gateway.home / ".coreforged" / "guides" / "keyring.gbk", per_section(gateway.decode))
    empty = tmp_path / "somewhere"
    empty.mkdir()
    code, out, _ = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(empty))
    assert code == 0
    assert "Decoded 1 guide(s):" in out
    assert ".zip" not in out and "PATH_TO_THE_ZIP" not in out
