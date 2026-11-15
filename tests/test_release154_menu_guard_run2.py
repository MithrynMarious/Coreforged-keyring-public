# INTENT: code does spend the addresses replies hold the moment a launch is reported taken by an address of its own (cfmcp_welcome_page.py at b67e1e0: launched); check expects (test_an_address_a_reply_held_is_never_launched_later_and_dies_when_the_browser_goes_in_another_way) the first reply's address dead before the browser arrives; spec says (the light guard's third run, after CipherWard's recheck, E-1740) webbrowser.open saying True is not a browser that arrived, so those addresses die when the browser first spends an address made for a launch, in the same hold.
"""Release 1.5.4, the light menu guard's second run (CipherWard's check, E-1730):

- The cookie is set with SameSite=Lax, explicitly. A buyer who clicks the menu's link in a web page lands on the menu; a press is
  a POST, which Lax never sends from another site, and the exact Origin check stays.
- Each spend of an address mints a new cookie value, in the hold that spends it, and the one before stops working at that moment,
  so whoever spent an address first keeps no press rights once the buyer's browser spends a fresh one. A tab whose cookie was
  replaced is told what to do: its next ask is refused, and a reload shows the short page.
- When no browser took the launch (none was asked, or it didn't take it) and the address the reply carries is spent, the reply
  carries an unspent one instead, the buyer's way back in. When the browser takes a launch its address stays out of the reply, and
  an address that has gone into a reply is never launched later.

These tests speak to the server with the raw client of test_release154_menu_guard.py.
"""
import http.client
import json
import urllib.parse

import pytest

from coreforged_mcp import cfmcp_welcome_page as page
from test_release154_menu_guard import PAGE_PATH, Pressed, open_menu, send, spend, token_of
from test_s16_welcome_page import SHARD


@pytest.fixture(autouse=True)
def _no_browser_and_no_page_left_running(monkeypatch):
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    yield
    page.stop_page("the test ended")


def attributes(reply):
    return [part.strip().lower() for part in reply.header("Set-Cookie").split(";")][1:]


def press_from(url, origin, cookie):
    """A POST to the claim route as a page of another site would send it: with ``origin`` (None sends none) and ``cookie``."""
    parts = urllib.parse.urlsplit(url)
    data = json.dumps({"shard": SHARD}).encode("utf-8")
    connection = http.client.HTTPConnection("127.0.0.1", parts.port, timeout=10)
    try:
        connection.putrequest("POST", PAGE_PATH + "/claim", skip_host=True, skip_accept_encoding=True)
        connection.putheader("Host", f"127.0.0.1:{parts.port}")
        if origin is not None:
            connection.putheader("Origin", origin)
        connection.putheader("Content-Type", "application/json")
        connection.putheader("Content-Length", str(len(data)))
        if cookie is not None:
            connection.putheader("Cookie", cookie)
        connection.endheaders(data)
        answer = connection.getresponse()
        answer.read()
        return answer.status
    finally:
        connection.close()


def test_the_cookie_is_set_with_samesite_lax_explicitly():
    url = open_menu()
    attrs = attributes(send(url))
    assert "samesite=lax" in attrs and "samesite=strict" not in attrs and "samesite=none" not in attrs
    assert "httponly" in attrs and f"path={PAGE_PATH}" in attrs and not any(a.startswith("domain") for a in attrs)


def test_a_press_posted_from_another_site_is_refused_by_its_origin_cookie_or_not():
    pressed = Pressed()
    url = open_menu(pipeline=pressed)
    _, cookie = spend(url)
    for origin in ("http://localhost:9", "http://evil.example", "null", None):
        assert press_from(url, origin, cookie) == 403, origin
        assert press_from(url, origin, None) == 403, origin
    assert pressed.claims == []


def test_each_spend_mints_a_new_cookie_value_and_the_old_one_stops_working():
    pressed = Pressed()
    url = open_menu(pipeline=pressed)
    live = page._page
    _, first = spend(url)
    fresh = live.launch_address()  # an address of its own, as a browser launched again is given
    _, second = spend(fresh)
    assert first.split("=")[0] == second.split("=")[0] and first != second, "the same cookie, a new value"
    assert send(url, path=PAGE_PATH + "/status", cookie=first).status == 403, "the old value stops working at once"
    assert send(url, "POST", PAGE_PATH + "/claim", cookie=first, body={"shard": SHARD}).status == 403
    assert pressed.claims == []
    assert send(url, path=PAGE_PATH + "/status", cookie=second).status == 200
    assert send(url, "POST", PAGE_PATH + "/claim", cookie=second, body={"shard": SHARD}).status == 202


