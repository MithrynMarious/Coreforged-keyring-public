"""The menu says one thing about restarting, says "your AI assistant" where a client isn't the point, and every changed copy of a
test it breaks carries its own INTENT line."""
import pathlib
import re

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


def row(plugin, status, source="user", owned=True):
    return {"name": plugin, "display_name": NAMES[plugin], "version": "1", "status": status, "source": source, "owned": owned}


def on(*plugins):
    """The standing yes's list as the gateway gives it for products claimed and left switched on."""
    return {plugin: {"on": True, "since": None, "by": "claim"} for plugin in plugins}


def a_menu(product_rows, standing, **hooks):
    opened = page.open_page(list_products=lambda: list(product_rows), standing_yes=lambda: dict(standing), open_browser=False,
                            **hooks)
    return Browser(opened["url"])


def test_a_page_with_one_product_docked_live_and_another_whose_dock_was_put_off_names_both_in_the_one_restart():
    def run(request, steps):
        steps.step("tools", "running")
        steps.step("tools", "done")
        if request.shard == SHARD_B:
            steps.notice("restart")  # the dock was put off: the next start docks the product
        steps.finish(NAMES["business-plan"] if request.shard == SHARD_A else NAMES["digital-analytics"])

    browser = a_menu([row("business-plan", "available"), row("digital-analytics", "available")],
                     on("business-plan", "digital-analytics"), pipeline=run)
    browser.post("/claim", {"shard": SHARD_A})
    browser.wait_for(("done",))
    browser.post("/again", {})
    browser.post("/claim", {"shard": SHARD_B})
    done = browser.wait_for(("done",))
    assert done["notices"] == [page.WORDS["restart"]], "the notice for the product whose dock was put off is on the page"
    assert browser.products()["restart"] == {"needed": True, "products": ["Business Plan Builder", "Digital Analytics Manager"]}
    shown = " ".join([*done["notices"], done["message"]]).lower()
    assert "nothing to restart" not in shown and "there's nothing" not in shown


def test_a_product_claimed_switched_on_and_installed_but_not_docked_is_named_though_nothing_docked_in_this_process():
    product_rows = [row("business-plan", "available"), row("digital-analytics", "docked"), row("eom", "available"),
                    row("paid-media", "not_installed", "none", False), row("financial-foundation", "failed")]
    browser = a_menu(product_rows, on("business-plan", "digital-analytics", "financial-foundation"))
    products = browser.products()
    assert products["restart"] == {"needed": True, "products": ["Business Plan Builder"]}, (
        "docked already, not claimed, not installed and failed are none of them brought in by a start")
    states = {one["key"]: one["state"] for one in products["bundle"]}
    assert states == {"business-plan": "waiting_restart", "digital-analytics": "ready", "eom": "installed",
                      "financial-foundation": "claimed"}


def test_a_product_the_buyer_turned_off_is_not_named_since_a_start_docks_nothing_that_is_off():
    off = {"business-plan": {"on": False, "since": None, "by": None, "why": "switch"}}
    browser = a_menu([row("business-plan", "available")], off)
    assert "restart" not in browser.products()


def test_a_client_that_has_the_products_docked_here_still_needs_the_restart_for_one_the_next_start_will_dock():
    browser = a_menu([row("business-plan", "docked"), row("digital-analytics", "available")],
                     on("business-plan", "digital-analytics"))
    page.note_brought_in("business-plan")
    page.note_client_listed()
    assert browser.products()["restart"] == {"needed": True, "products": ["Digital Analytics Manager"]}


def test_with_nothing_to_dock_at_start_and_the_client_listed_what_docked_here_the_restart_is_not_needed():
    browser = a_menu([row("business-plan", "docked")], on("business-plan"))
    page.note_brought_in("business-plan")
    page.note_client_listed()
    assert browser.products()["restart"] == {"needed": False, "products": ["Business Plan Builder"]}


INTENT = re.compile(r"# INTENT: code does .+; check expects .+; spec says .+")


def test_every_changed_copy_opens_with_its_own_intent_line():
    """It passes with no copies at all, as it must once his approved copies are applied and the .proposed files are gone."""
    problems = {}
    for path in sorted(pathlib.Path(__file__).parent.glob("*.proposed")):
        first = (path.read_text(encoding="utf-8").splitlines() or [""])[0]
        if not INTENT.fullmatch(first):
            problems[path.name] = first[:90]
    assert problems == {}, problems
