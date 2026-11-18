# INTENT: code does give the menu one list in one card (id bundle) and no Your products card; check expects a section your-products headed "Your products"; spec says his words, 2026-11-18: "Only one swap on the colors. Businees plan gets the more commanding red/rose and Financial gets greens (money). Agree on removing the color name, carrying the look throuhout the pages amd on your other recommendation" and, on the page he decided, "One list in the menu, not two. The bundle view is the one list, with each product's version folded in."
# INTENT: code does say your AI assistant, not Claude, in the success line the page shows when a claim is done; check expects that sentence to read 'Go back to Claude and say: Start my ...'; spec says product text says your AI assistant unless a step is client-specific, so the check reads 'Go back to your AI assistant and say: Start my ...'.
# INTENT: code does take a request to the page's address with no cookie and answer it; check expects (request(), claim(), update() and status() here, which the other welcome-page tests import) to reach the page that way; spec says (the light guard, his choice of 2026-11-14) the address works once and every press carries the cookie, so the helper makes the browser's first visit, keeps its cookie, and sends every request to the page's own path with it. The second run adds: the helper knows every address the page has made, and in test_a_second_open_returns_the_same_page_starts_nothing_new_and_opens_the_browser_once the third reply, made after the address was spent with no browser, carries a new unspent address (code did repeat the spent one). The two HTML-link asserts in test_the_page_holds_every_contract_element_id_and_no_inline_script_or_style, the script's src and the stylesheet's href, moved from /<token> to /menu.
"""UNBOXING-228 S-16: the welcome page's server, the page and the contract it keeps open (cfmcp_welcome_page.py).

The page is the first version of the CoreForged menu: a buyer pastes the shard from their email (and, the first time,
the email they bought with) into a page served on 127.0.0.1 behind a one-time token, watches the steps finish, and
sees their products and the email on file. What a claim does is a pipeline passed in, and so are the email hooks, so
these tests pass fakes and the module makes no network call but to its own server. They talk to it with http.client,
so the Host and Origin headers are exactly what each test says. No test opens a browser (COREFORGED_NO_BROWSER=1, or
webbrowser.open replaced by a fake), and every test stops its page.
"""
import html.parser
import http.client
import importlib.util
import json
import logging
import re
import socket
import threading
import time
import types
import urllib.parse
from datetime import datetime, timedelta, timezone

import pytest

from coreforged_mcp import cfmcp_welcome_page as page
from test_pmm_wheel import _build_wheel

SHARD = "5eedc0de" * 8  # made up: 64 hex characters
EMAIL = "canary.7f3a@example.invalid"  # made up
MASKED = "c***@e***.invalid"
SPACED_SHARD = " " + "\n".join(SHARD[i:i + 16] for i in range(0, 64, 16)) + "\t\u00a0"

SECURITY = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                                "connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'"),
}
CONTRACT_IDS = ["add-product", "shard-form", "shard", "email-row", "email", "email-note", "send", "steps",
                "step-identity", "step-download", "step-guides", "step-tools", "step-next", "message", "notices",
                "expires", "bundle", "products", "email-on-file", "email-masked", "update-email", "email-form",
                "new-email", "save-email", "email-message"]
WORDS = page.WORDS
_DEFAULT = object()


@pytest.fixture(autouse=True)
def _no_browser_and_no_page_left_running(monkeypatch):
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    yield
    page.stop_page("the test ended")


class Answer:
    def __init__(self, status: int, headers: list[tuple[str, str]], body: bytes):
        self.status, self.headers, self.body = status, headers, body

    @property
    def json(self):
        return json.loads(self.body)

    def header(self, name: str) -> str | None:
        found = [value for key, value in self.headers if key.lower() == name.lower()]
        return found[0] if found else None

    def text(self) -> str:
        """Everything the answer carries, headers and body, as one string to search."""
        return "\n".join(f"{k}: {v}" for k, v in self.headers) + "\n" + self.body.decode("latin-1")


_COOKIES: dict[str, str | None] = {}  # a page's token -> the cookie its address's first visit was given, as name=value


def _own_address(path: str):
    """The live page, when ``path`` is the path of one of its addresses (a token, with or without a trailing slash), else None.
    A reply can carry another address than the page's first, once that is spent and no browser took the launch."""
    live = page._page
    if live is None:
        return None
    with live._lock:
        tokens = [token.decode("ascii") for token in live._addresses]
    return live if any(path in (f"/{token}", f"/{token}/") for token in tokens) else None


def cookie_for(url: str) -> str | None:
    """The cookie that gives a request the standing of the buyer's browser. The page's address works once, so the first
    request to it is a visit of the browser's own, which spends the address and is given the cookie; every request after
    carries that one. A url that is not the live page's own address has none."""
    parts = urllib.parse.urlsplit(url)
    live = _own_address(parts.path)
    if live is None:
        return None
    if live.token not in _COOKIES:
        connection = http.client.HTTPConnection(page.LOOPBACK, parts.port, timeout=10)
        try:
            connection.putrequest("GET", parts.path, skip_host=True, skip_accept_encoding=True)
            connection.putheader("Host", f"127.0.0.1:{parts.port}")
            connection.endheaders()
            visit = connection.getresponse()
            visit.read()
            given = visit.getheader("Set-Cookie")
            _COOKIES[live.token] = given.split(";", 1)[0] if given else None
        finally:
            connection.close()
    return _COOKIES[live.token]


def where(url: str, route: str = "") -> tuple[str, str | None]:
    """Where a request to the page at ``url`` goes, and the cookie it carries: the page's own path and the cookie for the
    live page's address, else ``url``'s own path and none."""
    path = urllib.parse.urlsplit(url).path
    if _own_address(path) is None:
        return path + route, None
    return page.PAGE_PATH + route, cookie_for(url)


def request(url: str, method: str = "GET", route: str = "", *, body=None, host=_DEFAULT, origin=_DEFAULT,
            content_type: str | None = "application/json", extra=(), cookie=_DEFAULT) -> Answer:
    """One request on its own connection, with exactly these headers: Host (the page's own unless given; None sends
    none), and for a POST, Origin (likewise) and the body's Content-Type and Content-Length. To the live page's address it
    goes as the buyer's browser does: to the page's own path, with the cookie the address's first visit was given (cookie
    None sends none, a string sends that one)."""
    parts = urllib.parse.urlsplit(url)
    own = _own_address(parts.path) is not None
    target = (page.PAGE_PATH if own else parts.path) + (f"?{parts.query}" if parts.query else "") + route
    if own and cookie is _DEFAULT:
        cookie = cookie_for(url)
    connection = http.client.HTTPConnection(page.LOOPBACK, parts.port, timeout=10)
    try:
        connection.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
        host = f"127.0.0.1:{parts.port}" if host is _DEFAULT else host
        if host is not None:
            connection.putheader("Host", host)
        if cookie not in (None, _DEFAULT):
            connection.putheader("Cookie", cookie)
        data = None
        if method == "POST":
            origin = f"http://127.0.0.1:{parts.port}" if origin is _DEFAULT else origin
            if origin is not None:
                connection.putheader("Origin", origin)
            data = b"" if body is None else body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            if content_type is not None:
                connection.putheader("Content-Type", content_type)
            connection.putheader("Content-Length", str(len(data)))
        for name, value in extra:
            connection.putheader(name, value)
        connection.endheaders(data or None)
        response = connection.getresponse()
        return Answer(response.status, response.getheaders(), response.read())
    finally:
        connection.close()


