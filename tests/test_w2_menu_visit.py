# INTENT: code does give the page each product's mark letters and no colour name; check expects page.WORDS to say a colour_<plugin> name for every product; spec says his words, 2026-11-18: "Only one swap on the colors. Businees plan gets the more commanding red/rose and Financial gets greens (money). Agree on removing the color name, carrying the look throuhout the pages amd on your other recommendation"
"""The CoreForged menu, wave 2: a finished or hidden page never locks out the next menu, one visit takes several codes, the
menu names and colours the product being claimed, and a key is added from the menu without leaving the computer.

The page's server is real (http.client against 127.0.0.1) and every hook is a fake, so no test makes a network call or opens a
browser: webbrowser is never reached, `_open_browser` is replaced where a test wants to see a launch. Every test stops its page.
"""
import http.client
import json
import logging
import re
import threading
import time
import urllib.parse

import pytest

from coreforged_mcp import cfmcp_welcome_page as page
from coreforged_mcp.cfmcp_product_install import catalog

SHARD_A = "a" * 64  # made up: 64 hex characters
SHARD_B = "b" * 64
CANARY = "canary-key-7f3a9c41d2e8b605"  # made up, and in no real service  # pragma: allowlist secret
NAMES = {product.plugin: product.name for product in catalog()}  # a plugin's name -> its name for the buyer


@pytest.fixture(autouse=True)
def a_clean_page(monkeypatch):
    monkeypatch.setenv("COREFORGED_NO_BROWSER", "1")
    page.stop_page("a test began")
    yield
    page.stop_page("a test ended")


@pytest.fixture
def launches(monkeypatch):
    """Every address the page launched the browser with, and the browser says yes."""
    seen = []

    def fake(url, wanted):
        if wanted:
            seen.append(url)
        return True if wanted else "not tried: the caller asked for no browser"

    monkeypatch.setattr(page, "_open_browser", fake)
    return seen


class Browser:
    """What a browser does with the page: the first visit spends the address and keeps the cookie, and every later request
    goes to the page's own path with it."""

    def __init__(self, url: str):
        parts = urllib.parse.urlsplit(url)
        self.host, self.port = parts.hostname, parts.port
        self.cookie = None
        first = self.send("GET", parts.path, cookie=False)
        assert first[0] == 303, first
        self.cookie = first[2]["set-cookie"].split(";")[0]

    def send(self, method, path, body=None, *, cookie=True, origin=True, headers=None, raw=None,
             content_type="application/json"):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=10)
        sent = dict(headers or {})
        if cookie and self.cookie:
            sent["Cookie"] = self.cookie
        if method == "POST":
            if origin:
                sent["Origin"] = f"http://{self.host}:{self.port}"
            sent["Content-Type"] = content_type
            raw = raw if raw is not None else json.dumps(body).encode("utf-8")
        try:
            connection.request(method, path, body=raw if method == "POST" else None, headers=sent)
            answer = connection.getresponse()
            data = answer.read()
        except OSError:
            return None, None, {}
        finally:
            connection.close()
        header = {name.lower(): value for name, value in answer.getheaders()}
        try:
            parsed = json.loads(data) if data and header.get("content-type", "").startswith("application/json") else data
        except ValueError:
            parsed = data
        return answer.status, parsed, header

    def status(self, tab: str | None = None):
        headers = {} if tab is None else {page.TAB_HEADER: tab}
        status, body, _ = self.send("GET", "/menu/status", headers=headers)
        assert status == 200, body
        return body

    def products(self):
        status, body, _ = self.send("GET", "/menu/products")
        assert status == 200, body
        return body

    def post(self, route, body, **kwargs):
        status, answer, _ = self.send("POST", f"/menu{route}", body, **kwargs)
        return status, answer

    def wait_for(self, states, seconds=10):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            status = self.status()
            if status["state"] in states:
                return status
            time.sleep(0.02)
        raise AssertionError(f"the page never reached {states}: {self.status()['state']}")


