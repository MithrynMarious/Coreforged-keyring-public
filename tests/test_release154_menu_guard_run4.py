"""Release 1.5.4, the light menu guard's fourth run (CipherWard's recheck of run 3, E-1743):

- A launch whose address nobody spent counts as lost only while no tab is open. With a tab open (the reply is REFRESHED) the reply
  carries no fresh address: whoever holds the reply could spend it, rotate the cookie and push the buyer's working tab out.
- With the tab closed, a launch that never arrives still leaves a way back in, however many times that has happened before.
"""
import http.client
import urllib.parse

import pytest

from coreforged_mcp import cfmcp_welcome_page as page
from test_release154_menu_guard import send, spend
from test_release154_menu_guard_run2 import _launches

_REAL_OPEN_BROWSER = page._open_browser


@pytest.fixture(autouse=True)
def _no_page_left_running():
    yield
    page.stop_page("the test ended")


def _tab_ask(url, cookie):
    """A tab's own ask for the page's status, as app.js sends it: the cookie and the tab header."""
    parts = urllib.parse.urlsplit(url)
    connection = http.client.HTTPConnection("127.0.0.1", parts.port, timeout=10)
    try:
        connection.putrequest("GET", "/menu/status", skip_host=True, skip_accept_encoding=True)
        connection.putheader("Host", f"127.0.0.1:{parts.port}")
        connection.putheader("Cookie", cookie)
        connection.putheader(page.TAB_HEADER, "1")
        connection.endheaders()
        return connection.getresponse().status
    finally:
        connection.close()


def _a_tab_open_after_a_launch_that_never_arrived(monkeypatch):
    """The buyer's browser arrived by the first address. A later launch is said to be taken and nobody arrives by its address, so
    a reply carries a way back in; the buyer goes back in by it and its tab asks. Returns the clock offset, the reply that carried
    the way back in, and the cookie the buyer was given."""
    launched, moved = _launches(monkeypatch, [True] * 4)
    first = page.open_page()
    assert send(first["url"]).status == 303
    moved[0] += page.OPENING_S + 1
    page.open_page()  # a launch said to be taken, by an address of its own, which nobody visits
    moved[0] += page.OPENING_S + 1
    back = page.open_page()  # the same launch again: it never arrived, so the reply carries a way back in
    assert len(launched) == 3 and launched[1] == launched[2] != first["url"] and back["url"] != first["url"]
    reply, cookie = spend(back["url"])
    assert reply.status == 303 and cookie, "the buyer goes back in by it"
    assert _tab_ask(back["url"], cookie) == 200, "and its tab asks: a tab is open"
    return moved, back, cookie


def test_a_reply_while_a_tab_is_open_carries_no_new_address_though_a_launch_never_arrived(monkeypatch):
    moved, back, cookie = _a_tab_open_after_a_launch_that_never_arrived(monkeypatch)
    again = page.open_page()  # asked again while the tab is open
    assert again["browser_opened"] == page.REFRESHED
    assert again["url"] == back["url"], "a tab is open, so the reply carries no new address"
    assert send(again["url"]).status == 403, "the one it carries is spent"
    assert _tab_ask(back["url"], cookie) == 200, "and the buyer's working tab was not pushed out"


def test_the_same_with_the_no_browser_variable_set(monkeypatch):
    launched, moved = _launches(monkeypatch, [])  # only for the clock it moves
    monkeypatch.setattr(page, "_open_browser", _REAL_OPEN_BROWSER)  # the real one, which answers the variable
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    first = page.open_page()
    assert send(first["url"]).status == 303
    moved[0] += page.OPENING_S + 1
    second = page.open_page()  # no browser is tried: the reply carries a way back in
    assert second["url"] != first["url"]
    reply, cookie = spend(second["url"])
    assert reply.status == 303 and cookie and _tab_ask(second["url"], cookie) == 200, "the buyer goes in and a tab asks"
    moved[0] += page.OPENING_S + 1  # the launch address that open_page made has waited unspent past OPENING_S
    assert _tab_ask(second["url"], cookie) == 200, "the tab is still asking"
    again = page.open_page()
    assert again["browser_opened"] == page.REFRESHED
    assert again["url"] == second["url"], "a tab is open, so the reply carries no new address"
    assert send(again["url"]).status == 403 and _tab_ask(second["url"], cookie) == 200, "and the tab was not pushed out"


def test_with_the_tab_closed_a_launch_that_never_arrives_again_leaves_a_way_back_in_again(monkeypatch):
    moved, back, cookie = _a_tab_open_after_a_launch_that_never_arrived(monkeypatch)
    moved[0] += page.TAB_OPEN_S + 1  # the tab stops asking: it is closed
    again = page.open_page()  # the launch is said to be taken once more, and does not arrive either
    assert again["browser_opened"] is True
    assert again["url"] != back["url"], "so the reply carries a way back in again"
    reply, _ = spend(again["url"])
    assert reply.status == 303, "and it works"
