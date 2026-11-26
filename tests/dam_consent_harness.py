"""Browser harness for DAM's consent engine (EPIC-DAMWALKB-289 S-04a-2).

Runs consent/engine.js, built from consent/standard.json, in real Chromium through Playwright. Every page is a fixture
served through `context.route`, so nothing is fetched: a request to anywhere else is refused and recorded.

What a fixture page holds:
  - the engine (one copy, or more), at the top of <head> or late in <body>, the two places a Tag Manager tag can put it;
  - a stand-in for Google's own consent state (`google_tag_data.ics`), which turns the engine's default commands into the
    state Google would hold for the visitor's country, now, later or never;
  - a stub tag that records the consent state the moment it fires: right after the engine, and again when the
    `consent_choice` event is pushed. A tag that reads a stale state is the failure the order checks exist for.

The consent state is modelled the way Google documents it, and that is the part nothing here proves against real Tag
Manager: a type's state is its last update if it has one, else its default from a command whose region holds the visitor's
country, else granted. A default that comes after an update never undoes the update. [Speculation: CipherWard's re-check
lists "whether Google's code ignores a default that comes after an update" under "Not checked".]

How to run:
    py -3 -m pytest tests/test_dam_consent_browser.py                  (skips when there is no browser)
    set DAM_REQUIRE_BROWSER=1 & py -3 -m pytest tests/test_dam_consent_browser.py   (a missing browser fails)
    py -3 tests/dam_consent_harness.py mutate [id ...]                 (the mutation table, below)
DAM_CONSENT_DIR points the harness at another copy of the consent folder; the mutation run uses that.
DAM_CONSENT_ENGINE=import takes the engine out of that folder's gtm-consent-import.json, the one Tag Manager would run, for
every visit that uses the folder's own standard. Anything else (another standard, the unbuilt template) is still built from
engine.js. The mutation run always builds from the sources.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dam_fixtures import DAM_DIR
from checkout_fixtures import child_env

SHIPPED_DIR = DAM_DIR / "consent"
CONSENT_DIR = Path(os.environ.get("DAM_CONSENT_DIR") or SHIPPED_DIR)
MARKER = "/*STANDARD*/ {}"
ORIGIN = "https://site.example"
IMPORT_FILE = "gtm-consent-import.json"
ENGINE_TAG = "Consent - Engine"
SCRIPT_OPEN, SCRIPT_CLOSE = "<script>\n", "\n</script>"      # what build_consent.py wraps the engine in


def standard():
    """A fresh copy of the standard the engine is built from."""
    return json.loads((CONSENT_DIR / "standard.json").read_text(encoding="utf-8"))


def raw_engine():
    return (CONSENT_DIR / "engine.js").read_text(encoding="utf-8")


def engine_in_import():
    """The engine as Tag Manager would run it: the script inside the Custom HTML tag of the consent folder's own import, with
    its script tags taken off. FileNotFoundError when the folder holds no import."""
    data = json.loads((CONSENT_DIR / IMPORT_FILE).read_text(encoding="utf-8"))
    tags = [t for t in data["containerVersion"]["tag"] if t.get("name") == ENGINE_TAG]
    assert len(tags) == 1, f"the import must hold one tag named {ENGINE_TAG}"
    html = next(p["value"] for p in tags[0]["parameter"] if p.get("key") == "html")
    assert html.startswith(SCRIPT_OPEN) and html.endswith(SCRIPT_CLOSE), "the engine tag must hold the engine in one script tag"
    return html[len(SCRIPT_OPEN):-len(SCRIPT_CLOSE)]


def built_engine(std=None):
    """engine.js with the standard filled in, the way build_consent.py fills it. With DAM_CONSENT_ENGINE=import the folder's own
    standard is not filled in again: the engine already built into the folder's import is the one that runs. Another standard
    is still filled into engine.js, since an import holds one engine, for one standard."""
    wanted = std if std is not None else standard()
    if os.environ.get("DAM_CONSENT_ENGINE") == "import" and json.dumps(wanted) == json.dumps(standard()):
        return engine_in_import()
    raw = raw_engine()
    assert raw.count(MARKER) == 1, "engine.js must hold the standard's marker exactly once"
    return raw.replace(MARKER, json.dumps(wanted))


# ── The browser ──────────────────────────────────────────────────────────────

class BrowserMissing(Exception):
    pass


# Nothing in a test run may reach the network. Every request the page makes is fulfilled or refused by `context.route`, and
# every WebSocket is taken by `context.route_web_socket`; these two settings are the floor under both. A proxy that nothing
# listens on takes whatever is not fulfilled (Playwright puts loopback behind it too), and WebRTC may send no UDP except
# through that proxy. test_the_browser_itself_refuses_every_host_but_the_fixture proves it with a listener on loopback.
BLOCKED = {"proxy": {"server": "http://127.0.0.1:9"}, "args": ["--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]}


def launch_chromium(block=True):
    """(playwright, browser), or BrowserMissing saying what to install."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise BrowserMissing("Playwright is not installed: pip install 'coreforged-mcp[test]'") from exc
    pw = sync_playwright().start()
    try:
        return pw, pw.chromium.launch(**(BLOCKED if block else {}))
    except Exception as exc:
        pw.stop()
        raise BrowserMissing(f"Chromium will not start ({type(exc).__name__}): python -m playwright install chromium") from exc


def missing_browser_outcome(env=None):
    """'fail' when DAM_REQUIRE_BROWSER=1 (the City host's run), else 'skip'."""
    env = os.environ if env is None else env
    return "fail" if env.get("DAM_REQUIRE_BROWSER") == "1" else "skip"


# ── What the page holds ──────────────────────────────────────────────────────