def rows():
    return [
        {"name": "keyring", "display_name": "KeyRing", "version": "1", "status": "docked", "source": "bundled", "owned": True},
        {"name": "business-plan", "display_name": "Business Plan Builder", "version": "1", "status": "available",
         "source": "user", "owned": True},
        {"name": "digital-analytics", "display_name": "Digital Analytics Manager", "version": "1", "status": "available",
         "source": "user", "owned": True},
        {"name": "paid-media", "display_name": "Paid Media Manager", "version": "", "status": "not_installed",
         "source": "none", "owned": False},
    ]


def pipeline_for(finishes: dict, claimed: set | None = None, gate: threading.Event | None = None):
    """A pipeline that finishes each shard with the product name given for it, docks the product, and notes it claimed."""
    def run(request, steps):
        if gate is not None:
            gate.wait(10)
        name = finishes[request.shard]
        steps.step("identity", "running")
        steps.step("identity", "done")
        steps.step("tools", "running")
        steps.step("tools", "done")
        if claimed is not None:
            claimed.add(next(plugin for plugin, shown in NAMES.items() if shown == name))
        steps.finish(name)
    return run


def open_menu(finishes=None, claimed=None, **hooks):
    claimed = set() if claimed is None else claimed
    opened = page.open_page(pipeline=pipeline_for(finishes or {}, claimed), list_products=rows,
                            claimed_products=lambda: set(claimed), open_browser=False, **hooks)
    return Browser(opened["url"]), claimed


# --- the lockout: a finished or hidden page must never keep the next menu from opening ------------------------------------

def test_a_finished_page_with_its_tab_still_open_gives_the_next_menu_a_new_window(launches):
    browser, _ = open_menu({SHARD_A: NAMES["business-plan"]})
    browser.status("1")
    assert browser.post("/claim", {"shard": SHARD_A})[0] == 202
    assert browser.wait_for(("done",))["state"] == "done"
    browser.status("1")  # the tab was still asking when the claim finished
    first_url = page.current_page()["url"]
    again = page.open_page()
    assert again["browser_opened"] is True and again["state"] == "ready"
    assert page.current_page()["url"] != first_url and launches, "a new page, in a new window"


def test_a_finished_page_never_answers_that_its_tab_has_the_menu_open():
    open_menu({SHARD_A: NAMES["business-plan"]})
    p = page._page
    p.status(tab=True)
    assert p.find_a_tab() == page.REFRESHED
    p.state = "done"
    assert p.find_a_tab() is None


def test_a_tab_the_browser_says_is_hidden_does_not_count_as_the_menu_being_open(launches):
    browser, _ = open_menu()
    browser.status("hidden")
    opened = page.open_page()
    assert opened["browser_opened"] is True and len(launches) == 1, "a window the buyer can see"


def test_a_visible_tab_still_has_the_menu_refreshed_and_opens_no_second_window(launches):
    browser, _ = open_menu()
    browser.status("1")
    opened = page.open_page()
    assert opened["browser_opened"] == page.REFRESHED and launches == []
    assert browser.status("1")["reload"] is True


def test_a_hidden_tab_is_noted_nowhere_and_takes_no_reload():
    browser, _ = open_menu()
    browser.status("1")
    page._page.find_a_tab()  # the reload is waiting
    assert browser.status("hidden")["reload"] is False and browser.status("1")["reload"] is True


def test_fresh_retires_a_live_page_with_a_tab_and_opens_a_window(launches):
    browser, _ = open_menu()
    browser.status("1")
    before = page.current_page()["url"]
    opened = page.open_page(fresh=True)
    assert opened["browser_opened"] is True and page.current_page()["url"] != before and launches
    assert browser.send("GET", "/menu/status")[0] != 200, "the retired page's server is gone"


