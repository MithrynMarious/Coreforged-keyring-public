"""Release 1.5.4, the light menu guard's third run (CipherWard's recheck, E-1740):

- A launch that is only said to be taken is not a browser that arrived (webbrowser.open says True when a launch started, not when the
  buyer's browser got there: WSL, SSH, a gateway in another session). So the addresses replies hold die when the browser first
  spends an address made for a launch, in the same hold, and not when a launch is merely reported taken. And once the last launch's
  address is still unspent after OPENING_S, a reply carries a way back in.
- The reply's address and the launch's address are never pushed out of the sixteen an address book keeps.
"""
import pytest

from coreforged_mcp import cfmcp_welcome_page as page
from test_release154_menu_guard import send, spend
from test_release154_menu_guard_run2 import _launches


@pytest.fixture(autouse=True)
def _no_page_left_running():
    yield
    page.stop_page("the test ended")


def test_a_launch_said_to_be_taken_that_never_arrives_leaves_the_buyer_a_way_back_in(monkeypatch):
    launched, moved = _launches(monkeypatch, [True, True, True])
    first = page.open_page()
    assert send(first["url"]).status == 303  # the buyer's browser arrived by the first address
    moved[0] += page.OPENING_S + 1
    second = page.open_page()  # a launch said to be taken, by an address of its own
    assert second["url"] != first["url"], "the buyer arrived by the reply's address, so the launch's own is the one nobody visited, and the reply carries a way back in"
    moved[0] += page.OPENING_S + 1  # and nobody has arrived by the launch's address
    third = page.open_page()
    assert len(launched) == 3 and launched[1] == launched[2] != first["url"], "launched again by the address nobody visited"
    assert third["url"] != first["url"], "after OPENING_S the reply carries a way back in"
    assert page.open_page()["url"] == third["url"], "the same one until it is spent: calls mint no more"
    reply, cookie = spend(third["url"])
    assert reply.status == 303 and cookie, "and it works"


def test_a_later_launch_said_to_be_taken_retires_nothing_the_buyer_holds(monkeypatch):
    launched, moved = _launches(monkeypatch, [False, False, True])
    first = page.open_page()
    assert send(first["url"]).status == 303
    second = page.open_page()  # not taken: the reply carries a way back in
    assert second["url"] != first["url"]
    third = page.open_page()  # said to be taken, and nobody arrives by it
    assert third["browser_opened"] is True and third["url"] == second["url"]
    assert send(second["url"]).status == 303, "the way back in the buyer was given still works"


def test_the_addresses_replies_hold_die_when_the_browser_arrives_by_a_launch_address_and_not_before(monkeypatch):
    launched, moved = _launches(monkeypatch, [False, True])
    first = page.open_page()  # not taken: the reply carries the page's own address, unspent
    second = page.open_page()  # taken, by an address of its own
    assert len(launched) == 2 and launched[1] != first["url"] and second["url"] == first["url"]
    live = page._page
    own = live._addresses[live._token]
    assert own[0] is False, "the browser has not arrived, so the address in the reply is not retired"
    reply, cookie = spend(launched[1])
    assert reply.status == 303 and cookie
    assert own[0] is True and send(first["url"]).status == 403, "it died when the browser arrived"


def test_the_reply_address_and_the_launch_address_are_never_evicted_from_the_sixteen(monkeypatch):
    launched, moved = _launches(monkeypatch, [False, False, True])
    first = page.open_page()
    assert send(first["url"]).status == 303
    second = page.open_page()  # not taken: the reply carries a way back in
    live = page._page
    with live._lock:
        for _ in range(page.MAX_ADDRESSES):
            live._mint()  # sixteen more, as many as it keeps
    third = page.open_page()  # taken
    assert third["browser_opened"] is True and third["url"] == second["url"], "the live reply address was not pushed out"
    assert len(launched) == 3 and launched[2] == launched[1], "nor the live launch address"
    assert send(third["url"]).status == 303