def claim(url: str, body, **headers) -> Answer:
    return request(url, "POST", "/claim", body=body, **headers)


def update(url: str, body, **headers) -> Answer:
    return request(url, "POST", "/email", body=body, **headers)


def status(url: str) -> dict:
    answer = request(url, "GET", "/status")
    assert answer.status == 200, answer.body
    return answer.json


def wait_for(check, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.02)


def settled(url: str, state: str) -> dict:
    return wait_for(lambda: (lambda s: s if s["state"] == state else None)(status(url)))


class Recorder:
    """A pipeline that records each ClaimRequest and then runs ``script(steps)``."""

    def __init__(self, script=None):
        self.requests = []
        self.script = script or (lambda steps: steps.finish("Digital Analytics"))

    def __call__(self, request, steps):
        self.requests.append(request)
        self.script(steps)


class Held:
    """A pipeline that hands its Steps to the test and waits until the test lets it go. Each claim waits on its own
    event, so letting one go never lets a later one through."""

    def __init__(self):
        self.requests, self.all_steps, self._releases = [], [], []
        self.started = threading.Event()

    @property
    def steps(self):
        return self.all_steps[-1]

    def let_go(self):
        for release in self._releases:
            release.set()

    @property
    def release(self):
        """For held.release.set(): lets every claim so far go."""
        return types.SimpleNamespace(set=self.let_go)

    def __call__(self, request, steps):
        release = threading.Event()
        self.requests.append(request)
        self.all_steps.append(steps)
        self._releases.append(release)
        self.started.set()
        release.wait(10)


@pytest.fixture
def held():
    pipeline = Held()
    yield pipeline
    pipeline.let_go()


def _jump_the_clock(monkeypatch, seconds: float) -> None:
    real = time.monotonic
    monkeypatch.setattr(page, "_clock", lambda: real() + seconds)


def _token(url: str) -> str:
    return urllib.parse.urlsplit(url).path[1:]


# --- the bind, the token and the routes ------------------------------------------------------------------------------

def test_the_page_binds_127_0_0_1_on_a_port_the_os_picks_behind_a_32_byte_token():
    opened = page.open_page()
    found = re.fullmatch(r"http://127\.0\.0\.1:(\d+)/([A-Za-z0-9_-]+)", opened["url"])
    assert found, opened["url"]
    port, token = int(found.group(1)), found.group(2)
    assert port > 0 and len(token) == 43, "secrets.token_urlsafe(32): 32 random bytes, 43 URL-safe characters"
    assert page._page._server.server_address == ("127.0.0.1", port)
    assert page._page._server.allow_reuse_address is False
    assert opened["state"] == "ready" and opened["browser_opened"] == "not tried: COREFORGED_NO_BROWSER is 1"
    assert page.current_page() == {"url": opened["url"], "expires_at": opened["expires_at"], "state": "ready",
                                   "tries_left": 5}


@pytest.mark.parametrize("host", ["localhost:{port}", "127.0.0.1", "127.0.0.1:1", "evil.example", "evil.example:{port}",
                                  "[::1]:{port}", "127.0.0.1:{port}.evil.example", None])
def test_a_request_whose_host_is_not_127_0_0_1_and_the_port_is_refused_with_403(host):
    url = page.open_page()["url"]
    port = urllib.parse.urlsplit(url).port
    host = host.format(port=port) if host else None
    assert request(url, host=host).status == 403
    assert request(url, "GET", "/status", host=host).status == 403
    answer = claim(url, {"shard": SHARD}, host=host)
    assert answer.status == 403 and answer.json == {"error": "forbidden"}
    assert status(url)["tries_left"] == 5


def test_a_request_that_names_the_host_twice_is_refused_with_403():
    url = page.open_page()["url"]
    port = urllib.parse.urlsplit(url).port
    assert request(url, extra=[("Host", f"127.0.0.1:{port}")]).status == 403


@pytest.mark.parametrize("path", ["/", "/{token}x", "/{short}", "/{token}/nope", "/{token}/status/", "/{token}/claim",
                                  "/{token}/app.js/", "/app.js", "/status", "/{token}/status?x=1", "//{token}"])
def test_a_wrong_or_missing_token_or_route_answers_404(path):
    url = page.open_page()["url"]
    token = _token(url)
    target = path.format(token=token, short=token[:-1])
    parts = urllib.parse.urlsplit(url)
    answer = request(f"http://{parts.netloc}{target}")
    assert answer.status == 404 and answer.json == {"error": "no_such_page"}
    assert token not in answer.body.decode("latin-1")


def test_a_post_to_a_get_route_answers_404_and_a_get_of_a_post_route_answers_404():
    url = page.open_page()["url"]
    assert request(url, "POST", "/status", body={}).status == 404
    assert request(url, "GET", "/claim").status == 404
    assert request(url, "GET", "/email").status == 404


@pytest.mark.parametrize("method", ["OPTIONS", "HEAD", "PUT", "DELETE", "PATCH", "TRACE", "PROPFIND"])
def test_every_method_but_get_and_post_answers_405_options_included(method):
    url = page.open_page()["url"]
    for route in ("", "/status", "/claim", "/email", "/nope"):
        answer = request(url, method, route, extra=[("Origin", "http://evil.example"),
                                                    ("Access-Control-Request-Method", "POST")])
        assert answer.status == 405, (method, route)
        assert answer.header("Allow") == "GET, POST"
        assert not [k for k, _ in answer.headers if k.lower().startswith("access-control-")]
        assert answer.body == (b"" if method == "HEAD" else b'{"error": "method_not_allowed"}')


def test_the_page_is_served_at_its_address_with_or_without_a_trailing_slash():
    url = page.open_page()["url"]
    assert request(url).body == request(url, "GET", "/").body


# --- the headers -----------------------------------------------------------------------------------------------------