def test_fresh_never_retires_a_page_a_claim_runs_on(launches):
    gate = threading.Event()
    opened = page.open_page(pipeline=pipeline_for({SHARD_A: NAMES["business-plan"]}, set(), gate), list_products=rows,
                            open_browser=False)
    browser = Browser(opened["url"])
    assert browser.post("/claim", {"shard": SHARD_A})[0] == 202
    try:
        kept = page.open_page(fresh=True, open_browser=False)
        assert page.current_page()["url"] == opened["url"] and kept["state"] in page.RUNNING
    finally:
        gate.set()
    browser.wait_for(("done",))


# --- one visit, several codes ------------------------------------------------------------------------------------------------

def test_two_codes_are_claimed_in_one_menu_visit():
    browser, claimed = open_menu({SHARD_A: NAMES["business-plan"], SHARD_B: NAMES["digital-analytics"]},
                                 grace_s=5, lifetime_s=600)
    tries = browser.status()["tries_left"]
    assert browser.products()["waiting"] == [{"key": "business-plan", "name": "Business Plan Builder"},
                                             {"key": "digital-analytics", "name": "Digital Analytics Manager"}]
    assert browser.post("/claim", {"shard": SHARD_A})[0] == 202
    first = browser.wait_for(("done",))
    assert first["result"]["name"] == NAMES["business-plan"] and first["result"]["waiting"] == ["Digital Analytics Manager"]
    assert browser.post("/claim", {"shard": SHARD_B})[0] == 410, "a finished page takes no code until it is taken back"
    assert browser.post("/again", {}) == (200, {"state": "ready"})
    assert browser.status()["state"] == "ready" and browser.status()["tries_left"] == tries
    assert browser.post("/claim", {"shard": SHARD_B})[0] == 202
    second = browser.wait_for(("done",))
    assert [entry["name"] for entry in second["claimed"]] == [NAMES["business-plan"], NAMES["digital-analytics"]]
    assert all(entry["docked"] for entry in second["claimed"]) and second["result"]["waiting"] == []
    assert "waiting" not in browser.products() and claimed == {"business-plan", "digital-analytics"}


def test_a_page_with_products_still_waiting_keeps_its_lifetime_and_one_with_none_closes_after_the_grace():
    browser, _ = open_menu({SHARD_A: NAMES["business-plan"], SHARD_B: NAMES["digital-analytics"]}, grace_s=5, lifetime_s=600)
    browser.post("/claim", {"shard": SHARD_A})
    waiting = browser.wait_for(("done",))
    assert (page._page._deadline - page._clock()) > 500, "a product still waits: the page stays up"
    browser.post("/again", {})
    browser.post("/claim", {"shard": SHARD_B})
    browser.wait_for(("done",))
    assert (page._page._deadline - page._clock()) <= 5, "nothing waits: the page closes after its grace"
    assert waiting["expires_at"] > browser.status()["expires_at"]
    assert browser.post("/again", {})[0] == 200 and (page._page._deadline - page._clock()) > 500, "back to its lifetime"


def test_taking_a_page_back_to_ready_is_refused_while_a_claim_runs_and_once_the_page_has_ended():
    gate = threading.Event()
    opened = page.open_page(pipeline=pipeline_for({SHARD_A: NAMES["business-plan"]}, set(), gate), list_products=rows,
                            open_browser=False)
    browser = Browser(opened["url"])
    browser.post("/claim", {"shard": SHARD_A})
    assert browser.post("/again", {})[0] == 409
    gate.set()
    browser.wait_for(("done",))
    page._page._deadline = page._clock() - 1
    assert browser.post("/again", {})[0] == 410


def test_the_again_route_takes_an_empty_object_and_nothing_else():
    browser, _ = open_menu()
    assert browser.post("/again", {"shard": SHARD_A})[0] == 400
    assert browser.post("/again", {}, cookie=False)[0] == 403
    assert browser.post("/again", {}, origin=False)[0] == 403


# --- the menu names and colours the product being claimed -----------------------------------------------------------------------