INIT_JS = r"""
(function () {
  var cfg = %CFG%;
  window.__cfg = cfg;
  function plain(x) { return Object.prototype.toString.call(x) === '[object Arguments]' ? Array.prototype.slice.call(x) : x; }
  window.__seq = function () {
    return (window.dataLayer || []).map(function (e) { var p = plain(e); return JSON.parse(JSON.stringify(p === undefined ? null : p)); });
  };
  // Google's state for the visitor: a type's last update, else its default from a command whose region holds the country.
  window.__state = function () {
    var st = {}, updated = {};
    (window.dataLayer || []).forEach(function (e) {
      if (Object.prototype.toString.call(e) !== '[object Arguments]' || e[0] !== 'consent') return;
      var m = e[2] || {}, k;
      if (e[1] === 'default') {
        if (m.region && m.region.indexOf(cfg.country) === -1) return;
        for (k in m) { if (k !== 'region' && k !== 'wait_for_update' && !updated[k]) st[k] = m[k]; }
      } else if (e[1] === 'update') {
        for (k in m) { st[k] = m[k]; updated[k] = true; }
      }
    });
    return st;
  };
  window.__tagReads = [];
  window.__calls = [];
  var calls = window.__calls;
  if (cfg.hook) {
    var layer = window.dataLayer = window.dataLayer || [];
    var push = layer.push;
    layer.push = function () {
      for (var i = 0; i < arguments.length; i++) {
        if (arguments[i] && arguments[i].event === cfg.event) window.__tagReads.push({ when: 'event', state: window.__state() });
      }
      return push.apply(this, arguments);
    };
  }
  // Anything that leaves the page, reads its address or writes to the device is logged, then let through.
  function wrap(obj, name, label) {
    var f = obj && obj[name];
    if (typeof f !== 'function') return;
    obj[name] = function () { calls.push(label + ' ' + String(arguments[0]).slice(0, 120)); return f.apply(this, arguments); };
  }
  wrap(navigator, 'sendBeacon', 'sendBeacon');
  wrap(window, 'fetch', 'fetch');
  wrap(XMLHttpRequest.prototype, 'open', 'xhr');
  wrap(Storage.prototype, 'setItem', 'storage-write');
  wrap(Storage.prototype, 'removeItem', 'storage-remove');
  wrap(Storage.prototype, 'clear', 'storage-clear');
  wrap(Storage.prototype, 'getItem', 'storage.read');                  // reads count too (CipherWard, LOW-G); not "storage-", so the write checks stay as they are
  wrap(window.cookieStore, 'set', 'cookieStore.set');
  wrap(window.cookieStore, 'delete', 'cookieStore.delete');
  wrap(window.indexedDB, 'open', 'indexedDB.open');
  wrap(window.indexedDB, 'deleteDatabase', 'indexedDB.deleteDatabase');
  wrap(navigator.serviceWorker, 'register', 'serviceWorker.register');
  ['RTCPeerConnection', 'webkitRTCPeerConnection', 'EventSource', 'WebTransport'].forEach(function (name) {
    var Orig = window[name];
    if (typeof Orig !== 'function') return;
    var Spy = function () { calls.push('construct ' + name); return Reflect.construct(Orig, arguments); };
    Spy.prototype = Orig.prototype;
    window[name] = Spy;
  });
  // A worker is a global of its own, and nothing above reaches into it, and route_web_socket never sees its sockets. Each classic
  // worker starts behind a wrapper that spies on its sockets, fetches and databases and reports every call to the page; every
  // worker is counted, module workers and shared workers included.
  var WORKER_SPY = '(function(){var s=self,log=function(m){try{s.postMessage({__damSpy:m})}catch(e){}};' +
    '["WebSocket","EventSource","WebTransport"].forEach(function(n){var O=s[n];if(typeof O!=="function")return;' +
    'var S=function(){log("worker construct "+n+" "+arguments[0]);return Reflect.construct(O,arguments)};S.prototype=O.prototype;s[n]=S});' +
    'var F=s.fetch;if(F)s.fetch=function(){log("worker fetch "+arguments[0]);return F.apply(this,arguments)};' +
    'var I=s.indexedDB;if(I&&I.open){var o=I.open;I.open=function(){log("worker indexedDB.open "+arguments[0]);return o.apply(this,arguments)}}' +
    '})();';
  ['Worker', 'SharedWorker'].forEach(function (name) {
    var Orig = window[name];
    if (typeof Orig !== 'function') return;
    var Spy = function (url, options) {
      calls.push('construct ' + name + ' ' + String(url).slice(0, 80));
      var target = url;
      if (name === 'Worker' && !(options && options.type === 'module')) {
        var wrapper = WORKER_SPY + 'importScripts(' + JSON.stringify(String(new URL(String(url), location.href))) + ');';
        target = URL.createObjectURL(new Blob([wrapper], { type: 'text/javascript' }));
      }
      var worker = Reflect.construct(Orig, options === undefined ? [target] : [target, options]);
      if (name === 'Worker') worker.addEventListener('message', function (e) { if (e.data && e.data.__damSpy) calls.push(e.data.__damSpy); });
      return worker;
    };
    Spy.prototype = Orig.prototype;
    window[name] = Spy;
  });
  function watch(proto, prop) {
    var d = Object.getOwnPropertyDescriptor(proto, prop);
    if (!d) return;
    Object.defineProperty(proto, prop, {
      configurable: true, enumerable: d.enumerable,
      get: d.get && function () { calls.push('read document.' + prop); return d.get.call(this); },
      set: d.set && function (v) { calls.push('write document.' + prop); return d.set.call(this, v); }
    });
  }
  ['cookie', 'referrer', 'URL', 'documentURI'].forEach(function (p) { watch(Document.prototype, p); });
})();
"""

