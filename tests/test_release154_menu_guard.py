# INTENT: code does set the cookie with SameSite=Strict and answer every reply after the spend with the spent address (cfmcp_welcome_page.py at 09320f0); check expects (the first-visit test and the reply test here) samesite=strict and the same address in every reply; spec says (the light guard's second run, after CipherWard's check, E-1730) SameSite=Lax set explicitly and, when no browser took the launch and the address is spent, a reply that carries an unspent one. The third run adds: the third reply of test_a_browser_launched_again_after_the_address_was_spent_is_given_an_address_of_its_own, made more than OPENING_S after a launch whose address nobody spent, carries a way back in (code did repeat the page's spent address).
"""Release 1.5.4, the light menu-address guard (the Magistrate's choice of 2026-11-14, "Build the light guard"):

- The menu's address works once. The browser's first visit spends it: the answer sets a cookie (HttpOnly, SameSite=Strict, the
  page's own Path, a Max-Age no longer than the page's life) and sends the browser on to the page at its own path, which holds no
  token.
- Every request under that path carries the cookie. A press without it, or with a wrong one, is refused and changes nothing, and so
  is a read: the address on its own presses nothing and reads nothing.
- A second visit with the spent address, and a visit to the page with no cookie, gets a short page that says to open the menu
  again (a DRAFT, SPENT_ADDRESS).
- Claude's reply still carries the address, as it did. A browser launched again after the address was spent is given an address
  of its own, which no reply holds, so opening the menu again never meets a spent one.

These tests speak to the server with http.client, each request on its own connection with exactly the headers it names, and know
nothing of the helpers the older tests share.
"""
import html
import http.client
import json
import logging
import re
import threading
import urllib.parse

import pytest

from coreforged_mcp import cfmcp_welcome_page as page
from test_s16_welcome_page import SHARD, wait_for

PAGE_PATH = "/menu"  # where the page lives once its address is spent
PRESSES = ["/claim", "/email", "/dock", "/undock", "/standing", "/gate"]


class Reply:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    def all(self, name):
        return [value for key, value in self.headers if key.lower() == name.lower()]

    def header(self, name):
        found = self.all(name)
        return found[0] if found else None

    @property
    def json(self):
        return json.loads(self.body)

    def everything(self) -> str:
        """Every header and the body, as one string to search."""
        return "\n".join(f"{k}: {v}" for k, v in self.headers) + "\n" + self.body.decode("latin-1")


def send(url, method="GET", path=None, *, cookie=None, body=None):
    """One request on its own connection: to ``path`` (the address's own path unless given), with the Host and, for a POST, the
    Origin, Content-Type and Content-Length a browser's own request carries, and a Cookie header only when ``cookie`` is given."""
    parts = urllib.parse.urlsplit(url)
    connection = http.client.HTTPConnection("127.0.0.1", parts.port, timeout=10)
    try:
        connection.putrequest(method, parts.path if path is None else path, skip_host=True, skip_accept_encoding=True)
        connection.putheader("Host", f"127.0.0.1:{parts.port}")
        data = None
        if method == "POST":
            data = json.dumps({} if body is None else body).encode("utf-8")
            connection.putheader("Origin", f"http://127.0.0.1:{parts.port}")
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", str(len(data)))
        if cookie is not None:
            connection.putheader("Cookie", cookie)
        connection.endheaders(data)
        response = connection.getresponse()
        return Reply(response.status, response.getheaders(), response.read())
    finally:
        connection.close()


def spend(url):
    """The browser's first visit: the reply, and the cookie it was given, as the browser sends it back (name=value)."""
    reply = send(url)
    given = reply.header("Set-Cookie")
    return reply, (given.split(";", 1)[0] if given else None)


class Pressed:
    """A pipeline that notes each claim it is given and finishes it."""

    def __init__(self):
        self.claims = []

    def __call__(self, request, steps):
        self.claims.append(request)
        steps.finish("a product")


def open_menu(**hooks):
    return page.open_page(open_browser=False, **hooks)["url"]


def token_of(url):
    return urllib.parse.urlsplit(url).path.strip("/")


@pytest.fixture(autouse=True)
def _no_browser_and_no_page_left_running(monkeypatch):
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    yield
    page.stop_page("the test ended")


def test_a_press_that_carries_only_the_address_is_refused_and_changes_nothing():
    pressed = Pressed()
    url = open_menu(pipeline=pressed)
    answer = send(url, "POST", urllib.parse.urlsplit(url).path + "/claim", body={"shard": SHARD})
    assert answer.status in (403, 404), "the address alone presses nothing"
    assert pressed.claims == []
    assert page.current_page()["state"] == "ready" and page.current_page()["tries_left"] == page.TRIES