def test_the_menu_says_which_products_it_waits_for_and_names_a_product_the_caller_opened_it_for():
    browser, claimed = open_menu(expect=("paid-media",))
    names = [entry["name"] for entry in browser.products()["waiting"]]
    assert names == ["Business Plan Builder", "Digital Analytics Manager", "Paid Media Manager"]
    claimed.update({"business-plan", "digital-analytics"})
    assert [entry["key"] for entry in browser.products()["waiting"]] == ["paid-media"]


def test_pasting_the_keyrings_code_while_a_product_is_waited_for_says_already_activated():
    browser, claimed = open_menu({SHARD_A: NAMES["keyring"]}, claimed={"keyring"})
    browser.post("/claim", {"shard": SHARD_A})
    done = browser.wait_for(("done",))
    assert done["result"]["already"] is True and done["result"]["key"] == "keyring"
    assert done["message"] == page.ALREADY_ACTIVATED_DRAFT.format(product=NAMES["keyring"])
    assert "claimed" not in done, "a repeat is not another product added"
    assert [entry["key"] for entry in browser.products()["waiting"]] == ["business-plan", "digital-analytics"]


def test_a_code_for_another_product_than_the_one_waited_for_is_named_and_warned_about():
    browser, _ = open_menu({SHARD_A: NAMES["paid-media"]}, claimed={"keyring"})
    browser.post("/claim", {"shard": SHARD_A})
    done = browser.wait_for(("done",))
    assert done["result"]["wrong"] is True and done["result"]["already"] is False
    assert done["message"] == page.WRONG_PRODUCT_DRAFT.format(
        product=NAMES["paid-media"], waiting="Business Plan Builder and Digital Analytics Manager")
    assert [entry["name"] for entry in done["claimed"]] == [NAMES["paid-media"]], "it was claimed all the same"


def test_a_code_pasted_twice_in_one_visit_is_already_activated_the_second_time():
    browser, _ = open_menu({SHARD_A: NAMES["business-plan"]})
    browser.post("/claim", {"shard": SHARD_A})
    browser.wait_for(("done",))
    browser.post("/again", {})
    browser.post("/claim", {"shard": SHARD_A})
    again = browser.wait_for(("done",))
    assert again["result"]["already"] is True and len(again["claimed"]) == 1


def test_with_nothing_saying_what_is_claimed_the_done_page_says_what_it_always_did():
    opened = page.open_page(pipeline=pipeline_for({SHARD_A: NAMES["business-plan"]}), list_products=rows, open_browser=False)
    browser = Browser(opened["url"])
    browser.post("/claim", {"shard": SHARD_A})
    done = browser.wait_for(("done",))
    assert done["message"] == page.WORDS["done"].replace("{product}", NAMES["business-plan"])
    assert done["result"] == {"name": NAMES["business-plan"], "key": "business-plan", "already": False, "wrong": False,
                              "waiting": []} and "waiting" not in browser.products()


def test_every_product_has_a_colour_name_a_stylesheet_rule_and_a_shade_for_each_theme():
    from coreforged_mcp import cfmcp_product_identity as table
    served = Browser(page.open_page(open_browser=False)["url"]).send("GET", "/menu/app.css")[1].decode("utf-8")
    assert table.css() in served, "the menu serves the shared stylesheet"
    assert {one.plugin for one in table.identities()} == set(NAMES), "every product in the table, the KeyRing too, has a look"
    for one in table.identities():
        assert page.WORDS[f"mark_{one.plugin}"] == one.mark and f"colour_{one.plugin}" not in page.WORDS
        assert f'[data-product="{one.plugin}"] {{' in served and served.count(f"--product-{one.plugin}:") == 2


def test_every_new_line_the_buyer_reads_is_in_words_and_the_page_serves_with_them():
    drafts = {value for name, value in vars(page).items() if name.endswith("_DRAFT") and isinstance(value, str)}
    assert drafts and drafts <= set(page.WORDS.values()) and set(page.WORDS_DRAFT.values()) >= drafts
    opened = page.open_page(open_browser=False)
    served = Browser(opened["url"]).send("GET", "/menu")[1].decode("utf-8")
    for element in ("waiting", "result", "again", "visit", "bundle", "key-card", "key-form", "key-value", "key-send"):
        assert f'id="{element}"' in served
    assert "{{" not in served and "style=" not in served and "<script>" not in served