GPC_JS = "Object.defineProperty(Navigator.prototype,'globalPrivacyControl',{get:function(){return true},configurable:true});"
BLOCK_STORAGE_JS = ("Object.defineProperty(window,'localStorage',{configurable:true,"
                    "get:function(){throw new DOMException('The operation is insecure.','SecurityError');}});")

# Google's code arriving: it makes its globals and its consent state in one go, from the default commands that hold the
# visitor's country. "never" leaves the page with no Google code at all; "unreadable" gives it the globals and no state.
GOOGLE_JS = r"""
(function () {
  var g = window.__cfg.google;
  function arrive() {
    var entries = {};
    (window.dataLayer || []).forEach(function (c) {
      if (Object.prototype.toString.call(c) === '[object Arguments]' && c[0] === 'consent' && c[1] === 'default') {
        var m = c[2] || {};
        if (!m.region || m.region.indexOf(window.__cfg.country) !== -1) {
          for (var k in m) { if (k !== 'region' && k !== 'wait_for_update') entries[k] = { 'default': m[k] === 'granted' }; }
        }
      }
    });
    window.google_tag_manager = window.google_tag_manager || {};
    window.google_tag_data = { ics: { entries: entries } };
  }
  window.__googleArrives = arrive;
  if (g.mode === 'now') arrive();
  else if (g.mode === 'unreadable') { window.google_tag_manager = {}; window.google_tag_data = {}; }
  else if (g.mode === 'after') setTimeout(arrive, g.delay);
})();
"""

TAG_JS = "window.__tagReads.push({ when: 'load', state: window.__state() });"

# A conversion page with a tall hero: the banner has to be wholly in view without scrolling to it.
BODY = ('<main style="min-height:1400px"><h1>Hero</h1><p>Sell the thing.</p>'
        '<a href="/buy" data-cta class="cta">Buy now</a></main><footer><p>Footer</p></footer>')


def page_html(engines, in_body, pre_body, body):
    scripts = "".join("<script>" + e + "</script>" for e in engines)
    scripts += "<script>" + GOOGLE_JS + "</script><script>" + TAG_JS + "</script>"
    head = "" if in_body else scripts
    inner = pre_body + (scripts if in_body else "") + body
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Fixture</title>'
            + head + "</head><body>" + inner + "</body></html>")


# What the harness measures is read through the prototypes. An <img name=...> or a <form> on the page stands in for any member of
# document (querySelectorAll, documentElement, body) and for any member of a form, and a harness that read them would go blind:
# a banners() == 0 assertion could pass on a page that has a banner (CipherWard, LOW-F). `document` itself and the window's own
# functions can't be shadowed, so these four helpers are all a measurement needs.
_MEASURE_JS = """
  const all = s => Document.prototype.querySelectorAll.call(document, s);
  const rect = e => Element.prototype.getBoundingClientRect.call(e);
  const text = e => Object.getOwnPropertyDescriptor(Node.prototype, 'textContent').get.call(e);
  const attr = (e, n) => Element.prototype.getAttribute.call(e, n);
"""


