"""claim's --path help names the product's guide and journey files, not GUIDE.md (LAUNCHTRAIN-266 S-08, bullet S08x).

The 1.4.0 KeyRing kit's guide is KeyRing_RefinedWisdom1.md, which claim finds and decrypts as a RefinedWisdom stage name
(cfmcp_guidebook_decode.py), so a help line naming GUIDE.md was no longer true of it. The Magistrate approved the
addendum's item 8 in the form "guide and journey files": "guide" is true of every guide name claim takes, and "journey"
stays true for the two kits with a journey/ folder.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp"


def test_claim_help_names_the_guide_and_journey_files(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("_up265_claim_path_help", SRC / "cfmcp_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "claim", "--help"])
    with pytest.raises(SystemExit):
        cli.main()
    out = " ".join(capsys.readouterr().out.split())
    assert "Directory or .zip holding the product's guide and journey files to decrypt in place" in out
    assert "GUIDE.md" not in out
