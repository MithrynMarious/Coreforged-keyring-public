"""BUNDLE-292 S-20, round C4 (release 1.5.5): the gateway's copy of Paid Media's AGENTS.md is the kit's file, with the offer line in Getting started and the Code-tab briefs.

src/coreforged_mcp/plugins/paid-media/AGENTS.md is kept in step with claudecode's foundryline/output/paid-media/AGENTS.md, the way DAM's and PMM's copies were kept in step in b1j and b1k: the kit half first, then this copy,
the same words (line endings aside). The kit's own checker (product_packaging/check_code_tab_briefs.py) reads the copy and finds nothing for Paid Media. Skipped when there is no sibling claudecode checkout,
as test_s31_m2_cli_docs.py does for the INSTALL.md copies.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
COPY = ROOT / "src" / "coreforged_mcp" / "plugins" / "paid-media" / "AGENTS.md"
KIT = ROOT.parent / "claudecode" / "foundryline"
SIBLING = KIT / "output" / "paid-media" / "AGENTS.md"
pytestmark = pytest.mark.skipif(not SIBLING.exists(), reason="no sibling claudecode checkout to compare the copy with")


def _text(path):
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


@pytest.fixture(scope="module")
def checker():
    spec = importlib.util.spec_from_file_location("_gw_check_code_tab_briefs", KIT / "product_packaging" / "check_code_tab_briefs.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["_gw_check_code_tab_briefs"] = module
    spec.loader.exec_module(module)
    return module


def test_the_copy_is_the_kits_file_word_for_word():
    assert _text(COPY) == _text(SIBLING)


def test_the_copy_carries_the_offer_line_in_getting_started(checker):
    assert checker.offer_problem(_text(COPY)) is None


def test_the_copy_carries_the_code_tab_briefs_section_with_its_twelve_briefs(checker):
    text = _text(COPY)
    kit = next(k for k in checker.KITS if k.dir == "paid-media")

    assert checker.cons.SECTION_HEADING in text
    assert [line for line in text.split("\n") if line.startswith("### PMM brief ")] == [f"### PMM brief {n}" for n in range(1, 13)]
    assert [s.key for s in checker.INVENTORY[kit.dir] if s.kind == checker.BRIEF].__len__() == 12


def test_the_kits_checker_finds_nothing_for_paid_media_with_this_gateway_given(checker):
    kit = next(k for k in checker.KITS if k.dir == "paid-media")

    assert checker.check_kit(kit, KIT / "output", ROOT) == []
    assert checker.scan_kit(kit, KIT / "output", ROOT).findings == []