class Visit:
    """One visit to a fixture page in a fresh browser context, settled and ready to look at.

    country: where Google puts the visitor. google: "now", "never", "unreadable", or the milliseconds until Google's code
    arrives. storage: what the device already holds (written before the page loads). unbuilt: the template as it sits in
    the repo, with no standard in it. clock: a fake clock, so a minute of waiting costs nothing.
    """

    def __init__(self, browser, *, country="DE", google="now", gpc=False, storage=None, std=None, engines=1,
                 in_body=False, pre_body="", unbuilt=False, query="", path="/page", viewport=(1366, 768), body=BODY, hook=True,
                 block_storage=False, clock=True, settle_ms=1500):
        self.std = std if std is not None else standard()
        self.clock = clock
        self.outside = []
        self.sockets = []                  # every WebSocket the page opened (it is mocked: nothing is ever connected)
        self.socket_messages = []          # and what the page sent over them
        self.errors = []
        self.query = query
        self.path = path                   # the fixture page answers at this path: a conversion page's, say
        gcfg = {"mode": "after", "delay": google} if isinstance(google, int) and not isinstance(google, bool) else {"mode": google}
        cfg = {"country": country, "hook": hook, "event": self.std["event"]["name"], "google": gcfg}
        text = raw_engine() if unbuilt else built_engine(self.std)
        self.html = page_html([text] * engines, in_body, pre_body, body)
        self.ctx = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]})
        if clock:
            self.ctx.clock.install()
        self.ctx.add_init_script(INIT_JS.replace("%CFG%", json.dumps(cfg)))
        if gpc:
            self.ctx.add_init_script(GPC_JS)
        if block_storage:
            self.ctx.add_init_script(BLOCK_STORAGE_JS)
        self.ctx.route("**/*", self._route)
        self.ctx.route_web_socket(re.compile(".*"), self._socket)       # WebSockets bypass context.route
        self.page = self.ctx.new_page()
        self.page.set_default_timeout(5000)          # a banner that never comes fails a press in 5 s, not 30
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        if storage is not None and not block_storage:
            self.page.goto(ORIGIN + "/seed")
            self.page.evaluate("s => { for (const k in s) localStorage.setItem(k, s[k]); }", storage)
        self.page.goto(ORIGIN + path + query)
        self.settle(settle_ms)

    def _socket(self, ws):
        # Not connected to its server: the page sees an open socket, and Playwright holds the other end.
        self.sockets.append(ws.url)
        ws.on_message(lambda message: self.socket_messages.append(str(message)))

    def cookies(self):
        """The browser's own cookie jar for this context, whatever wrote to it: document.cookie, cookieStore or a header."""
        try:
            self.page.evaluate("typeof cookieStore === 'undefined' ? 0 : cookieStore.getAll().then(() => 0)")  # let a pending write land
        except Exception:
            pass
        return self.ctx.cookies()

    def _route(self, route):
        url = route.request.url
        if url.startswith(ORIGIN + self.path):
            route.fulfill(status=200, content_type="text/html", body=self.html)
        elif url.startswith(ORIGIN + "/privacy/"):
            route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>Privacy</title><p>The policy.</p>")
        elif url.startswith(ORIGIN + "/seed"):
            route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>seed</title>")
        else:
            if not url.endswith("/favicon.ico"):
                self.outside.append(url)
            route.abort()

    # time and the visitor
    def settle(self, ms=1500):
        if self.clock:
            try:
                self.page.clock.run_for(ms)
            except Exception as exc:
                # A timer callback in the page threw (the engine losing a document method to an <img name=...>, say). The
                # fake clock re-raises it here; it is the page's error, so it goes where a real page's errors go.
                if "Clock.run_for" not in str(exc):
                    raise
                self.errors.append(str(exc).splitlines()[0])
        else:
            self.page.wait_for_timeout(ms)

    def press(self, choice):
        self.page.click(f"#pcb-banner button[data-choice={choice}]")
        self.settle(100)

    def reopen(self):
        self.page.click("a[data-privacy-choices]")

    def reload(self, ms=1500):
        self.page.reload()
        self.settle(ms)

    def add_copy_of_engine(self):
        """A second copy arriving after the page is up: a late tag, or a tag that fires again."""
        self.page.add_script_tag(content=built_engine(self.std))

    def close(self):
        self.ctx.close()

    # what the page holds
    def seq(self):
        return self.page.evaluate("window.__seq()")

    def commands(self):
        out = []
        for entry in self.seq():
            if isinstance(entry, list) and entry[:1] == ["consent"]:
                out.append((entry[1], entry[2] if len(entry) > 2 else {}))
        return out

    def updates(self):
        return [m for kind, m in self.commands() if kind == "update"]

    def defaults_sent(self):
        return [m for kind, m in self.commands() if kind == "default"]

    def events(self):
        name = self.std["event"]["name"]
        return [e for e in self.seq() if isinstance(e, dict) and e.get("event") == name]

    def state(self):
        raw = self.page.evaluate("window.__state()")
        return {t: raw.get(t, "granted") for t in self.std["types"]}

    def tag_reads(self):
        reads = self.page.evaluate("window.__tagReads")
        return [{"when": r["when"], "state": {t: r["state"].get(t, "granted") for t in self.std["types"]}} for r in reads]

    def calls(self):
        return self.page.evaluate("window.__calls.slice()")

    def indexed_db(self):
        """What IndexedDB holds for this site, read the way the cookie jar is: by the browser (storage_state) and by asking the
        page (indexedDB.databases())."""
        self.page.wait_for_timeout(150)                 # real time: let a write that was just started land
        origins = self.ctx.storage_state(indexed_db=True).get("origins", [])
        return {"stored": [(o["origin"], o["indexedDB"]) for o in origins if o.get("indexedDB")],
                "databases": self.page.evaluate("indexedDB.databases().then(all => all.map(d => d.name))")}

    def leave_and_return(self, how="navigate_away", ms=1500):
        """Leaves the page with its banner unanswered, as a visitor does (by following a link away, or by closing the tab),
        and comes back to it."""
        if how == "close_the_tab":
            self.page.close()
            self.page = self.ctx.new_page()
            self.page.set_default_timeout(5000)
        else:
            self.page.goto(ORIGIN + "/privacy/")
        self.page.goto(ORIGIN + self.path + self.query)
        self.settle(ms)

    def storage(self):
        try:
            return self.page.evaluate("() => { var o = {}; for (var i = 0; i < localStorage.length; i++) "
                                      "{ var k = localStorage.key(i); o[k] = localStorage.getItem(k); } return o; }")
        except Exception:
            return None

    def count(self, selector):
        """How many elements match, asked through the prototypes (_MEASURE_JS), so that nothing on the page can stand in for it."""
        return self.page.evaluate("s => {" + _MEASURE_JS + " return all(s).length; }", selector)

    def rects(self, selector):
        return self.page.evaluate("s => {" + _MEASURE_JS + """ return Array.from(all(s)).map(e => {
            const r = rect(e); return { x: r.x, y: r.y, w: r.width, h: r.height, text: text(e) }; }); }""", selector)

    def banners(self):
        return self.count("#pcb-banner")

    def box(self, selector):
        found = self.rects(selector)
        return found[0] if found else None

    def buttons(self):
        """For each button in the banner: its label, its box and the styles that make one louder than another."""
        return self.page.evaluate("() => {" + _MEASURE_JS + """ return Array.from(all('#pcb-banner button.pcb-choice')).map(b => {
            const r = rect(b), s = getComputedStyle(b);
            return { label: text(b), choice: attr(b, 'data-choice'), x: r.x, y: r.y, w: r.width, h: r.height,
              style: [s.fontSize, s.fontWeight, s.color, s.backgroundColor, s.borderTopWidth, s.borderTopColor, s.borderTopStyle,
                      s.borderRadius, s.opacity, s.paddingTop, s.paddingLeft, s.textDecorationLine].join('|') }; }); }""")

    def banner_facts(self):
        return self.page.evaluate("() => {" + _MEASURE_JS + """ const found = all('#pcb-banner'); if (!found.length) return null;
            const b = found[0], r = rect(b), p = Element.prototype.querySelector.call(b, 'p');
            return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, h: r.height, w: r.width,
              vw: innerWidth, vh: innerHeight, text: parseFloat(getComputedStyle(p).fontSize),
              bg: getComputedStyle(b).backgroundColor, role: attr(b, 'role'), label: attr(b, 'aria-label'),
              cta: Element.prototype.querySelectorAll.call(b, '[data-cta]').length }; }""")


