# INTENT: code does carry the S-08 and S-13a review comments of journey/03-keywords.md with no [needs his yes] mark, as the kit's file at 2c5c53e1c does; check expects each with the mark; spec says his yes sheet of 2026-12-05 approved both (Y-512, Y-513), so the copy expects them unmarked
"""Paid Media's Phase 3 names Keyword Planner's two routes, and the keyword ledger decides what reaches the paid plan
(EPIC-PMMWALKB-287 S-08 and S-13a, EOM wave 3 round P1; Jester's G-5 to G-10).

The text lives in two copies that stay identical: this gateway's plugins/paid-media/journey/03-keywords.md and the kit's
foundryline/output/paid-media/journey/03-keywords.md, which sits beside this checkout as claudecode. A copy that is not beside is
skipped, as the other tests that read the kit skip. Text only: nothing here calls Google Ads or Keyword Planner, reads a
credential or touches the write path. The worked example's fixtures are shaped like the walk's export, with made-up terms.
"""
import csv
import io
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT.parent / "claudecode" / "foundryline" / "output"
COPIES = {
    "gateway": ROOT / "src" / "coreforged_mcp" / "plugins" / "paid-media" / "journey" / "03-keywords.md",
    "kit": KIT / "paid-media" / "journey" / "03-keywords.md",
}
EOM_GUIDE = KIT / "eom" / "EOM_RefinedWisdom1.md"
COLUMNS = ["Term", "Intent", "Source", "Volume (date)", "Cost per click", "Page", "Owner", "Status"]
MARKER = re.compile(r"^<!-- (S-\d+a?): .+ -->$")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def collect_step(text: str) -> str:
    found = re.search(r"^1\. \*\*Collect\.\*\*(.*?)^2\. ", text, re.S | re.M)
    assert found, "Phase 3 has no numbered Collect step"
    return flat(found.group(1))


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


# --- S-08: the two routes, the 10-term rule, never batches of 10, the paste block ----------------------------------------

def test_step_1_names_both_routes(text):
    step = collect_step(text)
    for route in ("Discover new keywords", "Get search volume and forecasts", "Historical metrics"):
        assert route in step, route


def test_up_to_10_seeds_find_new_ideas_and_more_than_10_or_known_terms_are_measured(text):
    step = collect_step(text)
    assert re.search(r"up to 10 seed terms[^.]*find new ideas[^.]*Discover new keywords", step, re.I)
    assert re.search(r"more than 10 terms, or known terms to measure[^.]*Get search volume and forecasts, then Historical metrics", step, re.I)


def test_the_location_is_set_and_the_language_where_the_view_offers_one(text):
    step = collect_step(text)
    assert re.search(r"set the location", step, re.I)
    assert "language where the view offers one" in step
    assert "Discover new keywords does, and Historical metrics doesn't" in step
    assert re.search(r"Historical metrics (doesn't|does not)", step)


def test_a_measure_list_is_never_split_into_batches_of_10(text):
    assert re.search(r"never split [^.]*into batches of 10", collect_step(text), re.I)


def test_the_paste_block_is_defined_by_its_code_block_its_lines_and_the_line_above(text):
    step = collect_step(text)
    assert "one code block" in step
    assert "one per line" in step
    assert "names the route by the count" in step
    assert re.search(r"\d+ seed terms: use Discover new keywords", step)
    assert re.search(r"\d+ terms: use Get search volume and forecasts, then Historical metrics", step)


def test_the_two_copies_are_identical():
    if not COPIES["kit"].exists():
        pytest.skip(f"the kit copy is not beside this checkout: {COPIES['kit']}")
    assert read(COPIES["gateway"]) == read(COPIES["kit"])


# --- S-13a: only measured terms reach the paid plan, and Phase 3 writes the numbers to the ledger -----------------------

def test_the_ledger_is_keyword_ledger_csv_with_the_columns_eoms_guide_keeps(text):
    passage = ledger_passage(text)
    assert "`keyword_ledger.csv`" in passage
    assert "the columns " + ", ".join(COLUMNS[:-1]) + " and " + COLUMNS[-1] in passage


def test_eoms_guide_still_keeps_those_columns():
    if not EOM_GUIDE.exists():
        pytest.skip(f"EOM's guide is not beside this checkout: {EOM_GUIDE}")
    header = "| " + " | ".join(COLUMNS) + " |"
    assert header in read(EOM_GUIDE).splitlines(), "EOM's ledger header changed: Phase 3 names its columns"


