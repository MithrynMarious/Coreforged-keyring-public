"""claim names a kit's guide, in its zip, instead of sending the buyer for a .gbk (release 1.5.5, round K1).

A buyer of the KeyRing downloaded the kit, followed the kit's own steps (claim, then decode in the unzipped folder), and
read "No guidebook files found ... place the .gbk file in ..." between the two: the old SeidrBooks advice, for a download
that has no .gbk. Every kit's guide comes inside its zip, in the root of the folder the buyer unzipped it into, under the
name FoundryLine's assembler zips it under. When claim decrypted nothing and the claimed product is one of those kits,
it now says where the guide is and how to open it, in place of the advice. Any other product keeps the advice and the
two .zip lines after it, word for word.

The words of the message are his (the 2026-12-01 round K1 yes sheet), so these tests hold them as text and not by name.

Each claim runs `coreforged-mcp claim` through main() under the test's scratch HOME (guide_cli_fixtures.py), with the
licence's shard check answering the product under test. The FoundryLine check is skipped where claudecode isn't beside
this checkout. Every shard and guide here is made up.
"""
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_kit_guides, cfmcp_product_install as products
from guide_cli_fixtures import OTHER_SHARD, SHARD, load_gateway, per_section, put, run, whole_file

GUIDE = b"# Made-up KeyRing guide\n\nStep one.\nStep two.\n"
FOUNDRYLINE = Path(__file__).resolve().parents[2] / "claudecode" / "foundryline" / "output"
KIT_FOLDER = {"keyring": "agent-keyring"}  # every other kit's folder in FoundryLine is named for its plugin
ZIP_LINES = ("  Downloaded a .zip instead? Run claim from the folder you unzipped it into, with nothing after it:\n"
             "    coreforged-mcp claim\n")
HOME_REFUSAL = "is your home folder or a drive root, which is too broad to scan, so nothing was changed."
# Every slug a product sells under, with its guide: the six kits, thirteen slugs.
SLUGS = [(slug, cfmcp_kit_guides.KIT_GUIDES[product.plugin])
         for product in products.catalog() for slug in products.slugs_for(product.plugin)]


def message(guide: str) -> str:
    """What claim prints for a kit whose guide is ``guide``, word for word, with the blank line print() adds after it."""
    return (f"\n  Your guide, {guide}, came inside the kit's zip, so there is no guidebook to download."
            "\n  It is in the folder you unzipped the kit into. To open it, go into that folder and run:"
            "\n    coreforged-mcp decode .\n\n")


def old_advice(gateway) -> str:
    return ("\n  No guidebook files found in ~/.coreforged/guides/."
            "\n  Download your encoded guidebook from https://coreforged.com/download"
            "\n  using your Activation code, then place the .gbk file in:"
            f"\n    {gateway.decode.GUIDES_DIR}"
            "\n  Then run: coreforged-mcp claim\n\n")


def _empty(tmp_path) -> Path:
    where = tmp_path / "somewhere"
    where.mkdir()
    return where


# --- the table ------------------------------------------------------------------------------------------------------

def test_every_product_in_the_catalog_has_its_guide_named_and_no_other_plugin_does():
    assert set(cfmcp_kit_guides.KIT_GUIDES) == {product.plugin for product in products.catalog()}, (
        "a product added to the catalog needs its guide named in KIT_GUIDES, or claim sends its buyer for a .gbk")


@pytest.mark.parametrize("plugin", sorted(cfmcp_kit_guides.KIT_GUIDES))
def test_each_guide_name_is_one_the_decoder_opens_at_the_root_of_a_folder(plugin):
    from coreforged_mcp import cfmcp_guidebook_decode as decode
    name = cfmcp_kit_guides.KIT_GUIDES[plugin]
    assert decode.GUIDE_STAGE_NAME.match(name) or name.lower() in decode.GUIDE_FILE_NAMES


@pytest.mark.parametrize("plugin", sorted(cfmcp_kit_guides.KIT_GUIDES))
def test_each_guide_name_is_the_file_the_kit_zips_at_its_root(plugin):
    kit = FOUNDRYLINE / KIT_FOLDER.get(plugin, plugin)
    if not kit.is_dir():
        pytest.skip(f"{kit} not present in this checkout")
    assert (kit / cfmcp_kit_guides.KIT_GUIDES[plugin]).is_file()


def test_a_slug_the_gateway_doesnt_know_has_no_guide_in_a_zip():
    assert cfmcp_kit_guides.guide_in_zip("some-old-seidrbook") is None
    assert cfmcp_kit_guides.in_the_zip_message("some-old-seidrbook") is None
    assert cfmcp_kit_guides.guide_in_zip("") is None and cfmcp_kit_guides.guide_in_zip(None) is None


# --- claim, for the kits --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("slug, guide", SLUGS)
def test_claim_that_decrypted_nothing_names_the_kits_guide_and_how_to_open_it(
        monkeypatch, capsys, tmp_path, slug, guide):
    gateway = load_gateway(monkeypatch, product=slug)
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(_empty(tmp_path)))
    assert code == 0, err
    assert out.count(message(guide)) == 1
    assert out.index(message(guide)) == out.index("\n", out.index("Claimed!")) + 1, "right after the Claimed! line, as the advice was"
    assert "No guidebook files found" not in out
    assert ".gbk" not in out and "coreforged.com/download" not in out and ".zip" not in out