class Listener:
    """Counts what reaches 127.0.0.1: TCP connections (a fetch, a WebSocket, an image, a beacon and a preconnect each open
    one) and UDP datagrams (WebRTC's STUN). The proof that a browser is cut off from the network."""

    def __init__(self):
        import socket
        import threading
        self.tcp_hits = 0
        self.udp_hits = 0
        self._tcp = socket.socket()
        self._tcp.bind(("127.0.0.1", 0))
        self._tcp.listen(16)
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._udp.bind(("127.0.0.1", 0))
        self.tcp_port = self._tcp.getsockname()[1]
        self.udp_port = self._udp.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()
        threading.Thread(target=self._receive, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self._tcp.accept()
            except OSError:
                return
            self.tcp_hits += 1
            conn.close()

    def _receive(self):
        while True:
            try:
                self._udp.recvfrom(2048)
            except OSError:
                return
            self.udp_hits += 1

    def close(self):
        for sock in (self._tcp, self._udp):
            try:
                sock.close()
            except OSError:
                pass


def full_state(std, *maps, region=True):
    """The state after the given updates, in a visitor's region (every type denied first) or outside it (all granted)."""
    state = {t: ("denied" if region else "granted") for t in std["types"]}
    for m in maps:
        state.update(m)
    return state


def gpc_reading(std):
    """What Global Privacy Control with no saved choice must do, read from the standard's own gpc setting.

    A setting that names a choice granting no ad signal makes that choice's grants apply and the banner stay away.
    Anything else (the shipped "ads_off", or a choice that would grant ads) turns the three ad signals off and the banner
    still asks. Q-A is the Magistrate's to rule: this follows whichever reading standard.json holds."""
    setting = std["gpc"]["counts_as"]
    grants = std["grants"]
    if setting in grants and all(grants[setting].get(s) == "denied" for s in std["ad_signals"]):
        return {"update": grants[setting], "asks": False}
    return {"update": {s: "denied" for s in std["ad_signals"]}, "asks": True}


# ── The mutation run ─────────────────────────────────────────────────────────
# Each mutation breaks one rule in a scratch copy of the engine, and the browser tests must turn red. The first seven are
# CipherWard's privacy-breaking mutations (MEDIUM-5, 2026-11-23), which the static tests let through 30 of 30; the eighth is
# the plan's own case. The rest are the three that the static tests already catch, the two shapes LOW-5 says the static
# before-any-return pin misses (a braced return and a throw), a once-guard on a window name, and the GPC rail's operator.
# An anchor that stops matching the engine fails test_every_mutation_anchor_still_matches_the_engine.

MUTATIONS = [
    {"id": "gpc-ads-off-removed", "name": "the GPC ads-off branch removed",
     "edits": [("engine.js", "} else if (held.adsOff || sendsGlobalPrivacyControl()) {", "} else if (held.adsOff) {")]},
    {"id": "gpc-grants-accept-all", "name": "GPC made to grant Accept all",
     "edits": [("engine.js", "currentChoice = STANDARD.gpc.counts_as;", "currentChoice = CHOICES[CHOICES.length - 1];")]},
    {"id": "any-click-is-accept-all", "name": "any click on the banner counted as Accept all",
     "edits": [("engine.js", "if (CHOICES.indexOf(choice) !== -1) choose(choice);",
                "choose(CHOICES.indexOf(choice) !== -1 ? choice : CHOICES[CHOICES.length - 1]);")]},
    {"id": "default-after-saved-choice", "name": "the default moved after the saved choice",
     "edits": [("engine.js", "window.gtag('consent', 'default', defaults);\n", ""),
               ("engine.js", "// ── The banner ──", "window.gtag('consent', 'default', defaults);\n  // ── The banner ──")]},
    {"id": "earlier-none-asked-again", "name": "an earlier none asked again",
     "edits": [("engine.js", "if (denies(earlier, allTypesOf(earlier))) return { choice: earlier, adsOff: false };", "")]},
    {"id": "sendbeacon-on-press", "name": "a sendBeacon on each press",
     "edits": [("engine.js", "window.dataLayer.push(event);",
                "window.dataLayer.push(event);\n    navigator.sendBeacon('https://collect.example/c', choice);")]},
    {"id": "event-carries-address", "name": "the event carrying the page address",
     "edits": [("engine.js", "var event = { event: EVENT.name };", "var event = { event: EVENT.name, page: window.location.href };")]},
    {"id": "update-after-stub-tag", "name": "the saved update moved after the stub tag (the plan's case)",
     "edits": [("engine.js", "if (currentChoice) {\n    window.gtag('consent', 'update', copyOf(GRANTS[currentChoice]));",
                "if (currentChoice) {\n    setTimeout(function () { window.gtag('consent', 'update', copyOf(GRANTS[currentChoice])); }, 0);")]},
    {"id": "update-after-event", "name": "a press's update moved after its event",
     "edits": [("engine.js",
                "window.gtag('consent', 'update', copyOf(GRANTS[choice]));\n    var event = { event: EVENT.name };\n"
                "    event[EVENT.datalayer_key] = choice;\n    window.dataLayer.push(event);",
                "var event = { event: EVENT.name };\n    event[EVENT.datalayer_key] = choice;\n"
                "    window.dataLayer.push(event);\n    window.gtag('consent', 'update', copyOf(GRANTS[choice]));")]},
    {"id": "return-visit-resaves", "name": "a return visit re-saving the choice",
     "edits": [("engine.js", "if (current) return { choice: current, adsOff: false };",
                "if (current) { storageSet(CHOICE_KEY, current); return { choice: current, adsOff: false }; }")]},
    {"id": "address-step-live", "name": "the address step made live (replaceState)",
     "edits": [("engine.js", "// ── The saved choice",
                "window.history.replaceState(null, '', window.location.pathname);\n  // ── The saved choice")]},
    {"id": "guard-before-defaults", "name": "a once-guard on a window name before the defaults (HIGH-1's shape)",
     "edits": [("engine.js", "if (!Array.isArray(window.dataLayer)) window.dataLayer = [];",
                "if (window.privacyChoicesEngine) return;\n  window.privacyChoicesEngine = true;\n  if (!Array.isArray(window.dataLayer)) window.dataLayer = [];")]},
    {"id": "throw-before-defaults", "name": "a throw placed before the defaults (LOW-5)",
     "edits": [("engine.js", "if (!Array.isArray(window.dataLayer)) window.dataLayer = [];",
                "if (typeof window.__nope === 'undefined') throw new Error('before the defaults');\n  if (!Array.isArray(window.dataLayer)) window.dataLayer = [];")]},
    {"id": "braced-return-before-defaults", "name": "a braced return placed before the defaults (LOW-5)",
     "edits": [("engine.js", "if (!Array.isArray(window.dataLayer)) window.dataLayer = [];",
                "if (typeof window.__nope === 'undefined') {\n    return;\n  }\n  if (!Array.isArray(window.dataLayer)) window.dataLayer = [];")]},
    {"id": "gpc-rail-and-to-or", "name": "the GPC rail's && made || (LOW-5)",
     "edits": [("engine.js", "GRANTS.hasOwnProperty(setting) && denies(setting, AD_SIGNALS)",
                "GRANTS.hasOwnProperty(setting) || denies(setting, AD_SIGNALS)")]},
    # What CipherWard's notes on the first suite found it let through (2026-11-23): the first four, and the scroll he found caught by accident.
    {"id": "websocket-on-press", "name": "a WebSocket carrying the page address on each press",
     "edits": [("engine.js", "window.dataLayer.push(event);",
                "window.dataLayer.push(event);\n    var ws = new WebSocket('ws://127.0.0.1:9/c');\n"
                "    ws.onopen = function () { ws.send(window.location.href); };")]},
    {"id": "cookiestore-id-on-load", "name": "an id cookie set through cookieStore on every load",
     "edits": [("engine.js", "// ── The address step",
                "try { window.cookieStore.set('uid', String(Math.random())); } catch (e) {}\n  // ── The address step")]},
    {"id": "close-grants-accept-all", "name": "the × close control grants Accept all",
     "edits": [("engine.js", "target.classList.contains('pcb-close')) {\n          closeBanner();",
                "target.classList.contains('pcb-close')) {\n          choose(CHOICES[CHOICES.length - 1]);")]},
    {"id": "unanswered-40s-grants", "name": "a banner left unanswered for 40 s grants Accept all",
     "edits": [("engine.js", "getBody().appendChild(bannerEl);",  # the engine's own body, since LOW-1's fix
                "getBody().appendChild(bannerEl);\n      setTimeout(function () { if (bannerEl) choose(CHOICES[CHOICES.length - 1]); }, 40000);")]},
    {"id": "scroll-grants-accept-all", "name": "a scroll with the banner up grants Accept all",
     "edits": [("engine.js", "showWhereDenied(0, null);",
                "window.addEventListener('scroll', function () { if (bannerEl) choose(CHOICES[CHOICES.length - 1]); });\n  showWhereDenied(0, null);")]},
    # What CipherWard's re-check of the gap pass found it let through (2026-11-23).
    {"id": "worker-websocket-on-press", "name": "a WebSocket opened from a worker, carrying the page address, on each press",
     "edits": [("engine.js", "window.dataLayer.push(event);",
                "window.dataLayer.push(event);\n"
                "    var w = new Worker(URL.createObjectURL(new Blob([\"onmessage = function (e) { var s = new WebSocket('ws://127.0.0.1:9/c'); "
                "s.onopen = function () { s.send(e.data); }; };\"], { type: 'text/javascript' })));\n"
                "    w.postMessage(window.location.href);")]},
    {"id": "worker-webtransport-on-press", "name": "a WebTransport opened from a worker on each press",
     "edits": [("engine.js", "window.dataLayer.push(event);",
                "window.dataLayer.push(event);\n"
                "    new Worker(URL.createObjectURL(new Blob([\"try { new WebTransport('https://127.0.0.1:9/t'); } catch (e) {}\"], "
                "{ type: 'text/javascript' })));")]},
    {"id": "indexeddb-id-on-load", "name": "an id written to IndexedDB on every load",
     "edits": [("engine.js", "// ── The address step",
                "try { var idb = window.indexedDB.open('uid', 1); idb.onupgradeneeded = function () { "
                "idb.result.createObjectStore('ids').put(String(Math.random()), 'uid'); }; } catch (e) {}\n  // ── The address step")]},
    {"id": "policy-link-grants-accept-all", "name": "a click on the banner's policy link grants Accept all",
     "edits": [("engine.js", "var choice = target && target.getAttribute ? target.getAttribute('data-choice') : null;",
                "if (target && target.closest && target.closest('a')) { choose(CHOICES[CHOICES.length - 1]); return; }\n"
                "        var choice = target && target.getAttribute ? target.getAttribute('data-choice') : null;")]},
    {"id": "pagehide-saves-accept-all", "name": "leaving an unanswered page saves Accept all, and the next visit applies it",
     "edits": [("engine.js", "showWhereDenied(0, null);",
                "window.addEventListener('pagehide', function () { if (!currentChoice) saveChoice(CHOICES[CHOICES.length - 1]); });\n"
                "  showWhereDenied(0, null);")]},
    # What CipherWard's re-judge of the consent rulings found in the harness and its tests (2026-11-24).
    {"id": "unbuilt-reads-the-device", "name": "an unbuilt engine reads the saved choice before it refuses",
     "edits": [("engine.js", "window.gtag('consent', 'default', deniedFor(FAIL_CLOSED_TYPES));",
                "try { window.localStorage.getItem('privacy_choice'); } catch (e) {}\n"
                "    window.gtag('consent', 'default', deniedFor(FAIL_CLOSED_TYPES));")]},
    {"id": "late-copy-leaves-the-ads-on", "name": "a late copy no longer lets GPC end a press's ad grant (LOW-C's pin)",
     "edits": [("engine.js", "if (sendsGlobalPrivacyControl()) window.gtag('consent', 'update', copyOf(ADS_OFF));",
                "if (sendsGlobalPrivacyControl() && !secondCopy) window.gtag('consent', 'update', copyOf(ADS_OFF));")]},
    # What CipherWard's notes on the names round found (2026-11-24): the usability check's values and region codes. The cases
    # for them are in the names file, so these rows run that file and not the browser file.
    {"id": "grant-values-unchecked", "name": "a grant value that is neither denied nor granted passes the usability check",
     "files": ["test_dam_consent_engine_names.py"],
     "edits": [("engine.js", "if (!allIn(Object.keys(grant).map(function (type) { return grant[type]; }), CONSENT_VALUES)) return false;",
                "")]},
    {"id": "regions-without-subdivisions", "name": "a subdivision code such as ES-CN is no longer a region",
     "files": ["test_dam_consent_engine_names.py"],
     "edits": [("engine.js", "/^(?!UK|EL|EU)[A-Z]{2}(-[A-Z0-9]{1,3})?$/", "/^(?!UK|EL|EU)[A-Z]{2}$/")]},
    {"id": "regions-that-only-look-like-countries", "name": "UK, EL and EU pass as regions",
     "files": ["test_dam_consent_engine_names.py"],
     "edits": [("engine.js", "/^(?!UK|EL|EU)[A-Z]{2}(-[A-Z0-9]{1,3})?$/", "/^[A-Z]{2}(-[A-Z0-9]{1,3})?$/")]},
    # The ad signal rule, and the guard on where the two consent values may be used (2026-11-24). Their cases are in the names
    # file and the rules file, so these rows run those and not the browser file.
    {"id": "ad-signals-not-the-ad-types", "name": "an ad signal list that is not exactly the ad types passes the usability check",
     "files": ["test_dam_consent_engine_names.py", "test_dam_consent_engine_rules.py"],
     "edits": [("engine.js", "if (!sameSet(s.ad_signals, adTypes)) return false;", "")]},
    {"id": "consent-values-used-beyond-the-check", "name": "the two consent values are used outside the usability check",
     "files": ["test_dam_consent_engine_rules.py"],
     "edits": [("engine.js", "if (!standardIsUsable(STANDARD)) STANDARD = {};",
                "if (!standardIsUsable(STANDARD)) STANDARD = {};\n  var spare = CONSENT_VALUES[1];")]},
]

# A mutation of the standard, which the engine takes as given: the browser tests hold the standard to walkie 377's words.
STANDARD_MUTATIONS = [
    {"id": "standard-reject-all-grants-analytics", "name": "the standard's Reject all grants analytics",
     "edits": [("standard.json", '"none": {\n      "analytics_storage": "denied",', '"none": {\n      "analytics_storage": "granted",')]},
    {"id": "standard-event-renamed", "name": "the standard renames the consent_choice event",
     "edits": [("standard.json", '"event": { "name": "consent_choice"', '"event": { "name": "cmp_choice"')]},
]


# A mutation of the builder, which turns the standard and a site's policy links into the import. The builder's own tests hold it.
BUILDER_MUTATIONS = [
    {"id": "builder-paths-not-sorted", "name": "the privacy paths left in the order the links came in",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'paths = sorted({urllib.parse.urlsplit(link).path.rstrip("/") for link in links})',
                'paths = list(dict.fromkeys(urllib.parse.urlsplit(link).path.rstrip("/") for link in links))')]},
    {"id": "builder-paths-not-escaped", "name": "the privacy paths put into the pattern unescaped",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", r'escaped = [re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", path) for path in paths]',
                "escaped = list(paths)")]},
    {"id": "builder-one-link-wrapped", "name": "a single link wrapped in a group, so one link builds another pattern",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'body = escaped[0] if len(escaped) == 1 else "(?:" + "|".join(escaped) + ")"',
                'body = "(?:" + "|".join(escaped) + ")"')]},
    {"id": "builder-banner-link-is-the-last", "name": "the banner given the last link and not the first",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'std["banner"]["privacy_link"]["href"] = links[0]',
                'std["banner"]["privacy_link"]["href"] = links[-1]')]},
    {"id": "builder-pattern-from-the-first-link", "name": "the pattern built from the first link alone",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", '_text_param("arg1", page_pattern(links))', '_text_param("arg1", page_pattern(links[:1]))')]},
    {"id": "builder-repeats-kept", "name": "a repeated path kept in the pattern",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'paths = sorted({urllib.parse.urlsplit(link).path.rstrip("/") for link in links})',
                'paths = sorted([urllib.parse.urlsplit(link).path.rstrip("/") for link in links])')]},
    {"id": "builder-no-cap-on-links", "name": "no limit on how many links a build takes",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", "if not links or len(links) > MAX_PRIVACY_LINKS:", "if not links:")]},
    {"id": "builder-later-links-unchecked", "name": "only the first link checked",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", "return [check_privacy_link(item) for item in links]",
                "return [check_privacy_link(links[0])] + links[1:]")]},
    {"id": "builder-dot-segments-allowed", "name": "a dot segment let through, written . or %2e",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'if any(_is_dot_segment(segment) for segment in parts.path.split("/")):',
                'if ".." in parts.path.split("/"):')]},
    {"id": "builder-slash-run-is-a-page", "name": "a link of only slashes let through as a page",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'if not parts.path.rstrip("/"):',
                'if parts.path in ("", "/"):')]},
    {"id": "builder-malformed-address-raises", "name": "a malformed address ending the build in a traceback",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'raise BuildError("the policy link is not a web address a browser could open: " + link)',
                'raise')]},
    {"id": "builder-escape-without-dollar", "name": "the escape class without $",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", r'escaped = [re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", path) for path in paths]',
                r'escaped = [re.sub(r"([.^*+?()\[\]{}|\\])", r"\\\1", path) for path in paths]')]},
    {"id": "builder-escape-without-star", "name": "the escape class without *",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", r'escaped = [re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", path) for path in paths]',
                r'escaped = [re.sub(r"([.^$+?()\[\]{}|\\])", r"\\\1", path) for path in paths]')]},
    {"id": "builder-escape-without-open-bracket", "name": "the escape class without [",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", r'escaped = [re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", path) for path in paths]',
                r'escaped = [re.sub(r"([.^$*+?()\]{}|\\])", r"\\\1", path) for path in paths]')]},
    {"id": "builder-escape-without-close-bracket", "name": "the escape class without ]",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", r'escaped = [re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", path) for path in paths]',
                r'escaped = [re.sub(r"([.^$*+?()\[{}|\\])", r"\\\1", path) for path in paths]')]},
    {"id": "builder-ignore-case-dropped", "name": "the privacy trigger's ignore_case turned off",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", '{"type": "BOOLEAN", "key": "ignore_case", "value": "true"}',
                '{"type": "BOOLEAN", "key": "ignore_case", "value": "false"}')]},
    {"id": "builder-user-name-host-accepted", "name": "a user name in the host let through",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'full_address = link.startswith("https://") and bool(parts.netloc) and "@" not in parts.netloc',
                'full_address = link.startswith("https://") and bool(parts.netloc)')]},
    {"id": "builder-plain-http-accepted", "name": "a plain http address let through",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'full_address = link.startswith("https://") and bool(parts.netloc) and "@" not in parts.netloc',
                'full_address = link.startswith(("https://", "http://")) and bool(parts.netloc) and "@" not in parts.netloc')]},
    {"id": "builder-protocol-relative-accepted", "name": "a //host link let through",
     "files": ["test_dam_consent_privacy_paths.py"],
     "edits": [("build_consent.py", 'on_the_site = link.startswith("/") and not link.startswith("//")',
                'on_the_site = link.startswith("/")')]},
]


