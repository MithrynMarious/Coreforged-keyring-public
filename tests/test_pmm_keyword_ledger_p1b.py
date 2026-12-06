# INTENT: code does carry the S-13a review comment above the ledger paragraph of journey/03-keywords.md with no [needs his yes] mark, as the kit's file at 2c5c53e1c does; check expects that comment with the mark; spec says his yes sheet of 2026-12-05 approved its words (Y-513), so the copy expects the comment unmarked
"""Paid Media's ledger paragraph after CipherWard's notes on round P1 (round P1b, EPIC-PMMWALKB-287 S-13a).

Three changes to the paragraph that begins "The keyword ledger." in Phase 3, in both copies of 03-keywords.md (the gateway's, and the kit's beside this
checkout, which stay identical; a copy that is not beside is skipped): a term whose Owner is "organic" stays out of the paid search plan; when the AI
cannot find the ledger it asks the human where the site's folder is and creates the ledger there; and the cost per click is written as the top-of-page
bid range Keyword Planner shows. The review comment above the paragraph names each. Text only: nothing here calls Google Ads or Keyword Planner.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT.parent / "claudecode" / "foundryline" / "output"
COPIES = {
    "gateway": ROOT / "src" / "coreforged_mcp" / "plugins" / "paid-media" / "journey" / "03-keywords.md",
    "kit": KIT / "paid-media" / "journey" / "03-keywords.md",
}
MARKER = re.compile(r"^<!-- (S-\d+a?): .+ -->$")
ORGANIC_STAYS_OUT = 'A term whose Owner is "organic" stays out of the paid search plan.'
ASK_WHERE = "If you can't find it, ask the human where the site's folder is, and create it there with those columns if there is none."
NO_LEDGER_YET = "If there is no ledger yet, create it with those columns."
COST_RANGE = 'Write the cost per click as the top-of-page bid range Keyword Planner shows, low to high (for example "$1.20 to $3.10").'
THE_LIST = "the volume with its date, the cost per click, and Keyword Planner as the Source."


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def ledger_passage(text: str) -> str:
    found = re.search(r"^\*\*The keyword ledger\.\*\*.*?(?:\n\s*\n|\Z)", text, re.S | re.M)
    assert found, "Phase 3 has no keyword ledger passage"
    return flat(found.group(0))


@pytest.fixture(params=["gateway", "kit"])
def text(request):
    path = COPIES[request.param]
    if not path.exists():
        pytest.skip(f"the {request.param} copy is not beside this checkout: {path}")
    return read(path)


def test_a_term_whose_owner_is_organic_stays_out_of_the_paid_search_plan(text):
    passage = ledger_passage(text)
    assert ORGANIC_STAYS_OUT in passage
    stays_out = re.search(r'Owner is "(\w+)" stays out', passage).group(1)
    set_to = re.search(r'set its Owner to "(\w+)"', passage).group(1)
    assert stays_out == set_to == "organic", "the word that keeps a term out is the word a no-volume term is set to"


def test_the_ai_asks_where_the_sites_folder_is_when_it_cannot_find_the_ledger(text):
    passage = ledger_passage(text)
    assert ASK_WHERE in passage
    assert NO_LEDGER_YET not in passage, "the older sentence is replaced, not kept beside the new one"


def test_the_cost_per_click_is_the_top_of_page_bid_range_low_to_high(text):
    passage = ledger_passage(text)
    assert COST_RANGE in passage
    assert re.search(r"\$\d+\.\d{2} to \$\d+\.\d{2}", COST_RANGE), "the example shows a low and a high"
    assert passage.index(THE_LIST) < passage.index(COST_RANGE), "the rule for the cell follows the list that names it"


def test_the_review_comment_above_the_paragraph_names_each_change(text):
    lines = text.split("\n")
    at = [i for i, line in enumerate(lines) if (m := MARKER.match(line)) and m.group(1) == "S-13a"]
    assert at, "no S-13a review comment"
    comment = lines[at[-1]]
    assert lines[at[-1] + 1].startswith("**The keyword ledger.**")
    for words in ('Owner is "organic"', "site's folder", "top-of-page bid range"):
        assert words in comment, words
