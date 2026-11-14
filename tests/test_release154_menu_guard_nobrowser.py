"""Release 1.5.4, the light menu guard's way back in, run as the gateway runs it (CipherWard's full report, item 8 of the second
run): COREFORGED_NO_BROWSER=1 is a launch that isn't taken, and every other test sets it. Here the variable is set for real,
_open_browser is not replaced, and open_browser is left True. After the page's address is spent, the next reply carries a different
address, which works once and gives a valid cookie; the spent one still gets the spent page.
"""
import html

import pytest

from coreforged_mcp import cfmcp_welcome_page as page
from test_release154_menu_guard import PAGE_PATH, send, spend

REFUSED = "not tried: COREFORGED_NO_BROWSER is 1"


@pytest.fixture(autouse=True)
def _no_page_left_running():
    yield
    page.stop_page("the test ended")


def test_with_the_real_no_browser_variable_and_open_browser_left_true_a_spent_address_gets_a_way_back_in(monkeypatch):
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")  # the real variable: _open_browser is not replaced
    first = page.open_page()  # open_browser left True, as the gateway calls it
    assert first["browser_opened"] == REFUSED, "the variable refused the real launch"
    reply, cookie = spend(first["url"])  # the buyer's one click
    assert reply.status == 303 and cookie

    second = page.open_page()
    assert second["browser_opened"] == REFUSED
    assert second["url"] != first["url"], "no browser took the launch and the address is spent: a way back in"

    way = send(second["url"])
    assert way.status == 303 and way.header("Set-Cookie"), "the new address works"
    fresh = way.header("Set-Cookie").split(";", 1)[0]
    assert fresh != cookie, "and gives a cookie of its own"
    assert send(second["url"], path=PAGE_PATH + "/status", cookie=fresh).status == 200, "which is valid"
    assert send(second["url"], path=PAGE_PATH + "/status", cookie=cookie).status == 403, "and replaced the first"
    assert send(second["url"]).status == 403, "it works once"

    spent = send(first["url"])
    assert spent.status == 403 and html.unescape(spent.body.decode("utf-8")).count(page.SPENT_ADDRESS) == 1
    assert spent.header("Set-Cookie") is None, "the spent one still gets the spent page, and no cookie"
