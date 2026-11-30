"""Step 25's box checks that the plan cites a period drop-down that offers a one-day choice named "Yesterday", in the group of the summary page (step 25B, Acquisition & Audience).

The point sits beside the yesterday point (test_dam_wb64_r2_yesterday_box.py), which names the view itself. Each is an entry of the box's own list
(journey/08-dashboard.box.md) and makes it count one more point, and the plan the merged stage-box tests hand the box carries neither, so those tests are red until
they are edited (see the commit's notes). These tests leave all of them as they are.
"""
import re
from pathlib import Path

import pytest

from dam_fixtures import DAM_DIR
from test_stage_box import WALK_PLAN, guide, jmod, opened, ready  # noqa: F401  (fixtures and plans shared)

GUIDE = DAM_DIR / "journey" / "08-dashboard.md"
BOX = DAM_DIR / "journey" / "08-dashboard.box.md"
SEE = "journey/08-dashboard.md § S-25B: Build Dashboard Pages"
POINT = re.compile(r"^- period_dropdown \[whole plan\]: (.+)\n    all: (.+)\n    see: (.+)$", re.M)
PLAN_SENTENCE = "A period drop-down on the summary page with a Yesterday choice for one day, labelled with its date. "  # the string the merged plan fixture is to gain


@pytest.fixture(autouse=True)
def _dam_folder_on_the_path(monkeypatch):
    """The journey loads with DAM's folder on the path, as a real install loads it. The stage-box test modules get the same from tests/conftest.py's list."""
    monkeypatch.syspath_prepend(str(DAM_DIR))


def text_of(path) -> str:
    return Path(path).read_text(encoding="utf-8").replace("\r\n", "\n")


def _meets(text) -> bool:
    """Whether ``text`` holds every mark the point lists, read from the box file as the box reads them: patterns in backticks, matched without regard to capitals."""
    return all(re.search(mark, text, re.I) for mark in re.findall(r"`([^`]+)`", POINT.search(text_of(BOX)).group(2)))


def _check(opened, plan):
    jmod, kit = opened
    return jmod._stage_box.check_stage(kit, "25", output=plan)


def test_the_box_names_the_period_drop_down_point_with_its_marks_its_section_and_the_group_it_belongs_to():
    found = POINT.search(text_of(BOX))
    assert found, "the box has no period drop-down point for the whole plan"
    assert 'named "Yesterday"' in found.group(1) and "(step 25B, Acquisition & Audience)" in found.group(1)
    assert found.group(2) == r"`\bperiods?\b`, `\bdrop[- ]?downs?\b`, `\byesterday\b`" and found.group(3) == SEE
    assert "## S-25B: Build Dashboard Pages" in text_of(GUIDE), "the section the point sends the AI back to exists"


def test_a_plan_has_to_cite_the_period_drop_down_and_its_yesterday_choice_together():
    assert _meets(PLAN_SENTENCE) and _meets("Period dropdown: Yesterday, or all the days.") and _meets("The period drop-downs offer Yesterday.")
    assert not _meets("The Yesterday view shows one day."), "no drop-down"
    assert not _meets("A channel drop-down with a Yesterday choice."), "no period"
    assert not _meets("A period drop-down with a last seven days choice."), "no yesterday"


def test_a_plan_without_the_drop_down_is_sent_back_to_the_summary_pages_section(opened):
    result = _check(opened, WALK_PLAN)
    missing = {miss["id"]: miss for miss in result.get("missing", [])}
    assert "period_dropdown" in missing and missing["period_dropdown"]["see"] == [SEE], result


def test_one_sentence_meets_both_the_yesterday_point_and_the_drop_down_point(opened):
    result = _check(opened, WALK_PLAN + "\n\n## Period\n" + PLAN_SENTENCE + "\n")
    assert "missing" in result and {"yesterday", "period_dropdown"}.isdisjoint(miss["id"] for miss in result["missing"]), result
