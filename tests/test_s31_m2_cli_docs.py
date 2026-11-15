# INTENT: code does name the menu's own failure lines (`Activation code not found.`, `That doesn't look like your Activation code.`, `CoreForged couldn't reach the internet just now.`, `This Activation code has been revoked.`, `This product has reached its download limit.`) in INSTALL.md's troubleshooting, in place of `Claim failed`; check expects 'Claim failed' there; spec says KT1 (his eighth batch, 2026-11-14, 'Approve all five (Recommended)') and his answer 'Use KT1 in both (Recommended)' for DAM and Paid Media, 2026-11-14, first-hand in Sofer's session
"""EPIC-BIAB-261 S-31 M2 -- dead constants wired in, stale --force help fixed,
INSTALL.md's troubleshooting text matches what `claim` actually prints.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"
REPO_ROOT = Path(__file__).resolve().parents[1]

INSTALLED_INSTALL_MD = SRC / "plugins" / "digital-analytics" / "INSTALL.md"
FOUNDRYLINE_INSTALL_MD = (
    REPO_ROOT.parent / "claudecode" / "foundryline" / "output" / "digital-analytics" / "INSTALL.md"
)


def _load_cli():
    spec = importlib.util.spec_from_file_location("_s31_m2_cli", SRC / "cfmcp_cli.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_claim_help_no_longer_claims_force_replaces_identity(monkeypatch, capsys):
    """claim always updates the stored identity regardless of --force (there is
    no code path where claim refuses an update that --force would override) --
    the old help text ("Replace existing identity") implied --force controls
    that, which was never true."""
    cli = _load_cli()
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "claim", "--help"])

    with pytest.raises(SystemExit):
        cli.main()

    out = capsys.readouterr().out
    assert "Replace existing identity" not in out


def test_guide_file_constants_are_wired_into_the_scan(monkeypatch, tmp_path):
    """GUIDE_FILE_NAMES / GUIDE_FILE_PREFIX used to be dead -- nothing read
    them. Prove they now drive decode_path's filename restriction: a file
    matching neither is skipped, one matching either is not."""
    from dam_fixtures import load_guidebook_decode

    gmod = load_guidebook_decode("_s31_m2_gbk")
    encoded = gmod.encode_guide(
        "<!-- ENCRYPTED: shard-required -->\nsecret\n<!-- /ENCRYPTED -->\n", "s", "p",
    )
    root = tmp_path / "unzipped"
    (root / gmod.GUIDE_FILE_PREFIX).mkdir(parents=True)
    in_prefix = root / gmod.GUIDE_FILE_PREFIX / "01-discovery.md"
    in_prefix.write_text(encoded, encoding="utf-8")
    outside = root / "not-a-guide.md"
    outside.write_text(encoded, encoding="utf-8")

    results = gmod.decode_path(str(root), "s", "p")

    assert [r["status"] for r in results] == ["decoded"]
    assert "CIPHERTEXT" in outside.read_text(encoding="utf-8"), "file outside the known shape must be untouched"


@pytest.mark.parametrize(
    "path", [INSTALLED_INSTALL_MD, FOUNDRYLINE_INSTALL_MD], ids=["installed", "foundryline"],
)
def test_install_md_troubleshooting_matches_what_claim_prints(path):
    if not path.exists():
        pytest.skip(f"{path} not present in this checkout")
    text = path.read_text(encoding="utf-8")
    assert "no identity was found" not in text.lower(), (
        "claim never prints this message -- it belongs to `decode`, not `claim`"
    )
    page_source = (SRC / "cfmcp_welcome_page.py").read_text(encoding="utf-8")
    for quoted in ("Activation code not found.", "That doesn't look like your Activation code.",
                   "CoreForged couldn't reach the internet just now.", "This Activation code has been revoked.",
                   "This product has reached its download limit."):
        assert f"`{quoted}`" in text, f"troubleshooting should name the menu's real failure line: {quoted}"
        assert quoted in page_source, f"the menu page no longer says: {quoted}"


def test_install_md_copies_stay_in_sync():
    if not (INSTALLED_INSTALL_MD.exists() and FOUNDRYLINE_INSTALL_MD.exists()):
        pytest.skip("one copy missing in this checkout")
    assert INSTALLED_INSTALL_MD.read_text(encoding="utf-8") == FOUNDRYLINE_INSTALL_MD.read_text(encoding="utf-8")