def test_the_first_visit_spends_the_address_and_sends_the_browser_on_to_the_page_without_it():
    url = open_menu()
    token = token_of(url)
    first = send(url)
    assert first.status == 303 and first.header("Location") == PAGE_PATH
    assert token not in first.everything(), "nothing in the answer names the address's token"
    (given,) = first.all("Set-Cookie")
    name, _, rest = given.partition("=")
    value, *attributes = [part.strip().lower() for part in rest.split(";")]
    assert name.startswith("cfmcp_menu") and len(value) >= 43 and value != token.lower(), "a secret of its own"
    assert "httponly" in attributes and "samesite=lax" in attributes and f"path={PAGE_PATH}" in attributes
    assert not any(attribute.startswith(("domain", "expires")) for attribute in attributes)
    (max_age,) = [int(attribute.split("=")[1]) for attribute in attributes if attribute.startswith("max-age=")]
    assert 0 < max_age <= page.LIFETIME_S, "only for the page's life"


def test_the_cookie_lasts_no_longer_than_the_page():
    url = page.open_page(open_browser=False, lifetime_s=60)["url"]
    attributes = [part.strip().lower() for part in send(url).header("Set-Cookie").split(";")]
    (max_age,) = [int(attribute.split("=")[1]) for attribute in attributes if attribute.startswith("max-age=")]
    assert 0 < max_age <= 60


def test_a_second_visit_with_the_spent_address_gets_the_short_page_and_no_cookie():
    url = open_menu()
    assert send(url).status == 303
    for path in (None, urllib.parse.urlsplit(url).path + "/"):  # the address with or without a trailing slash
        again = send(url, path=path)
        assert again.status == 403 and again.header("Content-Type").startswith("text/html")
        assert html.unescape(again.body.decode("utf-8")).count(page.SPENT_ADDRESS) == 1
        assert again.all("Set-Cookie") == [] and again.header("Location") is None
        assert token_of(url) not in again.everything() and len(again.body) < 2000


def test_the_spent_address_is_never_taken_twice_whatever_the_visit_carries():
    url = open_menu()
    _, cookie = spend(url)
    again = send(url, cookie=cookie)  # a browser never sends the page's cookie with the address, but a forged visit might
    assert again.status == 403 and again.all("Set-Cookie") == [] and again.header("Location") is None
    assert html.unescape(again.body.decode("utf-8")).count(page.SPENT_ADDRESS) == 1


@pytest.mark.parametrize("route", PRESSES)
def test_every_press_carries_the_cookie_and_one_without_it_or_with_a_wrong_one_is_refused(route):
    pressed = Pressed()
    url = open_menu(pipeline=pressed)
    _, cookie = spend(url)
    name, _, value = cookie.partition("=")
    tries = {"none": None, "a wrong value": f"{name}={'x' * len(value)}", "empty": f"{name}=",
             "another name": f"cfmcp_other={value}", "the value only": value}
    body = {"shard": SHARD, "name": "pmm", "on": True, "answer": "yes"}
    for label, sent in tries.items():
        answer = send(url, "POST", PAGE_PATH + route, cookie=sent, body=body)
        assert answer.status == 403 and answer.json == {"error": "forbidden"}, label
        assert answer.all("Set-Cookie") == [], label
    assert pressed.claims == []
    assert page.current_page()["state"] == "ready" and page.current_page()["tries_left"] == page.TRIES, "changes nothing"
    assert send(url, "POST", PAGE_PATH + route, cookie=cookie, body=body).status != 403, "with the cookie it reaches its route"


def test_with_the_cookie_a_claim_runs_to_its_end():
    pressed = Pressed()
    url = open_menu(pipeline=pressed)
    _, cookie = spend(url)
    assert send(url, "POST", PAGE_PATH + "/claim", cookie=cookie, body={"shard": SHARD}).status == 202
    wait_for(lambda: pressed.claims)
    done = wait_for(lambda: (lambda s: s if s.json["state"] == "done" else None)(
        send(url, path=PAGE_PATH + "/status", cookie=cookie)))
    assert done.status == 200


def test_the_page_and_every_read_need_the_cookie_too():
    url = open_menu()
    _, cookie = spend(url)
    for route, kind in [("", "text/html"), ("/", "text/html"), ("/app.js", "text/javascript"), ("/app.css", "text/css"),
                        ("/status", "application/json"), ("/products", "application/json")]:
        answered = send(url, path=PAGE_PATH + route, cookie=cookie)
        assert answered.status == 200 and answered.header("Content-Type").startswith(kind), route
        refused = send(url, path=PAGE_PATH + route)
        assert refused.status == 403 and refused.all("Set-Cookie") == [], route
        assert (page.SPENT_ADDRESS in html.unescape(refused.body.decode("utf-8"))) == (kind == "text/html"), route
        if kind != "text/html":
            assert refused.json == {"error": "forbidden"}, route
    assert send(url, path=PAGE_PATH + "/status", cookie="cfmcp_menu_0=wrong").status == 403


