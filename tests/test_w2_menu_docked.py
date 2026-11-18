"""The menu asks for the one restart only for a product that docked in this gateway: a claim whose dock was put off, or
whose product the buyer has turned off, reports the notice it always did and no restart line."""
import pytest

from coreforged_mcp import cfmcp_welcome_page as page
from test_w2_menu_visit import NAMES, SHARD_A, Browser, a_clean_page, rows  # noqa: F401  (a_clean_page is an autouse fixture)


@pytest.mark.parametrize("notice, docked", [
    (None, True), ("restart", False), ("turned_off_notice", False), ("turned_off_terminal_notice", False)])
def test_a_claim_is_marked_docked_only_when_nothing_put_the_dock_off(notice, docked):
    def run(request, steps):
        steps.step("tools", "running")
        steps.step("tools", "done")
        if notice:
            steps.notice(notice)
        steps.finish(NAMES["business-plan"])

    opened = page.open_page(pipeline=run, list_products=rows, open_browser=False)
    browser = Browser(opened["url"])
    assert browser.post("/claim", {"shard": SHARD_A})[0] == 202
    done = browser.wait_for(("done",))
    assert done["claimed"][0]["docked"] is docked
    assert done["notices"] == ([page.WORDS[notice]] if notice else [])


def test_the_keyrings_claim_is_never_marked_docked_since_it_comes_with_the_gateway():
    def run(request, steps):
        steps.step("tools", "done")
        steps.finish(NAMES["keyring"])

    opened = page.open_page(pipeline=run, list_products=rows, open_browser=False)
    browser = Browser(opened["url"])
    browser.post("/claim", {"shard": SHARD_A})
    assert browser.wait_for(("done",))["claimed"][0]["docked"] is False