def test_the_restart_lines_say_once_and_name_the_products_and_never_name_a_client():
    for key in ("restart_now", "restart_when_ready"):
        assert "once" in page.WORDS[key] and "{names}" in page.WORDS[key] and "Claude" not in page.WORDS[key]
    assert "{names}" in page.WORDS["restart_not_needed"] and "Claude" not in page.WORDS["restart_not_needed"]


# --- the key form: the key goes to the local gateway only ---------------------------------------------------------------------------

def key_body(**changes):
    return {"name": "demo-key", "service": "github", "grant": "my-agent", "value": CANARY, **changes}


def open_with_a_key_hook(hook):
    """The owner's own page: only the page the gateway opened in the owner's own browser adds a key."""
    seen = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(page, "_open_browser", lambda url, wanted: seen.append(url) or True)
        page.stop_page("a page for another hook")
        page.open_page(add_key=hook, list_products=rows, open_browser=True)
    return Browser(seen[0])


def test_a_key_goes_to_the_hook_and_the_answer_holds_neither_the_key_nor_anything_of_the_hook(caplog):
    taken = []

    def hook(request):
        taken.append(request)
        return {"added": True, "code": None, "restart_needed": False, "path": "C:/private/place", "note": CANARY}

    browser = open_with_a_key_hook(hook)
    with caplog.at_level(logging.DEBUG):
        status, answer = browser.post("/key", key_body())
    assert (status, answer) == (200, {"name": "demo-key", "added": True, "code": None, "restart_needed": False})
    assert len(taken) == 1 and (taken[0].name, taken[0].service, taken[0].grant, taken[0].value) == (
        "demo-key", "github", "my-agent", CANARY)
    assert CANARY not in repr(taken[0]) and "demo-key" not in repr(taken[0])
    assert CANARY not in caplog.text and CANARY not in json.dumps(answer)
    for route in ("/menu/status", "/menu/products"):
        assert CANARY not in json.dumps(browser.send("GET", route)[1])
    assert browser.products()["can_add_key"] is True and browser.products()["key_defaults"]["grant"]


def test_a_hook_that_fails_with_the_key_in_its_message_shows_the_buyer_a_code_and_logs_nothing(caplog):
    def hook(request):
        raise RuntimeError(f"could not write {request.value} to C:/Users/someone/.coreforged")

    browser = open_with_a_key_hook(hook)
    with caplog.at_level(logging.DEBUG):
        status, answer = browser.post("/key", key_body())
    assert (status, answer["added"], answer["code"]) == (200, False, "not_added")
    assert CANARY not in json.dumps(answer) and CANARY not in caplog.text and "Users" not in json.dumps(answer)


def test_a_hook_refusal_passes_on_its_code_and_a_made_up_code_becomes_not_added():
    browser = open_with_a_key_hook(lambda request: {"added": False, "code": "exists"})
    assert browser.post("/key", key_body())[1]["code"] == "exists"
    browser = open_with_a_key_hook(lambda request: {"added": False, "code": f"leaks {CANARY}"})
    assert browser.post("/key", key_body())[1]["code"] == "not_added"


def test_a_page_with_no_hook_stores_nothing_and_says_so_and_offers_no_form():
    opened = page.open_page(list_products=rows, open_browser=False)
    browser = Browser(opened["url"])
    status, answer = browser.post("/key", key_body())
    assert (status, answer["code"], answer["added"]) == (200, "no_session", False)
    assert "can_add_key" not in browser.products()