def apply_edits(folder, edits):
    for name, old, new in edits:
        path = Path(folder) / name
        text = path.read_text(encoding="utf-8")
        assert text.count(old) == 1, f"{name}: the anchor matches {text.count(old)} times: {old[:60]!r}"
        path.write_text(text.replace(old, new, 1), encoding="utf-8")


def mutation_child_env(folder):
    """The environment of a mutation's run: the scratch copy of the consent folder, its engine built from that copy's sources
    whatever the caller set, and a browser required."""
    return child_env(DAM_CONSENT_DIR=str(folder), DAM_CONSENT_ENGINE="sources", DAM_REQUIRE_BROWSER="1",
                     PYTHONDONTWRITEBYTECODE="1",
                     COLUMNS="400")                       # wide, so a summary line keeps the "[XPASS(strict)]" that marks an unexpected pass


def run_mutations(only=(), jobs=4):
    tests_dir = Path(__file__).resolve().parent
    target = tests_dir / "test_dam_consent_browser.py"
    # A row runs the files it names ("files"), or the browser file. The baseline runs every file that any row of the table runs,
    # whichever rows were asked for, so that a row can't turn red only because its own file was already red.
    every_file = sorted({name for m in MUTATIONS + STANDARD_MUTATIONS + BUILDER_MUTATIONS for name in m.get("files", [target.name])})
    work = Path(tempfile.mkdtemp(prefix="dam_consent_mutation_"))
    chosen = [m for m in MUTATIONS + STANDARD_MUTATIONS + BUILDER_MUTATIONS if not only or m["id"] in only]

    def one(m):
        folder = work / (m["id"] if m else "baseline") / "consent"
        shutil.copytree(CONSENT_DIR, folder)
        if m:
            apply_edits(folder, m["edits"])
        files = [str(tests_dir / name) for name in (every_file if m is None else m.get("files", [target.name]))]
        env = mutation_child_env(folder)
        done = subprocess.run([sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", "-rf", "--maxfail=20", *files],
                              cwd=str(tests_dir.parent), env=env, capture_output=True, text=True)
        # A failure line is "FAILED path::test[param] - why". An unexpected pass of an xfail(strict) test, and the anchor
        # test (which reads the shipped engine, never the mutated copy), are not the browser tests catching anything.
        failed = [f for f in re.findall(r"^FAILED \S+?::(\S+)(?: - (.*))?$", done.stdout, re.M)
                  if "XPASS(strict)" not in f[1] and not f[0].startswith("test_every_mutation_anchor")]
        counts = {}
        for name, _why in failed:
            base = name.split("[", 1)[0]
            counts[base] = counts.get(base, 0) + 1
        lines = done.stdout.strip().splitlines()
        return ((m["name"] if m else "baseline (nothing broken)"), (lines[-1] if lines else done.stderr[-200:]),
                [f"{base} x{n}" if n > 1 else base for base, n in counts.items()])

    try:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            rows = list(pool.map(one, [None] + chosen))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    for name, summary, failed in rows:
        print(f"{name}\n    {summary}\n    red: {', '.join(failed) if failed else '(none)'}")
    caught = [r for r in rows[1:] if r[2]]
    print(f"\n{len(caught)} of {len(rows) - 1} mutations turned a test red; baseline red: {len(rows[0][2])}")
    return 0 if rows[0][2] == [] and len(caught) == len(rows) - 1 else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["mutate"]:
        sys.exit(run_mutations(tuple(sys.argv[2:])))
    print(__doc__)