def test_the_page_names_its_own_path_and_no_token_and_the_address_s_old_routes_are_gone():
    url = open_menu()
    token = token_of(url)
    _, cookie = spend(url)
    shown = send(url, path=PAGE_PATH, cookie=cookie).body.decode("utf-8")
    assert f"{PAGE_PATH}/app.js" in shown and f"{PAGE_PATH}/app.css" in shown and token not in shown
    for route in ("/status", "/app.js", "/app.css", "/products"):  # the address's own routes: only the address itself is one
        assert send(url, path=f"/{token}{route}", cookie=cookie).status in (403, 404), route
    assert send(url, "POST", f"/{token}/claim", cookie=cookie, body={"shard": SHARD}).status in (403, 404)


def test_claudes_reply_still_carries_the_address_before_and_after_the_browser_spends_it():
    first = page.open_page(open_browser=False)
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+/[A-Za-z0-9_-]{43}", first["url"])
    assert first["url"] == page.current_page()["url"]
    spend(first["url"])
    assert page.open_page(open_browser=False)["url"] != first["url"], "no browser took a launch and it is spent: a way back in"
    assert first["url"] == page.current_page()["url"], "the page's own address is as it always was"


def test_a_browser_launched_again_after_the_address_was_spent_is_given_an_address_of_its_own(monkeypatch):
    launched, moved = [], [0.0]
    real_clock = page._clock
    monkeypatch.setattr(page, "_clock", lambda: real_clock() + moved[0])
    monkeypatch.setattr(page, "_open_browser", lambda url, wanted: launched.append(url) or True)
    first = page.open_page()
    assert launched == [first["url"]], "the first launch spends the very address the reply carries"
    assert spend(first["url"])[0].status == 303
    moved[0] += page.OPENING_S + 1  # the browser's tab has been quiet, so opening the menu opens the browser again
    second = page.open_page()
    assert second["url"] == first["url"], "the reply is as it was"
    assert len(launched) == 2 and launched[1] != first["url"], "a spent address is never launched again"
    assert urllib.parse.urlsplit(launched[1]).port == urllib.parse.urlsplit(first["url"]).port
    moved[0] += page.OPENING_S + 1
    third = page.open_page()  # the launch's address is still unspent after OPENING_S: nobody arrived by it
    assert launched[2] == launched[1], "calling again mints no launch address while one waits"
    assert third["url"] != first["url"], "and the reply carries a way back in"
    reply, cookie = spend(launched[1])
    assert reply.status == 303 and cookie, "the address the launch was given opens the page"
    assert send(first["url"]).status == 403, "and the one in the reply stays spent"
    assert send(launched[1]).status == 403, "each works once"


def test_two_browsers_racing_for_one_address_are_given_one_cookie():
    url = open_menu()
    results, start = [], threading.Barrier(8)

    def visit():
        start.wait(10)
        results.append(send(url))

    threads = [threading.Thread(target=visit) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
    assert sorted(reply.status for reply in results) == [303] + [403] * 7
    assert sum(1 for reply in results if reply.all("Set-Cookie")) == 1


def test_a_cookie_from_another_page_is_refused():
    _, old_cookie = spend(open_menu())
    page.stop_page("a new page")
    url = open_menu(pipeline=Pressed())
    assert send(url, path=PAGE_PATH + "/status", cookie=old_cookie).status == 403
    assert send(url, "POST", PAGE_PATH + "/claim", cookie=old_cookie, body={"shard": SHARD}).status == 403


def test_every_answer_the_guard_adds_carries_the_security_headers_and_none_names_access_control():
    url = open_menu()
    answers = [send(url), send(url), send(url, path=PAGE_PATH + "/status"), send(url, path=PAGE_PATH)]  # a visit, a spent one, two with no cookie
    for answer in answers:
        for name, value in page.SECURITY_HEADERS:
            assert answer.all(name) == [value], name
        assert not any(key.lower().startswith("access-control") for key, _ in answer.headers)


def test_the_cookie_and_the_address_are_compared_in_constant_time_and_neither_is_logged(caplog, monkeypatch):
    compared = []
    real = page.hmac.compare_digest
    monkeypatch.setattr(page.hmac, "compare_digest", lambda a, b: compared.append((a, b)) or real(a, b))
    with caplog.at_level(logging.DEBUG):
        url = open_menu(pipeline=Pressed())
        _, cookie = spend(url)
        name, _, value = cookie.partition("=")
        wrong = "x" * len(value)
        send(url, "POST", PAGE_PATH + "/claim", cookie=f"{name}={wrong}", body={"shard": SHARD})
        send(url, "POST", PAGE_PATH + "/claim", cookie=cookie, body={"shard": SHARD})
        send(url)  # the spent address again
    assert any(wrong.encode() in pair for pair in compared), "a cookie that was presented went through compare_digest"
    assert any(token_of(url).encode() in pair for pair in compared), "and so did an address"
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert token_of(url) not in logged and value not in logged
