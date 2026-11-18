"""The menu says one thing about restarting, says "your AI assistant" where a client isn't the point, and every changed copy of a
test it breaks carries its own INTENT line."""
import pathlib
import re

import pytest

from coreforged_mcp import cfmcp_welcome_page as page
from test_w2_menu_visit import NAMES, SHARD_A, SHARD_B, Browser, a_clean_page, rows  # noqa: F401  (fixtures)


def test_only_the_line_for_a_client_that_already_has_the_tools_says_there_is_nothing_to_restart():
    saying = [key for key, words in page.WORDS.items() if "nothing to restart" in words.lower()]
    assert saying == ["restart_not_needed"]


def test_the_success_lines_and_the_docks_when_needed_notice_say_your_ai_assistant_and_not_claude():
    for key in ("done", "done_no_product", "restart"):
        assert "Claude" not in page.WORDS[key], key
    assert "your AI assistant" in page.WORDS["done"] and "your AI assistant" in page.WORDS["done_no_product"]
    assert page.WORDS["restart"] == page.DOCKS_WHEN_NEEDED_DRAFT == "Your product is installed. Your AI assistant docks it when a task needs it."
    assert "restart" not in page.WORDS["restart"].lower()


def test_every_changed_line_is_listed_as_a_draft_for_his_sheet():
    for key in ("done", "done_no_product", "restart"):
        assert page.WORDS_DRAFT[key] == page.WORDS[key]


def test_a_page_with_one_product_docked_live_and_another_whose_dock_was_put_off_asks_for_one_restart_and_never_says_there_is_none():
    def run(request, steps):
        steps.step("tools", "running")
        steps.step("tools", "done")
        if request.shard == SHARD_B:
            steps.notice("restart")  # the dock was put off: the product docks when a task needs it
        steps.finish(NAMES["business-plan"] if request.shard == SHARD_A else NAMES["digital-analytics"])

    browser = Browser(page.open_page(pipeline=run, list_products=rows, open_browser=False)["url"])
    browser.post("/claim", {"shard": SHARD_A})
    browser.wait_for(("done",))
    browser.post("/again", {})
    browser.post("/claim", {"shard": SHARD_B})
    done = browser.wait_for(("done",))
    assert done["notices"] == [page.WORDS["restart"]], "the notice for the product whose dock was put off is on the page"
    assert browser.products()["restart"] == {"needed": True, "products": ["Business Plan Builder"]}
    shown = " ".join([*done["notices"], done["message"]]).lower()
    assert "nothing to restart" not in shown and "there's nothing" not in shown


PROPOSED = sorted(pathlib.Path(__file__).parent.glob("*.proposed"))


def test_there_are_changed_copies_to_check():
    assert len(PROPOSED) >= 6


@pytest.mark.parametrize("path", PROPOSED, ids=lambda path: path.name)
def test_every_changed_copy_opens_with_its_own_intent_line(path):
    first = path.read_text(encoding="utf-8").splitlines()[0]
    assert re.fullmatch(r"# INTENT: code does .+; check expects .+; spec says .+", first), first
