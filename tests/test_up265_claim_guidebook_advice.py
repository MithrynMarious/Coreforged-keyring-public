# Earlier change: code does '  Then run: coreforged-mcp claim' as the advice's last line; check expects '  Then run: coreforged-mcp claim YOUR_ACTIVATION_CODE'; spec says his fourth batch (2026-11-14), answer 1, CL4
"""claim tells a buyer to download a .gbk only when it found nothing to decrypt anywhere (LAUNCHTRAIN-266 S-08, bullet S08d item 2).

Every kit buyer's claim printed "No guidebook files found in ~/.coreforged/guides/ ... place the .gbk file in: ..." right
after "Claimed!", then decrypted the GUIDE.md they had unzipped: advice to fetch a file they don't need. deploy_guides
printed it before the folder scan had run. claim now prints the same lines after that scan, and only when the guides
folder holds no guidebook and the scan decrypted nothing. They still come before a refused scan's message, where they were.

Each test runs `coreforged-mcp claim` through main() under the test's scratch HOME (guide_cli_fixtures.py).
"""
import pytest

from guide_cli_fixtures import SHARD, load_gateway, per_section, put, run, whole_file

GUIDE = b"# Made-up KeyRing guide\n\nStep one.\nStep two.\n"


@pytest.fixture
def gateway(monkeypatch):
    return load_gateway(monkeypatch)


@pytest.fixture
def gbk_gateway(monkeypatch):
    """A product whose download is a .gbk: one the gateway has no kit for. The KeyRing's guide comes inside its zip, so claim
    names that guide in place of the advice (test_k1_claim_names_the_guide_in_the_zip.py)."""
    return load_gateway(monkeypatch, product="some-old-seidrbook")


def _advice(gateway) -> str:
    """The lines as claim printed them before this change: deploy_guides' print(), word for word."""
    return ("\n  No guidebook files found in ~/.coreforged/guides/."
            "\n  Download your encoded guidebook from https://coreforged.com/download"
            "\n  using your Activation code, then place the .gbk file in:"
            f"\n    {gateway.decode.GUIDES_DIR}"
            "\n  Then run: coreforged-mcp claim\n\n")


def _kit(tmp_path, gateway):
    """An unzipped kit: GUIDE.md locked for this buyer, beside docs that were never locked."""
    kit = tmp_path / "CF_KeyRing_V_1_4_0"
    put(kit / "GUIDE.md", whole_file(gateway.decode, GUIDE))
    put(kit / "AGENTS.md", b"# Agents\n")
    put(kit / "INSTALL.md", b"# Install\n")
    return kit


@pytest.mark.parametrize("how", ["--path", "from inside the folder"])
def test_a_buyer_whose_guide_claim_decrypts_in_place_is_not_sent_for_a_gbk(gateway, monkeypatch, capsys, tmp_path, how):
    kit = _kit(tmp_path, gateway)
    args = ("claim", SHARD, "--path", str(kit)) if how == "--path" else ("claim", SHARD)
    code, out, err = run(gateway, monkeypatch, capsys, *args, cwd=None if how == "--path" else kit)
    assert code == 0, err
    assert out.startswith("Claimed! Registered to: b***@example.com")
    assert (gateway.home / ".coreforged" / "identity.json").is_file(), "the claim itself ran, under the scratch HOME"
    assert f"Decrypted 1 file(s) in {kit}:\n  GUIDE.md" in out
    assert (kit / "GUIDE.md").read_bytes().replace(b"\r\n", b"\n") == GUIDE, (
        "the guide was decrypted in place (its line endings are test_up265_guide_line_endings.py's)")
    assert "No guidebook files found" not in out and ".gbk" not in out and "coreforged.com/download" not in out


@pytest.mark.parametrize("folder", ["empty", "plain docs only"])
def test_claim_that_found_nothing_to_decrypt_still_gives_the_advice_word_for_word(
        gbk_gateway, monkeypatch, capsys, tmp_path, folder):
    gateway = gbk_gateway
    where = tmp_path / "somewhere"
    where.mkdir()
    if folder == "plain docs only":
        put(where / "AGENTS.md", b"# Agents\n")
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(where))
    assert code == 0, err
    claimed = out.index("Claimed!")
    assert out.count(_advice(gateway)) == 1
    assert out.index(_advice(gateway)) == out.index("\n", claimed) + 1, "right after the Claimed! line, as before"


def test_a_guidebook_waiting_in_the_guides_folder_gets_no_advice_as_before(gateway, monkeypatch, capsys, tmp_path):
    put(gateway.home / ".coreforged" / "guides" / "keyring.gbk", per_section(gateway.decode))
    empty = tmp_path / "somewhere"
    empty.mkdir()
    code, out, _ = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(empty))
    assert code == 0
    assert "Found 1 guidebook(s) ready for decoding." in out and "Decoded 1 guide(s):" in out
    assert "No guidebook files found" not in out


def test_the_advice_still_comes_before_a_refused_scan_when_claim_runs_from_the_home_folder(gbk_gateway, monkeypatch, capsys):
    gateway = gbk_gateway
    code, out, _ = run(gateway, monkeypatch, capsys, "claim", SHARD, cwd=gateway.home)
    assert code == 0
    refusal = "is your home folder or a drive root, which is too broad to scan, so nothing was changed."
    assert out.count(_advice(gateway)) == 1 and refusal in out
    assert out.index(_advice(gateway)) < out.index(refusal)
