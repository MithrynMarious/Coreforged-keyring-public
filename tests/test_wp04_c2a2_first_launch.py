"""WP04 round C2a2: the menu's first launch is given an address of its own too, which no reply carries, so the page the owner's browser
opens is the owner's own screen. The address the reply carries dies when the owner's browser arrives by the launch's. A page with no
browser launch (none wanted, or none taken) is never the owner's screen. POST /menu/standing turns a standing yes on only on the
owner's screen, because that yes lets a product use keys."""
from __future__ import annotations

import pytest

from coreforged_mcp import cfmcp_gate as g
from coreforged_mcp import cfmcp_welcome_page as page
from coreforged_mcp.cfmcp_gate import Check, Gate
from test_release154_menu_guard import PAGE_PATH, send, spend
from test_release154_menu_guard_run2 import _launches


@pytest.fixture(autouse=True)
def _no_browser_and_no_page_left_running(monkeypatch, tmp_path):
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    yield
    page.stop_page("the test ended")


def serve_a_consequential_gate(monkeypatch, tmp_path):
    gate = Gate(step="s1", paths={"default": Check(buyer_does="Did you click Connect?", sources=("elicit", "page", "tty"),
                                                   stakes="consequential", verb="spends")})
    journey_path = str(tmp_path / "j.json")
    monkeypatch.setattr(page, "_gate_owner", lambda name, plugin=None: (gate, journey_path))
    return gate


def answer(url, cookie, gate):
    return send(url, "POST", PAGE_PATH + "/gate", cookie=cookie, body={"gate": gate.step, "product": "stand-in", "answer": "yes"})


def test_the_first_launch_is_given_an_address_no_reply_carries(monkeypatch):
    launched, _ = _launches(monkeypatch, [True])
    first = page.open_page()
    assert len(launched) == 1 and launched[0] != first["url"]
    assert launched[0].rsplit("/", 1)[0] == first["url"].rsplit("/", 1)[0], "the same page: the same origin"


def test_the_owners_browser_arriving_by_the_first_launch_is_the_owners_screen_and_the_replys_address_dies(monkeypatch, tmp_path):
    gate = serve_a_consequential_gate(monkeypatch, tmp_path)
    launched, _ = _launches(monkeypatch, [True])
    first = page.open_page()
    live = page._page
    reply, cookie = spend(launched[0])
    assert reply.status == 303 and cookie and live.owner_screen() is True
    assert send(first["url"]).status == 403, "the address the AI was given is spent with no cookie"
    assert live.owner_screen() is True, "and it can't take the page back"
    assert answer(first["url"], cookie, gate).json["verdict"] == "pass"


def test_the_address_the_reply_carries_is_never_the_owners_screen(monkeypatch, tmp_path):
    gate = serve_a_consequential_gate(monkeypatch, tmp_path)
    launched, _ = _launches(monkeypatch, [True])
    first = page.open_page()
    reply, cookie = spend(first["url"])  # whoever holds the reply's address spends it first
    assert page._page.owner_screen() is False
    assert answer(first["url"], cookie, gate).json["assumption"] == page.ANSWERED_ELSEWHERE_DRAFT
    reply, cookie = spend(launched[0])  # then the owner's browser arrives by its own
    assert reply.status == 303 and page._page.owner_screen() is True, "and it takes the page, retiring the other cookie"
    assert answer(first["url"], cookie, gate).json["verdict"] == "pass"


def test_fresh_gives_the_new_page_the_same_treatment(monkeypatch, tmp_path):
    gate = serve_a_consequential_gate(monkeypatch, tmp_path)
    launched, _ = _launches(monkeypatch, [True, True])
    page.open_page()
    fresh = page.open_page(fresh=True)
    assert len(launched) == 2 and launched[1] != fresh["url"], "the new page's launch is not the address its reply carries"
    reply, cookie = spend(launched[1])
    assert page._page.owner_screen() is True and answer(fresh["url"], cookie, gate).json["verdict"] == "pass"


@pytest.mark.parametrize("took", [False, "not tried"])
def test_a_page_whose_browser_was_not_launched_or_not_taken_is_never_the_owners_screen(monkeypatch, took):
    if took is False:
        _launches(monkeypatch, [False])
        url = page.open_page()["url"]
    else:
        url = page.open_page(open_browser=False)["url"]
    spend(url)
    assert page._page.owner_screen() is False


def test_the_page_the_command_line_reports_hands_its_own_address_on_as_held():
    page.open_page(open_browser=False)
    live = page._page
    live._addresses[live._token][1] = False  # as if no reply had carried it
    assert page.current_page()["url"].endswith(live.token)
    assert live._addresses[live._token][1] is True


# --- POST /menu/standing: turning a standing yes on uses a key ---

def standing_menu(calls):
    def switch(name, on):
        calls.append((name, on))
        return {"on": on, "since": "2026-11-18T10:00:00+00:00" if on else None, "by": "menu" if on else None, "code": None}
    return page.open_page(open_browser=False, standing_yes=lambda: {}, switch_standing_yes=switch)["url"]


def switch(url, cookie, on):
    return send(url, "POST", PAGE_PATH + "/standing", cookie=cookie, body={"name": "digital-analytics", "on": on})


def test_a_page_the_ai_was_given_the_address_of_cannot_turn_a_standing_yes_on():
    calls = []
    url = standing_menu(calls)
    _, cookie = spend(url)
    reply = switch(url, cookie, True)
    assert reply.status == 200 and reply.json["code"] == "elsewhere" and reply.json["on"] is None
    assert calls == [], "the hook never ran"
    assert page.WORDS["standing_elsewhere"] == page.STANDING_ELSEWHERE_DRAFT


def test_the_owners_own_screen_turns_it_on():
    calls = []
    url = standing_menu(calls)
    live = page._page
    spend(url)
    _, cookie = spend(live.launch_address())
    assert live.owner_screen() is True
    reply = switch(url, cookie, True)
    assert reply.json["on"] is True and reply.json["code"] is None and calls == [("digital-analytics", True)]


def test_turning_a_standing_yes_off_is_open_to_any_page_since_it_takes_a_permission_away():
    calls = []
    url = standing_menu(calls)
    _, cookie = spend(url)
    reply = switch(url, cookie, False)
    assert reply.json["on"] is False and calls == [("digital-analytics", False)]