def test_a_tab_whose_cookie_was_replaced_is_refused_on_its_next_ask_and_told_what_to_do_on_a_reload():
    url = open_menu()
    live = page._page
    _, old = spend(url)
    spend(live.launch_address())  # the buyer's other browser spends a fresh address
    ask = send(url, path=PAGE_PATH + "/status", cookie=old)
    assert ask.status == 403 and ask.json == {"error": "forbidden"}, "the tab's script ends the page on any such answer"
    reload = send(url, path=PAGE_PATH, cookie=old)
    assert reload.status == 403 and page.SPENT_ADDRESS in reload.body.decode("utf-8"), "a reload says to open the menu again"


def test_two_addresses_spent_at_once_leave_exactly_one_cookie_that_works():
    url = open_menu()
    live = page._page
    first, second = live.launch_address(), live.launch_address()
    assert first != second
    results = {}
    import threading
    start = threading.Barrier(2)

    def go(name, address):
        start.wait(10)
        results[name] = spend(address)[1]

    threads = [threading.Thread(target=go, args=(name, address)) for name, address in (("a", first), ("b", second))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
    working = [name for name, cookie in results.items()
               if send(url, path=PAGE_PATH + "/status", cookie=cookie).status == 200]
    assert len(results) == 2 and len(working) == 1, "the last one minted works, the other was replaced"


def test_with_no_browser_and_a_spent_address_the_reply_carries_an_unspent_one():
    first = page.open_page(open_browser=False)
    assert send(first["url"]).status == 303  # the buyer's click spends it
    again = page.open_page(open_browser=False)
    assert again["url"] != first["url"] and str(again["browser_opened"]).startswith("not tried")
    assert page.open_page(open_browser=False)["url"] == again["url"], "the same one until it is spent: calls mint no more"
    assert send(again["url"]).status == 303 and send(again["url"]).status == 403
    assert page.open_page(open_browser=False)["url"] not in (first["url"], again["url"])


def _launches(monkeypatch, outcomes):
    """A browser that is given each launch in turn and answers with the next of ``outcomes``; the page's clock can be moved."""
    launched, moved = [], [0.0]
    real_clock, answers = page._clock, iter(outcomes)
    monkeypatch.setattr(page, "_clock", lambda: real_clock() + moved[0])
    monkeypatch.setattr(page, "_open_browser", lambda url, wanted: launched.append(url) or next(answers))
    return launched, moved


def test_a_browser_that_did_not_take_the_launch_leaves_the_buyer_a_way_back_in(monkeypatch):
    launched, moved = _launches(monkeypatch, [True, False])
    first = page.open_page()
    assert launched == [first["url"]], "the first launch spends the very address the first reply carries"
    assert send(first["url"]).status == 303
    moved[0] += page.OPENING_S + 1
    second = page.open_page()
    assert len(launched) == 2 and second["browser_opened"] is False
    assert second["url"] not in (first["url"], launched[1]), "an unspent address the reply never launched"
    assert send(second["url"]).status == 303, "and it works"


def test_an_address_a_reply_held_is_never_launched_later_and_dies_when_the_browser_goes_in_another_way(monkeypatch):
    launched, moved = _launches(monkeypatch, [False, True])
    first = page.open_page()  # the first launch is not taken: the reply carries its address, unspent
    assert launched == [first["url"]]
    second = page.open_page()  # the buyer asks again, and this launch is taken
    assert len(launched) == 2 and launched[1] != first["url"], "an address a reply held is not launched later"
    assert second["url"] == first["url"], "the browser took a launch, so the reply keeps the page's address"
    reply, cookie = spend(launched[1])  # the browser arrives by the address it was given
    assert reply.status == 303 and cookie, "the address the browser was given opens the menu"
    assert send(first["url"]).status == 403, "and the one the first reply held died when it did, not when the launch was reported taken"


def test_the_gateways_sentence_for_the_buyer_names_the_reply_s_address():
    assert "{url}" in page.WORDS["agent_line"] and "{url}" in page.WORDS["agent_line_email"]