def test_every_answer_carries_the_security_headers_exactly_and_none_names_access_control(held):
    url = page.open_page(pipeline=held)["url"]
    answers = {
        "page": request(url),
        "app.js": request(url, "GET", "/app.js"),
        "app.css": request(url, "GET", "/app.css"),
        "status": request(url, "GET", "/status"),
        "products": request(url, "GET", "/products"),
        "404": request(url, "GET", "/nope"),
        "403 host": request(url, host="evil.example"),
        "405": request(url, "OPTIONS"),
        "403 origin": claim(url, {"shard": SHARD}, origin="http://evil.example"),
        "415": claim(url, {"shard": SHARD}, content_type="text/plain"),
        "413": claim(url, b"x" * 5000),
        "400": claim(url, b"{not json"),
        "400 email": update(url, {"email": "not an email"}),
        "200 email": update(url, {"email": EMAIL}),
        "202": claim(url, {"shard": SHARD}),
        "409": claim(url, {"shard": SHARD}),
    }
    held.let_go()
    settled(url, "server_error")
    answers["400 shard"] = claim(url, {"shard": "nope"})
    expected = [200, 200, 200, 200, 200, 404, 403, 405, 403, 415, 413, 400, 400, 200, 202, 409, 400]
    assert [a.status for a in answers.values()] == expected
    for name, answer in answers.items():
        for header, value in SECURITY.items():
            assert [v for k, v in answer.headers if k.lower() == header.lower()] == [value], (name, header)
        assert not [k for k, _ in answer.headers if k.lower().startswith("access-control-")], name
        assert answer.header("Server") is not None and "Python" not in answer.header("Server")