@pytest.mark.parametrize("changes", [
    {"name": "has space"}, {"name": "../escape"}, {"name": ""}, {"grant": ""}, {"grant": "a b"}, {"service": "GitHub"},
    {"value": ""}, {"value": "   "}, {"value": "a\x00b"}, {"value": "k" * 3001}, {"value": 5}, {"extra": "field"},
])
def test_a_key_of_the_wrong_shape_never_reaches_the_hook(changes):
    taken = []
    browser = open_with_a_key_hook(lambda request: taken.append(request) or {"added": True})
    assert browser.post("/key", key_body(**changes))[0] == 400 and taken == []


def test_a_key_press_takes_the_gates_every_press_takes():
    taken = []
    browser = open_with_a_key_hook(lambda request: taken.append(request) or {"added": True})
    assert browser.post("/key", key_body(), cookie=False)[0] == 403
    assert browser.post("/key", key_body(), origin=False)[0] == 403
    assert browser.post("/key", key_body(), content_type="text/plain")[0] == 415
    assert browser.send("GET", "/menu/key")[0] == 404, "no key ever travels in an address"
    assert browser.send("POST", "/menu/key", raw=b"x" * 5000)[0] == 413
    assert taken == []


def test_a_key_is_refused_while_a_claim_runs_and_once_the_page_has_ended():
    gate = threading.Event()
    opened = page.open_page(pipeline=pipeline_for({SHARD_A: NAMES["business-plan"]}, set(), gate), list_products=rows,
                            add_key=lambda request: {"added": True}, open_browser=False)
    browser = Browser(opened["url"])
    browser.post("/claim", {"shard": SHARD_A})
    assert browser.post("/key", key_body())[0] == 409
    gate.set()
    browser.wait_for(("done",))
    assert browser.post("/key", key_body())[0] == 200, "right after a claim is when a product's key is added"
    page._page._deadline = page._clock() - 1
    assert browser.post("/key", key_body())[0] == 410


def test_two_keys_at_once_are_refused_the_second_time():
    started, release = threading.Event(), threading.Event()

    def slow(request):
        started.set()
        release.wait(10)
        return {"added": True}

    browser = open_with_a_key_hook(slow)
    first = threading.Thread(target=lambda: browser.post("/key", key_body()))
    first.start()
    assert started.wait(10)
    try:
        assert browser.post("/key", key_body(name="second-key"))[0] == 409
    finally:
        release.set()
        first.join(10)


def test_the_script_keeps_the_key_out_of_every_place_but_the_one_post():
    script = open(f"{page.PAGE_FOLDER}/app.js", encoding="utf-8").read()
    for forbidden in ("console.", "localStorage", "sessionStorage", "document.cookie", "history.", "location.href",
                      "location.search", "XMLHttpRequest", "sendBeacon", "innerHTML"):
        assert forbidden not in script, forbidden
    assert script.count("fetch(") == 1, "the key goes through the page's one ask"
    submit = script[script.index('keyForm.addEventListener("submit"'):]
    submit = submit[:submit.index("\n  });\n")]
    assert submit.index('keyValue.value = "";') < submit.index('await post("/key"'), "the field is empty before the send"
    markup = open(f"{page.PAGE_FOLDER}/index.html", encoding="utf-8").read()
    field = re.search(r'<input id="key-value"[^>]*>', markup).group(0)
    assert 'type="password"' in field and 'autocomplete="off"' in field and "data-1p-ignore" in field
    assert script.count("MAX_KEY_BYTES = 3000") == 1 and page.MAX_KEY_BYTES == 3000


def test_the_script_sends_hidden_for_a_background_tab_and_keeps_the_visible_header_as_it_was():
    script = open(f"{page.PAGE_FOLDER}/app.js", encoding="utf-8").read()
    assert re.findall(r'const A_TABS_OWN = \{ "([^"]+)": "1" \};', script) == [page.TAB_HEADER]
    assert f'const A_HIDDEN_TABS_OWN = {{ "{page.TAB_HEADER}": "{page.TAB_HIDDEN}" }};' in script
    assert 'document.visibilityState === "hidden"' in script