def test_no_term_reaches_the_paid_plan_unless_it_is_measured(text):
    passage = ledger_passage(text)
    assert re.search(r"no term reaches the paid search plan unless it is measured", passage, re.I)
    assert re.search(r"measured when its Source is Keyword Planner and its Volume \(date\) holds a number, or the range Keyword Planner shows", passage)


def test_phase_3_writes_the_numbers_to_the_ledger_and_marks_a_term_with_no_volume_organic_only(text):
    passage = ledger_passage(text)
    assert re.search(r"write them into the ledger yourself: the volume with its date, the cost per click, and Keyword Planner as the Source", passage)
    assert re.search(r"never fill in a number Keyword Planner did not show", passage, re.I)
    assert re.search(r'no volume for is organic-only: set its Owner to "organic"', passage)


# --- the review comments: each new passage waits for his yes, on the line above it ---------------------------------------

def test_each_new_passage_carries_a_review_comment_on_the_line_above(text):
    lines = text.split("\n")
    at = {m.group(1): i for i, line in enumerate(lines) if (m := MARKER.match(line))}
    assert set(at) == {"S-08", "S-13a"}, sorted(at)
    assert lines[at["S-08"] + 1].startswith("1. **Collect.**")
    assert lines[at["S-13a"] + 1].startswith("**The keyword ledger.**")


# --- a worked example on the walk's shape: the rule decides from the ledger's columns alone ------------------------------

LEDGER = """Term,Intent,Source,Volume (date),Cost per click,Page,Owner,Status
bike repair riverton,transactional,Keyword Planner,90 (2026-10),$2.10,/repairs/,both,live
bike tune up price,commercial,beginner,not measured,not measured,/repairs/,both,proposed
same day bike tune up,transactional,competitor,not measured,not measured,/repairs/,both,proposed
fix a flat tire riverton,transactional,beginner,not measured,not measured,/repairs/,both,proposed
riverton bike shop story,informational,customers' own words,not measured,not measured,/about/,organic,live
"""
HISTORICAL_METRICS_EXPORT = (  # shaped like the walk's export: one row per term; a term with no volume has blank cells
    "Keyword\tCurrency\tAvg. monthly searches\tCompetition\tTop of page bid (low range)\tTop of page bid (high range)\n"
    "bike tune up price\tUSD\t140\tMedium\t1.20\t3.10\n"
    "same day bike tune up\tUSD\t\t\t\t\n"
    "fix a flat tire riverton\tUSD\t10 - 100\tLow\t0.80\t2.00\n"
)


def apply_phase_3(ledger_csv, export_tsv, organic_word, date="2026-12"):
    """What the guide tells the AI to do with the human's export, on the ledger's columns alone."""
    rows = list(csv.DictReader(io.StringIO(ledger_csv)))
    numbers = {r["Keyword"]: r for r in csv.DictReader(io.StringIO(export_tsv), delimiter="\t")}
    for row in rows:
        if row["Volume (date)"] != "not measured":
            continue  # already measured: nothing to send to Keyword Planner
        shown = numbers.get(row["Term"])
        if shown and shown["Avg. monthly searches"].strip():
            row["Source"] = "Keyword Planner"
            row["Volume (date)"] = f"{shown['Avg. monthly searches'].strip()} ({date})"
            row["Cost per click"] = f"${shown['Top of page bid (low range)']} to ${shown['Top of page bid (high range)']}"
        else:
            row["Owner"] = organic_word
    return rows


def measured(row):
    return row["Source"] == "Keyword Planner" and bool(re.fullmatch(r"[\dKM\u2013\- ]+ \(\d{4}-\d{2}\)", row["Volume (date)"]))


def test_worked_example_only_measured_terms_reach_the_paid_plan_and_a_term_with_no_volume_is_organic_only(text):
    organic_word = re.search(r'set its Owner to "(\w+)"', ledger_passage(text)).group(1)
    rows = apply_phase_3(LEDGER, HISTORICAL_METRICS_EXPORT, organic_word)
    plan = {r["Term"] for r in rows if measured(r) and r["Owner"] in ("paid", "both")}
    assert plan == {"bike repair riverton", "bike tune up price", "fix a flat tire riverton"}
    by_term = {r["Term"]: r for r in rows}
    assert by_term["same day bike tune up"]["Owner"] == "organic"
    assert by_term["riverton bike shop story"]["Owner"] == "organic"