def test_an_error_the_stdlibs_request_parsing_raises_carries_the_headers_and_never_quotes_the_request_line():
    url = page.open_page()["url"]
    port = urllib.parse.urlsplit(url).port
    for line in (f"GET /{_token(url)}/{SHARD} HTTP/9.9", f"GET /{_token(url)} {SHARD} HTTP/1.0 extra"):
        with socket.create_connection(("127.0.0.1", port), timeout=10) as conn:
            conn.sendall(f"{line}\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
            raw = b""
            while chunk := conn.recv(65536):
                raw += chunk
        head, _, body = raw.decode("latin-1").partition("\r\n\r\n")
        assert head.split()[1] in ("400", "505"), head
        assert body == '{"error": "bad_request"}'
        for header, value in SECURITY.items():
            assert f"\r\n{header}: {value}\r\n" in head + "\r\n"
        assert SHARD not in raw.decode("latin-1") and _token(url) not in raw.decode("latin-1")


# --- the POST checks -------------------------------------------------------------------------------------------------

def _post_refusals(port: int, route: str):
    good = {"shard": SHARD} if route == "/claim" else {"email": EMAIL}
    wrong_type = {"shard": 7} if route == "/claim" else {"email": ["x"]}
    return [
        ("no Origin", dict(body=good, origin=None), 403),
        ("a foreign Origin", dict(body=good, origin="http://evil.example"), 403),
        ("localhost as the Origin", dict(body=good, origin=f"http://localhost:{port}"), 403),
        ("https as the Origin", dict(body=good, origin=f"https://127.0.0.1:{port}"), 403),
        ("the null Origin", dict(body=good, origin="null"), 403),
        ("two Origins", dict(body=good, extra=[("Origin", f"http://127.0.0.1:{port}")]), 403),
        ("text/plain", dict(body=good, content_type="text/plain"), 415),
        ("a form's type", dict(body=good, content_type="application/x-www-form-urlencoded"), 415),
        ("no Content-Type", dict(body=good, content_type=None), 415),
        ("a body over 4096 bytes", dict(body=json.dumps({**good, "pad": "x" * 4100}).encode()), 413),
        ("no body", dict(body=b""), 413),
        ("bad JSON", dict(body=b'{"shard": '), 400),
        ("not UTF-8", dict(body=b'{"shard": "\xff"}'), 400),
        ("a JSON array", dict(body=[good]), 400),
        ("JSON nested past Python's limit", dict(body=b"[" * 2000 + b"]" * 2000), 400),
        ("a wrong type", dict(body=wrong_type), 400),
        ("confirm_email not a bool", dict(body={**good, "confirm_email": "yes"}), 400),
        ("confirm_email as 1", dict(body={**good, "confirm_email": 1}), 400),
    ] + ([("an email that isn't a string", dict(body={"shard": SHARD, "email": None}), 400)] if route == "/claim"
         else [("no email", dict(body={"confirm_email": True}), 400)])


@pytest.mark.parametrize("route", ["/claim", "/email"])
def test_both_post_routes_refuse_a_missing_or_foreign_origin_the_wrong_type_size_or_json(route):
    seen = []
    url = page.open_page(pipeline=Recorder(), update_email=lambda e, c: seen.append(e) or {"state": "saved",
                                                                                         "masked": MASKED})["url"]
    port = urllib.parse.urlsplit(url).port
    for name, kwargs, code in _post_refusals(port, route):
        answer = request(url, "POST", route, **kwargs)
        assert answer.status == code, name
        assert set(answer.json) == {"error"}, name
    after = status(url)
    assert (after["state"], after["tries_left"]) == ("ready", 5)
    assert seen == []


@pytest.mark.parametrize("shard", ["", "5eed", SHARD[:-1], SHARD + "0", "g" * 64, SHARD[:-1] + "-",
                                   SHARD[:-1] + "\u0661"])
def test_a_shard_of_the_wrong_shape_answers_400_takes_a_try_and_sets_wrong_shard(shard):
    pipeline = Recorder()
    url = page.open_page(pipeline=pipeline)["url"]
    answer = claim(url, {"shard": shard, "email": EMAIL})
    assert answer.status == 400 and answer.json == {"error": "wrong_shard", "state": "wrong_shard"}
    after = status(url)
    assert (after["state"], after["tries_left"], after["message"]) == ("wrong_shard", 4, WORDS["wrong_shard"])
    assert pipeline.requests == []


@pytest.mark.parametrize("email", ["", "   ", "no-at-sign.example", "two@@example.com", "a@b@example.com",
                                   "inner space@example.com", "tab\there@example.com", "bell\x07@example.com",
                                   "zero\u200bwidth@example.com", "x" * 245 + "@example.com"])
def test_an_email_of_the_wrong_shape_answers_400_and_sets_wrong_email_without_taking_a_try(email):
    pipeline = Recorder()
    url = page.open_page(pipeline=pipeline)["url"]
    answer = claim(url, {"shard": SHARD, "email": email})
    assert answer.status == 400 and answer.json == {"error": "wrong_email", "state": "wrong_email"}
    after = status(url)
    assert (after["state"], after["tries_left"], after["message"]) == ("wrong_email", 5, WORDS["wrong_email"])
    assert pipeline.requests == []


def test_an_email_of_254_characters_passes_the_shape_check_and_255_does_not():
    pipeline = Recorder(lambda steps: steps.fail("not_found"))
    url = page.open_page(pipeline=pipeline)["url"]
    longest = "x" * 242 + "@example.com"
    assert len(longest) == 254 and claim(url, {"shard": SHARD, "email": longest}).status == 202
    settled(url, "not_found")
    assert claim(url, {"shard": SHARD, "email": "x" + longest}).status == 400


# --- the pipeline ----------------------------------------------------------------------------------------------------

def test_the_pipeline_gets_the_shard_without_whitespace_the_stripped_email_and_confirm_email():
    pipeline = Recorder()
    url = page.open_page(pipeline=pipeline)["url"]
    assert claim(url, {"shard": SPACED_SHARD, "email": f"  {EMAIL}\t", "confirm_email": True}).json == {
        "state": "sending"}
    settled(url, "done")
    assert pipeline.requests == [page.ClaimRequest(shard=SHARD, email=EMAIL, confirm_email=True)]
    shown = repr(pipeline.requests[0])
    assert SHARD not in shown and EMAIL not in shown and "confirm_email=True" in shown


def test_the_pipeline_gets_none_for_the_email_and_false_for_confirm_email_when_the_page_sends_neither():
    pipeline = Recorder()
    url = page.open_page(pipeline=pipeline)["url"]
    assert claim(url, {"shard": SHARD.upper()}).status == 202
    settled(url, "done")
    assert pipeline.requests == [page.ClaimRequest(shard=SHARD.upper(), email=None, confirm_email=False)]


def test_a_pipeline_that_runs_to_done_shows_the_product_and_every_claim_after_it_answers_410():
    def script(steps):
        for step in page.STEP_IDS[:-1]:
            steps.step(step, "running")
            steps.step(step, "done")
        steps.notice("restart")
        steps.finish("Digital Analytics")

    url = page.open_page(pipeline=Recorder(script), grace_s=60)["url"]
    assert claim(url, {"shard": SHARD}).status == 202
    done = settled(url, "done")
    assert done["message"] == "You're all set. Go back to your AI assistant and say: Start my Digital Analytics setup."
    assert done["product"] == "Digital Analytics" and done["notices"] == [WORDS["restart"]]
    assert [s["status"] for s in done["steps"]] == ["done"] * 5, "finish marks what to do next as done"
    closes = datetime.strptime(done["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert closes <= datetime.now(timezone.utc) + timedelta(seconds=61), "the page closes a grace period after done"
    for attempt in ({"shard": SHARD}, {"shard": "nope"}, {"shard": SHARD, "email": "bad"}):
        answer = claim(url, attempt)
        assert answer.status == 410 and answer.json == {"error": "ended", "state": "done"}
    assert status(url)["tries_left"] == 5
    assert page.current_page()["state"] == "done"


def test_finish_without_a_product_name_says_done_without_one():
    url = page.open_page(pipeline=Recorder(lambda steps: steps.finish()))["url"]
    claim(url, {"shard": SHARD})
    done = settled(url, "done")
    assert (done["message"], done["product"]) == (WORDS["done_no_product"], None)


def test_a_running_step_names_the_state_and_phase_names_installing(held):
    url = page.open_page(pipeline=held)["url"]
    assert claim(url, {"shard": SHARD}).status == 202
    held.started.wait(5)
    assert status(url)["state"] == "sending" and status(url)["message"] == ""
    walk = [("identity", "verifying"), ("download", "downloading"), (None, "installing"), ("guides", "decrypting"),
            ("tools", "docking")]
    for step, state in walk:
        if step:
            held.steps.step(step, "running")
        else:
            held.steps.phase(state)
        now = status(url)
        assert (now["state"], now["message"]) == (state, ""), "the running states show the steps, with no sentence"
    held.steps.step("download", "skipped", note="restart")
    shown = {s["id"]: s for s in status(url)["steps"]}
    assert shown["download"] == {"id": "download", "label": "Product downloaded and installed", "status": "skipped",
                                 "note": WORDS["restart"]}
    assert [s["label"] for s in status(url)["steps"]] == [WORDS["step_" + s] for s in page.STEP_IDS]
    held.steps.step("next", "running")
    assert status(url)["state"] == "docking", "what to do next names no state of its own"


def test_fail_email_check_puts_the_masked_form_in_the_message_and_takes_no_try(held):
    url = page.open_page(pipeline=held)["url"]
    claim(url, {"shard": SHARD, "email": EMAIL})
    held.started.wait(5)
    held.steps.fail("email_check", masked_email=MASKED)
    after = status(url)
    assert after["state"] == "email_check" and after["tries_left"] == 5
    assert after["message"] == ("That email doesn't look like the one on your license (c***@e***.invalid). Check it "
                                "and send again. If it's right, send it as it is.")


@pytest.mark.parametrize("state, tries_left", [("email_needed", 5), ("email_mismatch", 4), ("wrong_shard", 4),
                                               ("not_found", 4), ("revoked", 5), ("download_limit", 5),
                                               ("network_error", 5), ("server_error", 5), ("wrong_email", 5)])
def test_each_stop_takes_a_try_only_for_a_wrong_or_unknown_shard_or_a_mismatched_email(held, state, tries_left):
    url = page.open_page(pipeline=held)["url"]
    claim(url, {"shard": SHARD})
    held.started.wait(5)
    held.steps.fail(state)
    after = status(url)
    assert (after["state"], after["tries_left"], after["message"]) == (state, tries_left, WORDS[state])
    held.release.set()
    held.started.clear()
    assert claim(url, {"shard": SHARD}).status == 202, "a claim is accepted again after every stop"


def test_notice_adds_its_sentences_under_the_message_once_each_and_a_new_claim_clears_them(held):
    url = page.open_page(pipeline=held)["url"]
    claim(url, {"shard": SHARD})
    held.started.wait(5)
    for key in ("restart", "email_not_saved", "restart"):
        held.steps.notice(key)
    running = status(url)
    assert running["notices"] == [WORDS["restart"], WORDS["email_not_saved"]] and running["state"] == "sending"
    held.steps.fail("network_error")
    assert status(url)["notices"] == [WORDS["restart"], WORDS["email_not_saved"]], "they stay with the try's outcome"
    held.release.set()
    claim(url, {"shard": SHARD})
    assert status(url)["notices"] == []


@pytest.mark.parametrize("pipeline", [
    pytest.param(lambda request, steps: (_ for _ in ()).throw(RuntimeError(f"{SHARD} {EMAIL}")), id="raises"),
    pytest.param(lambda request, steps: steps.step("identity", "done"), id="returns-without-finishing"),
    pytest.param(None, id="no-pipeline"),
    pytest.param(lambda request, steps: steps.fail("email_check"), id="email_check-without-the-masked-form"),
    pytest.param(lambda request, steps: steps.fail("email_check", masked_email=f" {EMAIL.upper()} "),
                 id="the-email-itself-as-the-masked-form"),
    pytest.param(lambda request, steps: steps.step("identity", "finished"), id="an-unknown-step-status"),
])
def test_a_pipeline_that_raises_returns_without_finishing_or_is_missing_ends_in_server_error(pipeline):
    url = page.open_page(pipeline=pipeline)["url"]
    assert claim(url, {"shard": SHARD, "email": EMAIL}).status == 202
    ended = settled(url, "server_error")
    assert ended["message"] == WORDS["server_error"] and ended["tries_left"] == 5
    assert EMAIL not in json.dumps(ended) and EMAIL.upper() not in json.dumps(ended)


def test_steps_refuse_unknown_ids_statuses_notes_notices_and_states(held):
    url = page.open_page(pipeline=held)["url"]
    claim(url, {"shard": SHARD})
    held.started.wait(5)
    steps = held.steps
    for call in (lambda: steps.step("payment", "done"), lambda: steps.step("identity", "finished"),
                 lambda: steps.step("identity", "done", note="not a key"), lambda: steps.phase("done"),
                 lambda: steps.phase("sending"), lambda: steps.notice("not a key"), lambda: steps.fail("done"),
                 lambda: steps.fail("expired"), lambda: steps.fail("too_many_tries"),
                 lambda: steps.fail("email_check"), lambda: steps.fail("not_found", masked_email=7),
                 lambda: steps.finish(7)):
        with pytest.raises(ValueError):
            call()
    assert status(url)["state"] == "sending", "a refused call changes nothing"


def test_steps_from_a_try_that_ended_change_nothing(held):
    url = page.open_page(pipeline=held)["url"]
    claim(url, {"shard": SHARD})
    held.started.wait(5)
    old = held.steps
    old.fail("not_found")
    before = status(url)
    old.step("identity", "done")
    old.notice("restart")
    old.finish("Digital Analytics")
    old.fail("revoked")
    assert status(url) == before
    held.release.set()
    held.started.clear()
    claim(url, {"shard": SHARD})
    held.started.wait(5)
    old.finish("Digital Analytics")
    old.step("identity", "running")
    assert status(url)["state"] == "sending", "an earlier try's Steps can't touch a later try"
    assert held.steps is not old


def test_a_claim_while_one_runs_answers_409_and_takes_no_try(held):
    url = page.open_page(pipeline=held)["url"]
    assert claim(url, {"shard": SHARD}).status == 202
    held.started.wait(5)
    for attempt in ({"shard": SHARD}, {"shard": "nope"}, {"shard": SHARD, "email": "bad"}):
        answer = claim(url, attempt)
        assert answer.status == 409 and answer.json == {"error": "busy", "state": "sending"}
    assert status(url)["tries_left"] == 5 and len(held.requests) == 1


# --- the email on file -----------------------------------------------------------------------------------------------

def test_status_carries_the_email_status_hooks_answer_and_the_defaults_without_a_hook():
    url = page.open_page(email_status=lambda: {"present": True, "masked": MASKED, "can_store": True,
                                                "scheme": "dpapi"})["url"]
    assert status(url)["email"] == {"present": True, "masked": MASKED, "can_store": True}
    page.stop_page()
    url = page.open_page()["url"]
    assert status(url)["email"] == {"present": False, "masked": None, "can_store": False}


@pytest.mark.parametrize("hook", [lambda: 1 / 0, lambda: None, lambda: ["present"],
                                  lambda: {"present": "yes", "masked": 7, "can_store": 1}])
def test_status_shows_no_email_on_file_when_the_status_hook_fails_or_answers_nonsense(hook):
    url = page.open_page(email_status=hook)["url"]
    assert status(url)["email"] == {"present": False, "masked": None, "can_store": False}


def test_post_email_hands_the_stripped_email_and_confirm_email_to_the_hook():
    calls = []

    def update_email(email, confirm_email):
        calls.append((email, confirm_email))
        return {"state": "saved", "masked": MASKED}

    url = page.open_page(update_email=update_email)["url"]
    answer = update(url, {"email": f"\n {EMAIL} ", "confirm_email": True})
    assert answer.status == 200
    assert answer.json == {"state": "saved", "masked": MASKED, "message": "Saved. Email on file: c***@e***.invalid"}
    assert update(url, {"email": EMAIL}).status == 200
    assert calls == [(EMAIL, True), (EMAIL, False)]
    assert (status(url)["state"], status(url)["tries_left"]) == ("ready", 5), "it never touches the claim"


@pytest.mark.parametrize("state, masked, message", [
    ("saved", MASKED, "Saved. Email on file: c***@e***.invalid"),
    ("email_check", "z***@g***.com", "That email doesn't look like the one on your license (z***@g***.com). Check it "
                                      "and send again. If it's right, send it as it is."),
    ("not_saved", None, WORDS["email_not_saved"]),
    ("server_error", None, WORDS["server_error"]),
])
def test_post_email_answers_each_of_the_hooks_states_with_its_sentence(state, masked, message):
    assert state in page.EMAIL_ANSWERS
    url = page.open_page(update_email=lambda email, confirm: {"state": state, "masked": masked})["url"]
    answer = update(url, {"email": EMAIL})
    assert answer.status == 200 and answer.json == {"state": state, "masked": masked, "message": message}


@pytest.mark.parametrize("hook", [
    pytest.param(None, id="no-hook"),
    pytest.param(lambda email, confirm: 1 / 0, id="raises"),
    pytest.param(lambda email, confirm: {"state": "stored", "masked": MASKED}, id="an-unknown-state"),
    pytest.param(lambda email, confirm: {"state": ["saved"], "masked": MASKED}, id="a-state-that-isnt-a-string"),
    pytest.param(lambda email, confirm: {"state": "saved", "masked": None}, id="saved-without-the-masked-form"),
    pytest.param(lambda email, confirm: {"state": "saved", "masked": email.upper()}, id="the-email-as-the-masked-form"),
    pytest.param(lambda email, confirm: "saved", id="not-a-dict"),
])
def test_post_email_answers_server_error_when_the_hook_raises_is_missing_or_answers_what_it_shouldnt(hook):
    url = page.open_page(update_email=hook)["url"]
    answer = update(url, {"email": EMAIL})
    assert answer.status == 200
    assert answer.json == {"state": "server_error", "masked": None, "message": WORDS["server_error"]}
    assert EMAIL.upper() not in answer.body.decode("latin-1")


def test_post_email_answers_wrong_email_for_a_bad_shape_or_when_the_hook_refuses_the_address():
    calls = []
    url = page.open_page(update_email=lambda e, c: calls.append(e) or {"state": "wrong_email", "masked": None})["url"]
    for email in ("not an email", "two@@example.com"):
        answer = update(url, {"email": email})
        assert answer.status == 400
        assert answer.json == {"state": "wrong_email", "masked": None, "message": WORDS["wrong_email"]}
    assert calls == []
    assert update(url, {"email": "a@b"}).json["state"] == "wrong_email", "a stricter check in the hook refused it"
    assert calls == ["a@b"]
    assert (status(url)["state"], status(url)["tries_left"]) == ("ready", 5), "the claim's state is untouched"


def test_post_email_answers_409_while_a_claim_runs(held):
    calls = []
    url = page.open_page(pipeline=held, update_email=lambda e, c: calls.append(e) or {"state": "saved",
                                                                                     "masked": MASKED})["url"]
    claim(url, {"shard": SHARD})
    held.started.wait(5)
    answer = update(url, {"email": EMAIL})
    assert answer.status == 409 and answer.json == {"error": "busy", "state": "sending"}
    assert calls == []


def test_a_claim_answers_409_while_an_email_update_runs():
    entered, release = threading.Event(), threading.Event()

    def slow_update(email, confirm):
        entered.set()
        release.wait(10)
        return {"state": "saved", "masked": MASKED}

    pipeline = Recorder()
    url = page.open_page(pipeline=pipeline, update_email=slow_update)["url"]
    first = []
    worker = threading.Thread(target=lambda: first.append(update(url, {"email": EMAIL})))
    worker.start()
    try:
        assert entered.wait(5)
        assert claim(url, {"shard": SHARD}).status == 409
        assert update(url, {"email": EMAIL}).status == 409
    finally:
        release.set()
        worker.join(10)
    assert first[0].status == 200 and pipeline.requests == []
    assert claim(url, {"shard": SHARD}).status == 202


def test_post_email_still_answers_after_done_and_answers_410_after_too_many_tries():
    url = page.open_page(pipeline=Recorder(), update_email=lambda e, c: {"state": "saved", "masked": MASKED},
                         grace_s=60)["url"]
    claim(url, {"shard": SHARD})
    settled(url, "done")
    assert update(url, {"email": EMAIL}).status == 200
    page.stop_page()
    url = page.open_page(update_email=lambda e, c: {"state": "saved", "masked": MASKED}, tries=1, grace_s=60)["url"]
    claim(url, {"shard": "nope"})
    assert status(url)["state"] == "too_many_tries"
    answer = update(url, {"email": EMAIL})
    assert answer.status == 410 and answer.json == {"error": "ended", "state": "too_many_tries"}


def test_post_email_answers_410_after_expiry(monkeypatch):
    calls = []
    url = page.open_page(update_email=lambda e, c: calls.append(e) or {"state": "saved", "masked": MASKED})["url"]
    _jump_the_clock(monkeypatch, page.LIFETIME_S + 1)
    answer = update(url, {"email": EMAIL})
    assert answer.status == 410 and answer.json == {"error": "ended", "state": "expired"}
    assert calls == []


# --- the limits ------------------------------------------------------------------------------------------------------

def test_five_wrong_tries_end_in_too_many_tries_with_tries_left_counting_down():
    url = page.open_page(pipeline=Recorder(lambda steps: steps.fail("not_found")), grace_s=60)["url"]
    counted = []
    for attempt in ({"shard": "nope"}, {"shard": SHARD}, {"shard": "x" * 64}, {"shard": SHARD}):
        claim(url, attempt)
        counted.append(wait_for(lambda: (lambda s: s if s["state"] in ("wrong_shard", "not_found") else None)(
            status(url)))["tries_left"])
    answer = claim(url, {"shard": "nope"})
    assert answer.status == 400 and answer.json == {"error": "wrong_shard", "state": "too_many_tries"}
    ended = status(url)
    counted.append(ended["tries_left"])
    assert counted == [4, 3, 2, 1, 0]
    assert ended["state"] == "too_many_tries" and ended["message"] == WORDS["too_many_tries"]
    closes = datetime.strptime(ended["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert closes <= datetime.now(timezone.utc) + timedelta(seconds=61)
    answer = claim(url, {"shard": SHARD})
    assert answer.status == 410 and answer.json == {"error": "ended", "state": "too_many_tries"}


def test_the_last_try_taken_by_the_pipeline_also_ends_in_too_many_tries(held):
    url = page.open_page(pipeline=held, tries=1, grace_s=60)["url"]
    claim(url, {"shard": SHARD, "email": EMAIL})
    held.started.wait(5)
    held.steps.fail("email_mismatch")
    ended = status(url)
    assert (ended["state"], ended["tries_left"]) == ("too_many_tries", 0)


def test_the_page_expires_after_its_lifetime_and_its_server_stops(caplog):
    caplog.set_level(logging.INFO, logger="coreforged.welcome_page")
    url = page.open_page(lifetime_s=0.5)["url"]
    wait_for(lambda: page.current_page() is None)
    with pytest.raises(OSError):
        request(url)
    assert "stopped (its time was up)" in caplog.text
    assert page.open_page()["url"] != url, "the next page is a new one"


def test_an_expired_page_says_so_and_answers_410_to_a_claim(monkeypatch):
    pipeline = Recorder()
    url = page.open_page(pipeline=pipeline)["url"]
    _jump_the_clock(monkeypatch, page.LIFETIME_S + 1)
    answer = claim(url, {"shard": SHARD})
    assert answer.status == 410 and answer.json == {"error": "ended", "state": "expired"}
    assert pipeline.requests == []
    wait_for(lambda: page.current_page() is None)


def test_the_status_of_a_page_past_its_time_is_expired_with_its_sentence(monkeypatch):
    url = page.open_page()["url"]
    _jump_the_clock(monkeypatch, page.LIFETIME_S + 1)
    expired = status(url)
    assert (expired["state"], expired["message"]) == ("expired", WORDS["expired"])


@pytest.mark.parametrize("pipeline, reason", [
    (Recorder(), "a claim finished"),
    (Recorder(lambda steps: steps.fail("not_found")), "too many tries"),
])
def test_after_done_or_the_last_try_the_server_stops_a_grace_period_later(caplog, pipeline, reason):
    caplog.set_level(logging.INFO, logger="coreforged.welcome_page")
    url = page.open_page(pipeline=pipeline, tries=1, grace_s=0.5)["url"]
    claim(url, {"shard": SHARD})
    wait_for(lambda: page.current_page() is None)
    assert f"stopped ({reason})" in caplog.text


# --- opening the page ------------------------------------------------------------------------------------------------

@pytest.fixture
def browser(monkeypatch):
    """webbrowser.open replaced: records each call and answers True, unless a test sets .answer."""
    monkeypatch.delenv("COREFORGED_NO_BROWSER")
    fake = type("FakeBrowser", (), {"calls": [], "answer": True})()

    def open_(url, new=0, autoraise=True):
        fake.calls.append((url, new, autoraise))
        if isinstance(fake.answer, Exception):
            raise fake.answer
        return fake.answer

    monkeypatch.setattr(page.webbrowser, "open", open_)
    return fake


def test_a_second_open_returns_the_same_page_starts_nothing_new_and_opens_the_browser_once(browser):
    first = page.open_page(pipeline=Recorder())
    second = page.open_page(pipeline=Recorder(lambda steps: steps.fail("revoked")))
    assert second["url"] == first["url"] and second["expires_at"] == first["expires_at"]
    assert first["browser_opened"] is True and second["browser_opened"] == page.OPENING, "its tab is opening"
    request(first["url"], "GET", "/status", extra=[(page.TAB_HEADER, "1")])  # the tab's first ask
    assert page.open_page()["browser_opened"] == page.REFRESHED, "its tab is open, and is told to reload"
    assert browser.calls == [(first["url"], 1, True)]
    third = page.open_page(open_browser=False)
    # the tab's first ask spent the address, and no browser took this call's launch: the reply carries a new, unspent address
    assert third["url"] != first["url"] and third["browser_opened"] == "not tried: the caller asked for no browser"
    assert len(browser.calls) == 1
    claim(first["url"], {"shard": SHARD})
    settled(first["url"], "done")  # the first page's own pipeline ran: the second call's was never wired


def test_a_new_page_after_stop_page_gets_a_new_token_and_port():
    first = page.open_page()["url"]
    page.stop_page()
    assert page.current_page() is None
    second = page.open_page()["url"]
    assert _token(second) != _token(first)
    assert urllib.parse.urlsplit(second).port != urllib.parse.urlsplit(first).port
    with pytest.raises(OSError):
        request(first)


def test_a_page_that_has_ended_is_replaced_by_a_new_one_on_the_next_open():
    first = page.open_page(pipeline=Recorder(), grace_s=60)["url"]
    claim(first, {"shard": SHARD})
    settled(first, "done")
    second = page.open_page()
    assert second["url"] != first and second["state"] == "ready"
    with pytest.raises(OSError):
        request(first)


def test_fragment_email_ends_the_url_and_the_address_the_browser_opens_with_email(browser):
    opened = page.open_page(fragment="email")
    assert opened["url"].endswith("#email") and browser.calls == [(opened["url"], 1, True)]
    assert page.current_page()["url"] + "#email" == opened["url"]
    assert page.open_page()["url"] + "#email" == opened["url"], "the same page, at its top"
    with pytest.raises(ValueError):
        page.open_page(fragment="products")


@pytest.mark.parametrize("answer, said", [(False, False), (OSError("cannot open http://127.0.0.1/x"), "failed: OSError")])
def test_browser_opened_says_what_the_browser_answered_and_never_quotes_an_error(browser, answer, said):
    browser.answer = answer
    opened = page.open_page()
    assert opened["browser_opened"] == said


# --- the page's files ------------------------------------------------------------------------------------------------

class _Markup(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.scripts, self._script = [], [], None

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, attrs))
        if tag == "script":
            self._script = [dict(attrs), ""]
            self.scripts.append(self._script)

    def handle_endtag(self, tag):
        if tag == "script":
            self._script = None

    def handle_data(self, data):
        if self._script is not None:
            self._script[1] += data


def _markup(url: str) -> tuple[_Markup, str]:
    text = request(url).body.decode("utf-8")
    parsed = _Markup()
    parsed.feed(text)
    return parsed, text


def test_the_page_and_its_files_are_served_with_their_content_types():
    url = page.open_page()["url"]
    for route, content_type in (("", "text/html; charset=utf-8"), ("/app.js", "text/javascript; charset=utf-8"),
                                ("/app.css", "text/css; charset=utf-8"), ("/status", "application/json"),
                                ("/products", "application/json")):
        answer = request(url, "GET", route)
        assert answer.status == 200 and answer.header("Content-Type") == content_type, route
        assert int(answer.header("Content-Length")) == len(answer.body)
    script = request(url, "GET", "/app.js").body.decode("utf-8")
    first, _, rest = script.partition("\n")
    assert first.startswith("const WORDS = ") and json.loads(first[len("const WORDS = "):-1]) == WORDS
    assert rest == (page.PAGE_FOLDER and open(f"{page.PAGE_FOLDER}/app.js", encoding="utf-8").read())


def test_the_page_holds_every_contract_element_id_and_no_inline_script_or_style():
    url = page.open_page()["url"]
    parsed, text = _markup(url)
    ids = [dict(attrs)["id"] for _, attrs in parsed.tags if "id" in dict(attrs)]
    assert [i for i in CONTRACT_IDS if i not in ids] == [] and len(ids) == len(set(ids))
    elements = {dict(attrs)["id"]: (tag, dict(attrs)) for tag, attrs in parsed.tags if "id" in dict(attrs)}
    assert [elements[i][0] for i in ("add-product", "bundle", "email-on-file")] == ["section"] * 3
    assert "your-products" not in ids and "bundle-list" not in ids and "bundle-heading" in ids
    assert [elements[i][0] for i in ("notices", "products", "shard-form", "email-form")] == ["ul", "ul", "form", "form"]
    token = _token(url)
    assert [(attrs.get("src"), body) for attrs, body in parsed.scripts] == [(f"{page.PAGE_PATH}/app.js", "")]
    assert [dict(a).get("href") for t, a in parsed.tags if t == "link"] == [f"{page.PAGE_PATH}/app.css"]
    assert not [t for t, _ in parsed.tags if t in ("style", "iframe", "object", "embed", "img", "base", "meta")
                and not (t == "meta" and dict(_).keys() <= {"charset", "name", "content"})]
    for tag, attrs in parsed.tags:
        for name, value in attrs:
            assert name != "style" and not name.startswith("on"), (tag, name)
            assert "javascript:" not in (value or "").lower() and "//" not in (value or ""), (tag, name, value)
    assert "{{" not in text and "}}" not in text
    assert "<title>CoreForged</title>" in text
    for heading in ("Add a product", "Your email"):  # the one list's heading is set by the script, from WORDS
        assert f"<h2>{heading}</h2>" in text
    assert WORDS["ready"] in text and WORDS["update_email"] in text and WORDS["email_label"] in text
    ignore = {"data-1p-ignore": None, "data-lpignore": "true", "data-bwignore": None, "data-form-type": "other"}
    assert elements["shard"] == ("input", {"id": "shard", "type": "password", "autocomplete": "off",
                                           "spellcheck": "false", "autocapitalize": "off", **ignore})
    assert elements["email"] == ("input", {"id": "email", "type": "email", "autocomplete": "email",
                                           "spellcheck": "false", "autocapitalize": "off", **ignore})
    assert {dict(a).get("for") for t, a in parsed.tags if t == "label"} >= {"shard", "email", "new-email"}
    for hidden in ("email-row", "email-form", "steps"):
        assert "hidden" in elements[hidden][1], hidden


def test_the_script_keeps_nothing_in_storage_cookies_or_the_address_and_writes_no_markup():
    url = page.open_page()["url"]
    script = request(url, "GET", "/app.js").body.decode("utf-8")
    for banned in ("localStorage", "sessionStorage", "document.cookie", "indexedDB", "innerHTML", "outerHTML",
                   "insertAdjacentHTML", "document.write", "eval(", "new Function", "history.", "location.assign(",
                   "location.replace(", "location.search", "http://", "https://"):
        assert banned not in script, banned
    assignment = re.compile(r"\blocation(?:\.(?:hash|href|search|pathname))?\s*\+?=(?!=)")
    assert not assignment.search(script), "nothing sets the address"
    assert 'location.hash === "#email"' in script, "the fragment is only read"
    for route in ("/status", "/products", "/claim", "/email"):
        assert f'"{route}"' in script, route


def test_the_shipped_page_names_only_placeholders_the_module_fills():
    with open(f"{page.PAGE_FOLDER}/index.html", encoding="utf-8") as f:
        template = f.read()
    names = set(re.findall(r"\{\{([a-z_]+)\}\}", template))
    assert names - set(WORDS) == {"base"} and len(names) > 10


# --- nothing leaks ---------------------------------------------------------------------------------------------------

def test_neither_a_made_up_shard_nor_a_made_up_email_leaves_the_server_in_an_answer_a_log_or_the_console(caplog,
                                                                                                         capsys):
    caplog.set_level(logging.DEBUG)
    seen = {"claims": [], "updates": []}

    def pipeline(request, steps):
        seen["claims"].append(request)
        steps.step("identity", "running")
        if not request.confirm_email:
            steps.notice("email_not_saved")
            steps.fail("email_check", masked_email=MASKED)
        elif len(seen["claims"]) == 2:
            raise RuntimeError(f"verify refused {request.shard} for {request.email}")
        else:
            steps.step("identity", "done")
            steps.finish("Digital Analytics")

    def update_email(email, confirm):
        seen["updates"].append(email)
        return {"state": "saved", "masked": MASKED}

    url = page.open_page(pipeline=pipeline, update_email=update_email,
                         email_status=lambda: {"present": True, "masked": MASKED, "can_store": True},
                         list_products=lambda: [{"name": "digital-analytics", "display_name": "Digital Analytics",
                                                 "version": "0.1.4", "status": "docked", "source": "installed"}])["url"]
    port = urllib.parse.urlsplit(url).port
    answers = [request(url), request(url, "GET", "/app.js"), request(url, "GET", "/app.css"),
               request(url, "GET", "/products")]
    answers.append(claim(url, {"shard": SPACED_SHARD, "email": f" {EMAIL} "}))
    settled(url, "email_check")
    answers.append(request(url, "GET", "/status"))
    answers.append(claim(url, {"shard": SHARD, "email": EMAIL, "confirm_email": True}))
    settled(url, "server_error")  # the pipeline raised, quoting both
    answers.append(request(url, "GET", "/status"))
    answers.append(claim(url, {"shard": SHARD, "email": EMAIL, "confirm_email": True}))
    settled(url, "done")
    answers.append(request(url, "GET", "/status"))
    answers.append(update(url, {"email": f"\t{EMAIL}"}))
    answers.append(update(url, {"email": SHARD}))  # the shard where the email goes: refused, never echoed
    answers.append(claim(url, f'{{"shard": "{SHARD}", "email": "{EMAIL}"'.encode()))  # cut short
    answers.append(claim(url, {"shard": SHARD, "email": EMAIL}))  # after done: 410
    answers.append(request(url, "GET", f"/{SHARD}"))
    answers.append(request(url, host=SHARD))
    answers.append(claim(url, {"shard": SHARD, "email": EMAIL}, origin=f"http://{EMAIL}"))
    answers.append(request(url, "OPTIONS", f"/{EMAIL}"))
    with socket.create_connection(("127.0.0.1", port), timeout=10) as conn:
        conn.sendall(f"GET /{SHARD}/{EMAIL} HTTP/9.9\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
        raw = b""
        while chunk := conn.recv(65536):
            raw += chunk
    page.stop_page("the leak test ended")

    assert [r.shard for r in seen["claims"]] == [SHARD] * 3 and seen["updates"] == [EMAIL], "the hooks saw both"
    everything = "\n".join(a.text() for a in answers) + raw.decode("latin-1")
    assert MASKED in everything, "the masked form may show, and here it did"
    out, err = capsys.readouterr()
    for secret in (SHARD, SHARD.upper(), SHARD[:16], EMAIL, EMAIL.split("@")[0]):
        assert secret not in everything, secret
        assert secret not in caplog.text and secret not in out and secret not in err, secret
    for address in (_token(url), url):
        assert address not in caplog.text and address not in out and address not in err


def test_the_module_logs_only_its_start_and_stop_and_neither_names_the_token_or_the_address(caplog):
    caplog.set_level(logging.DEBUG, logger="coreforged.welcome_page")
    url = page.open_page()["url"]
    port = urllib.parse.urlsplit(url).port
    request(url)
    claim(url, {"shard": SHARD})
    page.stop_page("the test said so")
    lines = [r.getMessage() for r in caplog.records if r.name == "coreforged.welcome_page"]
    assert len(lines) == 2, lines
    assert lines[0].startswith(f"The CoreForged menu started on 127.0.0.1:{port}.") and "stops by" in lines[0]
    assert lines[1] == "The CoreForged menu stopped (the test said so)."
    assert not [line for line in lines if _token(url) in line or url in line]


# --- products --------------------------------------------------------------------------------------------------------

def test_products_come_from_the_hook_with_only_the_contracts_fields():
    found = [{"name": "digital-analytics", "display_name": "Digital Analytics", "version": "0.1.4", "status": "docked",
              "source": "installed", "path": "C:/Users/someone/.coreforged/plugins/digital-analytics"},
             {"name": "keyring", "version": 2}, "not a product"]
    url = page.open_page(list_products=lambda: found)["url"]
    assert request(url, "GET", "/products").json == {"products": [
        {"name": "digital-analytics", "display_name": "Digital Analytics", "version": "0.1.4", "status": "docked",
         "source": "installed", "owned": None},
        {"name": "keyring", "display_name": None, "version": None, "status": None, "source": None, "owned": None}]}
    page.stop_page()
    url = page.open_page()["url"]
    assert request(url, "GET", "/products").json == {"products": []}
    page.stop_page()
    url = page.open_page(list_products=lambda: 1 / 0)["url"]
    answer = request(url, "GET", "/products")
    assert answer.status == 500 and answer.json == {"error": "server_error"}


# --- the wheel -------------------------------------------------------------------------------------------------------

@pytest.mark.skipif(importlib.util.find_spec("setuptools") is None,
                    reason="setuptools is needed to build the wheel offline (--no-build-isolation)")
def test_the_wheel_carries_the_page_module_and_its_three_files(tmp_path):
    names, _ = _build_wheel(tmp_path)
    for member in ("coreforged_mcp/cfmcp_welcome_page.py", "coreforged_mcp/templates/welcome_page/index.html",
                   "coreforged_mcp/templates/welcome_page/app.js", "coreforged_mcp/templates/welcome_page/app.css"):
        assert member in names, member