def test_the_message_comes_before_a_refused_scans_message(monkeypatch, capsys):
    gateway = load_gateway(monkeypatch)
    code, out, _ = run(gateway, monkeypatch, capsys, "claim", SHARD, cwd=gateway.home)
    assert code == 0
    assert out.count(message("CFKR_RefinedWisdom1.md")) == 1 and HOME_REFUSAL in out
    assert out.index(message("CFKR_RefinedWisdom1.md")) < out.index(HOME_REFUSAL)


def test_the_route_the_message_names_opens_the_keyrings_guide(monkeypatch, capsys, tmp_path):
    """The KeyRing buyer's own steps: claim somewhere, read the message, go into the unzipped folder, run decode there."""
    gateway = load_gateway(monkeypatch)
    kit = tmp_path / "CF_KeyRing_V_1_5_5"
    put(kit / "CFKR_RefinedWisdom1.md", whole_file(gateway.decode, GUIDE, filename="CFKR_RefinedWisdom1.md"))
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(_empty(tmp_path)))
    assert code == 0, err
    assert message("CFKR_RefinedWisdom1.md") in out
    assert (kit / "CFKR_RefinedWisdom1.md").read_bytes().startswith(b"<!-- GUIDEBOOK-FORMAT"), "still locked after the claim"
    code, out, err = run(gateway, monkeypatch, capsys, "decode", ".", cwd=kit)
    assert code == 0, err
    assert "Decrypted 1 of 1 file(s):" in out and "CFKR_RefinedWisdom1.md: decoded" in out
    assert (kit / "CFKR_RefinedWisdom1.md").read_bytes().replace(b"\r\n", b"\n") == GUIDE


# --- claim, where the message stays out of the way ------------------------------------------------------------------

@pytest.mark.parametrize("how", ["--path", "from inside the folder"])
def test_a_guide_claim_decrypts_in_place_gets_no_message(monkeypatch, capsys, tmp_path, how):
    gateway = load_gateway(monkeypatch)
    kit = tmp_path / "CF_KeyRing_V_1_5_5"
    put(kit / "CFKR_RefinedWisdom1.md", whole_file(gateway.decode, GUIDE, filename="CFKR_RefinedWisdom1.md"))
    args = ("claim", SHARD, "--path", str(kit)) if how == "--path" else ("claim", SHARD)
    code, out, err = run(gateway, monkeypatch, capsys, *args, cwd=None if how == "--path" else kit)
    assert code == 0, err
    assert f"Decrypted 1 file(s) in {kit}:\n  CFKR_RefinedWisdom1.md" in out
    assert "came inside the kit's zip" not in out and "coreforged-mcp decode ." not in out and ".gbk" not in out


def test_a_guide_locked_for_another_code_gets_neither_the_message_nor_the_advice(monkeypatch, capsys, tmp_path):
    gateway = load_gateway(monkeypatch)
    kit = tmp_path / "CF_KeyRing_V_1_5_5"
    put(kit / "CFKR_RefinedWisdom1.md", whole_file(gateway.decode, GUIDE, shard=OTHER_SHARD, filename="CFKR_RefinedWisdom1.md"))
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(kit))
    assert code == 0, err
    assert "Skipped 1 file(s) that didn't match this Activation code/product: CFKR_RefinedWisdom1.md" in out
    assert "came inside the kit's zip" not in out and "No guidebook files found" not in out


def test_a_guidebook_waiting_in_the_guides_folder_gets_no_message(monkeypatch, capsys, tmp_path):
    gateway = load_gateway(monkeypatch)
    put(gateway.home / ".coreforged" / "guides" / "keyring.gbk", per_section(gateway.decode))
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(_empty(tmp_path)))
    assert code == 0, err
    assert "Decoded 1 guide(s):" in out
    assert "came inside the kit's zip" not in out and "No guidebook files found" not in out


def test_a_claim_that_opened_the_guide_in_the_kits_folder_gets_neither_the_message_nor_the_advice(
        monkeypatch, capsys, tmp_path):
    """open_after_claim opens the guides of the folder install-plugin remembered: claim decrypted something there, so
    the buyer isn't told to download a guide or to run decode."""
    gateway = load_gateway(monkeypatch)
    monkeypatch.setattr(cfmcp_kit_guides, "open_after_claim", lambda slug: {"opened": 1, "sealed": 0, "problem": None})
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(_empty(tmp_path)))
    assert code == 0, err
    assert "came inside the kit's zip" not in out and "No guidebook files found" not in out and ".zip" not in out


# --- claim, for a product with no guide in a zip --------------------------------------------------------------------

def test_a_product_the_gateway_doesnt_know_still_gets_the_gbk_advice_and_the_zip_lines_word_for_word(
        monkeypatch, capsys, tmp_path):
    gateway = load_gateway(monkeypatch, product="some-old-seidrbook")
    code, out, err = run(gateway, monkeypatch, capsys, "claim", SHARD, "--path", str(_empty(tmp_path)))
    assert code == 0, err
    assert out.count(old_advice(gateway) + ZIP_LINES) == 1
    assert "came inside the kit's zip" not in out
