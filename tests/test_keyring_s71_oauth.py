"""OAuth installed-app loopback: refresh token straight to the ring (KEYRING-220 S-71).

`coreforged-mcp keyring oauth google-ads --grant pmm [--testing]` reads the Desktop client
from cf-gads-oauth-client, listens on 127.0.0.1 at a port the OS picks, sends the person to
Google's consent page with state and PKCE (S256), answers exactly one request, trades the
code at the token endpoint and always replaces cf-gads-refresh-token. It prints a receipt,
never a token.

Nothing here contacts Google. FakeGoogle stands in for the browser and the consent page
(oauth_loopback.open_browser: it sends the redirect a real browser would send to the
loopback listener) and for the token endpoint (oauth_loopback.safe_urlopen, mocked the way
test_keyring_r4.py mocks the server's). The listener itself is real. Every test runs under a
scratch HOME.
"""
import base64
import datetime
import hashlib
import http.client
import importlib.util
import io
import json
import socket
import sys
import threading
import time
import types
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PLUGIN = SRC / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_intake as intake  # noqa: E402

oauth = intake.oauth_loopback  # the module intake runs the flow with
ADS_SCOPE = "https://www.googleapis.com/auth/adwords"
CLIENT_ID = "123456789012-s71dummyclient.apps.googleusercontent.com"
CLIENT_SECRET = "GOCSPX-dummyCLIENTsecretS71x"
CLIENT_JSON = json.dumps({"installed": {
    "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": ["http://localhost"]}})
CODE = "4/0AdummyAUTHcodeS71-xyz"
REFRESH = "1//0dummyREFRESHtokenS71-abcdefghijklmnop"
ACCESS = "ya29.dummyACCESStokenS71"


def _s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()


class _Resp:
    def __init__(self, status, payload):
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body


class FakeGoogle:
    """The browser, the consent page and the token endpoint, all in this process."""

    def __init__(self, *, requests=None, token_payload=None, token_status=200, host_header=None):
        # Each request the "browser" sends: (path or None for the real redirect, params override).
        self.requests = requests if requests is not None else [("redirect", {})]
        self.token_payload = token_payload if token_payload is not None else {
            "access_token": ACCESS, "expires_in": 3599, "refresh_token": REFRESH,
            "scope": ADS_SCOPE, "token_type": "Bearer"}
        self.token_status = token_status
        self.host_header = host_header
        self.consent_urls = []
        self.browser_saw = []
        self.token_calls = []
        self.thread = None

    # --- the browser and the consent page ---
    def open_browser(self, url):
        self.consent_urls.append(url)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.challenge = q["code_challenge"]
        target = urllib.parse.urlsplit(q["redirect_uri"])
        self.thread = threading.Thread(target=self._browse, args=(target, q), daemon=True)
        self.thread.start()
        return True

    def _browse(self, target, q):
        for kind, override in self.requests:
            if kind == "silent":  # a preconnect: open a connection and send nothing
                with socket.create_connection((target.hostname, target.port), timeout=5):
                    time.sleep(0.2)
                continue
            params = {"state": q["state"], "code": CODE, "scope": ADS_SCOPE}
            params.update(override)
            params = {k: v for k, v in params.items() if v is not None}
            path = (kind if kind != "redirect" else "/") + "?" + urllib.parse.urlencode(params)
            conn = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
            try:
                if self.host_header:
                    conn.putrequest("GET", path, skip_host=True)
                    conn.putheader("Host", self.host_header)
                    conn.endheaders()
                else:
                    conn.request("GET", path)
                resp = conn.getresponse()
                self.browser_saw.append((resp.status, resp.read().decode("utf-8", "replace")))
            except Exception as e:  # refused, reset, or anything else: no answer from the listener
                self.browser_saw.append(("no answer", type(e).__name__))
            finally:
                conn.close()

    # --- the token endpoint ---
    def safe_urlopen(self, req, timeout=30):
        body = dict(urllib.parse.parse_qsl(req.data.decode("ascii")))
        self.token_calls.append({"url": req.full_url, "method": req.get_method(), "body": body,
                                 "headers": {k.lower(): v for k, v in req.header_items()}})
        if body.get("code") != CODE or _s256(body.get("code_verifier", "")) != self.challenge:
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {},
                                         io.BytesIO(b'{"error": "invalid_grant"}'))
        if self.token_status >= 400:
            raise urllib.error.HTTPError(req.full_url, self.token_status, "x", {},
                                         io.BytesIO(json.dumps(self.token_payload).encode()))
        return _Resp(self.token_status, self.token_payload)

    def join(self):
        if self.thread is not None:
            self.thread.join(timeout=10)


@pytest.fixture
def home(monkeypatch, tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    for var in ("COREFORGED_CALLER", "KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    return h


@pytest.fixture
def ring_with_client(home, tmp_path, capsys):
    f = tmp_path / "client_secret_dummy.json"
    f.write_text(CLIENT_JSON, encoding="utf-8")
    assert intake.main(["add", "cf-gads-oauth-client", "--from-file", str(f), "--grant", "pmm"]) == 0
    capsys.readouterr()
    return home


def _google(monkeypatch, **kwargs) -> FakeGoogle:
    g = FakeGoogle(**kwargs)
    monkeypatch.setattr(intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(oauth, "open_browser", g.open_browser)
    monkeypatch.setattr(oauth, "safe_urlopen", g.safe_urlopen)
    return g


def _ring(home):
    return home / ".coreforged" / "keyring"


def _plain_files(home) -> str:
    ring = _ring(home)
    return "".join(p.read_text(encoding="utf-8", errors="replace")
                   for p in ring.rglob("*") if p.is_file() and p.name != ".secrets.json")


def _ledger(home) -> list[dict]:
    p = _ring(home) / "checkout_ledger.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def _manifest_entry(home, name="cf-gads-refresh-token") -> dict:
    return json.loads((_ring(home) / "secret_manifest.json").read_text(encoding="utf-8"))["secrets"].get(name, {})


def _secret(name="cf-gads-refresh-token"):
    spec = importlib.util.spec_from_file_location("_kr_s71_srv", PLUGIN / "cfkr_server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m._get_secret(name)


def _oauth(*extra, grant="pmm"):
    return intake.main(["oauth", "google-ads", "--grant", grant, *extra])


def _never_leaked(home, captured, google):
    verifier = google.token_calls[0]["body"]["code_verifier"] if google.token_calls else "no-verifier-sent"
    shown = captured.out + captured.err + _plain_files(home)
    for value in (REFRESH, ACCESS, CODE, CLIENT_SECRET, verifier):
        for form in (value, urllib.parse.quote_plus(value), urllib.parse.quote(value, safe="")):
            assert form not in shown, f"{value[:12]}... leaked"


# --- the happy path ------------------------------------------------------------------------------

def test_consent_puts_the_refresh_token_on_the_ring_with_a_receipt_only(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch)
    assert _oauth() == 0
    google.join()
    captured = capsys.readouterr()
    home = ring_with_client

    # The consent page: Google's, with state, PKCE S256, offline access and forced consent.
    [url] = google.consent_urls
    parts = urllib.parse.urlsplit(url)
    q = dict(urllib.parse.parse_qsl(parts.query))
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "accounts.google.com", "/o/oauth2/v2/auth")
    assert q["client_id"] == CLIENT_ID and q["response_type"] == "code" and q["scope"] == ADS_SCOPE
    assert q["access_type"] == "offline" and q["prompt"] == "consent"
    assert q["code_challenge_method"] == "S256" and len(q["state"]) >= 32
    redirect = urllib.parse.urlsplit(q["redirect_uri"])
    assert redirect.hostname == "127.0.0.1" and redirect.port and redirect.path == "/"
    assert CLIENT_SECRET not in url

    # The one answer, and the exchange: the declared token endpoint, the same redirect_uri.
    assert google.browser_saw[0][0] == 200 and CODE not in google.browser_saw[0][1]
    [call] = google.token_calls
    assert call["url"] == "https://oauth2.googleapis.com/token" and call["method"] == "POST"
    assert call["body"]["grant_type"] == "authorization_code"
    assert call["body"]["redirect_uri"] == q["redirect_uri"]
    assert call["body"]["client_id"] == CLIENT_ID and call["body"]["client_secret"] == CLIENT_SECRET
    assert _s256(call["body"]["code_verifier"]) == q["code_challenge"]

    # On the ring: encrypted, bound, granted, ledgered; the receipt names, never shows.
    assert _secret() == REFRESH
    entry = _manifest_entry(home)
    assert entry["service"] == "google-oauth" and entry["hosts"] == ["oauth2.googleapis.com"]
    assert entry["via"] == "oauth-loopback" and "expires" not in entry and "custom" not in entry
    perms = json.loads((_ring(home) / "permissions.json").read_text(encoding="utf-8"))
    assert "cf-gads-refresh-token" in perms["pmm"]
    last = _ledger(home)[-1]
    assert {k: last[k] for k in ("status", "secret", "service", "via", "grant")} == {
        "status": "added", "secret": "cf-gads-refresh-token", "service": "google-oauth",
        "via": "oauth-loopback", "grant": "pmm"}
    assert "added 'cf-gads-refresh-token'" in captured.out and "granted" in captured.out
    assert "Open this address" not in captured.out  # the browser opened, so no URL is printed
    _never_leaked(home, captured, google)


def test_the_request_line_is_never_logged(ring_with_client, monkeypatch, capsys):
    """BaseHTTPRequestHandler logs each request line, code and state included, to stderr."""
    google = _google(monkeypatch)
    assert _oauth() == 0
    google.join()
    err = capsys.readouterr().err
    assert "GET /" not in err
    assert CODE not in err and urllib.parse.quote_plus(CODE) not in err


def test_testing_records_a_seven_day_expiry(ring_with_client, monkeypatch, capsys):
    _google(monkeypatch)
    assert _oauth("--testing") == 0
    expected = (datetime.datetime.now() + datetime.timedelta(days=7)).date().isoformat()
    assert _manifest_entry(ring_with_client)["expires"] == expected
    assert _ledger(ring_with_client)[-1]["expires"] == expected
    assert f"expires {expected}" in capsys.readouterr().out


def test_googles_refresh_token_lifetime_is_recorded_and_the_earlier_one_wins(ring_with_client, monkeypatch):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    three_days = 3 * 24 * 3600
    payload = {"access_token": ACCESS, "refresh_token": REFRESH, "scope": ADS_SCOPE,
               "refresh_token_expires_in": three_days}
    _google(monkeypatch, token_payload=payload)
    assert _oauth() == 0
    by_google = (datetime.datetime.now() + datetime.timedelta(seconds=three_days)).date().isoformat()
    assert _manifest_entry(ring_with_client)["expires"] == by_google
    _google(monkeypatch, token_payload=payload)
    assert _oauth("--testing") == 0  # 3 days from Google beats --testing's 7
    assert _manifest_entry(ring_with_client)["expires"] == by_google


def test_every_run_replaces_the_refresh_token_and_drops_a_stale_expiry(ring_with_client, monkeypatch):
    monkeypatch.setattr(intake, "_gate_a_replace", lambda *a, **k: None)  # a person at a terminal types the key's name
    monkeypatch.setattr(intake, "_ask_typed", lambda *a, **k: None)  # and the typed answer the other commands ask for
    _google(monkeypatch)
    assert _oauth("--testing") == 0
    newer = "1//0dummyNEWERrefreshTOKEN-S71-qrstuvwx"
    _google(monkeypatch, token_payload={"access_token": ACCESS, "refresh_token": newer, "scope": ADS_SCOPE})
    assert _oauth() == 0  # no --replace needed
    assert _secret() == newer
    assert "expires" not in _manifest_entry(ring_with_client)
    assert [e["status"] for e in _ledger(ring_with_client) if e["secret"] == "cf-gads-refresh-token"] == [
        "added", "replaced"]


# --- the listener answers one request, on loopback, from this run ------------------------------

def _refused(home, google, capsys, expect: str):
    google.join()
    captured = capsys.readouterr()
    assert expect in captured.err, captured.err
    assert google.token_calls == [], "the code must not be exchanged"
    assert _secret() is None, "nothing may be stored"
    _never_leaked(home, captured, google)


def test_an_answer_without_this_runs_state_is_refused(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch, requests=[("redirect", {"state": "not-this-runs-state"})])
    assert _oauth() == 1
    _refused(ring_with_client, google, capsys, "did not carry this run's state")
    assert google.browser_saw[0][0] == 400


def test_an_answer_with_no_state_is_refused(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch, requests=[("redirect", {"state": None})])
    assert _oauth() == 1
    _refused(ring_with_client, google, capsys, "did not carry this run's state")


def test_exactly_one_request_is_answered(ring_with_client, monkeypatch, capsys):
    """The first request that arrives is the only one read: a wrong one ends the run, and the
    real redirect behind it is never answered."""
    google = _google(monkeypatch, requests=[("/favicon.ico", {}), ("redirect", {})])
    assert _oauth() == 1
    _refused(ring_with_client, google, capsys, "came to the wrong path")
    assert google.browser_saw[0][0] == 404
    assert len(google.browser_saw) == 2 and google.browser_saw[1][0] == "no answer"


def test_a_connection_that_sends_nothing_is_not_the_answer(ring_with_client, monkeypatch):
    google = _google(monkeypatch, requests=[("silent", {}), ("redirect", {})])
    assert _oauth() == 0
    google.join()
    assert _secret() == REFRESH


def test_an_answer_naming_another_host_is_refused(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch, host_header="evil.example")
    assert _oauth() == 1
    _refused(ring_with_client, google, capsys, "named another host")


def test_a_repeated_parameter_is_refused(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch, requests=[("redirect", {})])

    def browse_twice_coded(target, q):
        conn = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
        try:
            conn.request("GET", "/?" + urllib.parse.urlencode(
                [("state", q["state"]), ("code", "4/0Aother"), ("code", CODE)]))
            resp = conn.getresponse()
            google.browser_saw.append((resp.status, resp.read().decode()))
        finally:
            conn.close()
    google._browse = browse_twice_coded
    assert _oauth() == 1
    _refused(ring_with_client, google, capsys, "repeated a parameter")


def test_google_saying_no_is_reported_by_its_error_code_only(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch, requests=[("redirect", {"code": None, "error": "access_denied"})])
    assert _oauth() == 1
    _refused(ring_with_client, google, capsys, "Google answered 'access_denied'")


def test_no_answer_in_time_ends_the_run(ring_with_client, monkeypatch):
    provider = oauth.Provider(name="google-ads", auth_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
                              token_endpoint="https://oauth2.googleapis.com/token",
                              token_host="oauth2.googleapis.com", scope=ADS_SCOPE)
    listeners = []

    class Recorded(oauth._Listener):
        def __init__(self, state):
            super().__init__(state)
            listeners.append(self)

    monkeypatch.setattr(oauth, "_Listener", Recorded)
    started = time.monotonic()
    with pytest.raises(oauth.FlowError, match="no answer came back"):
        oauth.run(provider, CLIENT_ID, CLIENT_SECRET, timeout=1, present=lambda url, port: None)
    assert time.monotonic() - started < 15
    # The listener is closed afterwards. (Probing its port instead is racy: a freed ephemeral
    # port can be reused, or a client socket can connect to itself on it.)
    [listener] = listeners
    assert listener.socket.fileno() == -1


def test_the_listener_binds_loopback_and_holds_its_port_exclusively():
    listener = oauth._Listener("state-for-this-test")
    try:
        assert listener.server_address[0] == "127.0.0.1" and listener.port > 0
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            # Recent Windows already refuses a same-user SO_REUSEADDR bind on a listening
            # port, so the thief below fails either way there; the option itself must be set.
            assert listener.socket.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE) != 0
        thief = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            thief.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with pytest.raises(OSError):
                thief.bind(("127.0.0.1", listener.port))
        finally:
            thief.close()
    finally:
        listener.server_close()


@pytest.mark.parametrize("timeout", ["5", "29", "1801"])
def test_the_timeout_is_bounded(ring_with_client, monkeypatch, timeout, capsys):
    google = _google(monkeypatch)
    assert _oauth("--timeout", timeout) == 1
    assert "--timeout" in capsys.readouterr().err and google.consent_urls == []


# --- the exchange ------------------------------------------------------------------------------

def test_a_refused_exchange_stores_nothing(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch, token_status=400, token_payload={"error": "invalid_grant"})
    assert _oauth() == 1
    google.join()
    captured = capsys.readouterr()
    assert "Google refused the exchange (invalid_grant)" in captured.err
    assert _secret() is None
    _never_leaked(ring_with_client, captured, google)


@pytest.mark.parametrize("payload,expect", [
    ({"access_token": ACCESS, "scope": ADS_SCOPE}, "returned no refresh token"),
    ({"access_token": ACCESS, "refresh_token": REFRESH, "scope": "openid email"}, "did not include"),
    ({"access_token": ACCESS, "refresh_token": "short", "scope": ADS_SCOPE}, "usable refresh token"),
    ({"access_token": ACCESS, "refresh_token": "has a space in it", "scope": ADS_SCOPE}, "usable refresh token"),
], ids=["no-refresh-token", "no-ads-scope", "too-short", "not-one-token"])
def test_an_unusable_answer_stores_nothing(ring_with_client, monkeypatch, capsys, payload, expect):
    google = _google(monkeypatch, token_payload=payload)
    assert _oauth() == 1
    google.join()
    captured = capsys.readouterr()
    assert expect in captured.err
    assert _secret() is None
    assert ACCESS not in captured.out + captured.err


def test_a_redirect_from_the_token_endpoint_is_not_followed(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch, token_status=302)
    assert _oauth() == 1
    assert "redirect, which was not followed" in capsys.readouterr().err
    assert _secret() is None and len(google.token_calls) == 1


def test_the_client_secret_goes_only_to_the_declared_token_host(ring_with_client, monkeypatch, capsys):
    """If the endpoint and the declaration ever disagree, nothing is sent."""
    gads = intake._google_ads()
    monkeypatch.setattr(gads, "TOKEN_ENDPOINT", "https://token.evil.example/token")
    google = _google(monkeypatch)
    assert _oauth() == 1
    google.join()
    assert "the one host the client secret is declared for" in capsys.readouterr().err
    assert google.token_calls == []
    assert _secret() is None


# --- what has to be in place first ------------------------------------------------------------

def test_no_client_on_the_ring_is_refused_before_any_browser(home, monkeypatch, capsys):
    google = _google(monkeypatch)
    assert _oauth() == 1
    err = capsys.readouterr().err
    assert "'cf-gads-oauth-client' is not on the KeyRing yet" in err and "keyring add" in err
    assert google.consent_urls == []


def test_a_web_client_on_the_ring_is_refused_before_any_browser(home, monkeypatch, capsys):
    crypto = importlib.import_module("cfkr_crypto")
    ring = _ring(home)
    ring.mkdir(parents=True)
    web = json.dumps({"web": {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}})
    (ring / ".secrets.json").write_text(crypto.encrypt_store({"cf-gads-oauth-client": web}), encoding="utf-8")
    google = _google(monkeypatch)
    assert _oauth() == 1
    err = capsys.readouterr().err
    assert "needs a Desktop app client" in err and CLIENT_SECRET not in err
    assert google.consent_urls == []


@pytest.mark.parametrize("grant", ["default", "admin", "_default", "*"])
def test_the_grant_goes_only_to_a_named_caller(ring_with_client, monkeypatch, grant, capsys):
    google = _google(monkeypatch)
    assert _oauth(grant=grant) == 1
    assert google.consent_urls == []


def test_no_terminal_no_consent(ring_with_client, monkeypatch, capsys):
    google = FakeGoogle()
    monkeypatch.setattr(oauth, "open_browser", google.open_browser)
    monkeypatch.setattr(oauth, "safe_urlopen", google.safe_urlopen)  # never Google, even if this fails
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert _oauth() == 1
    assert "needs a person at a real terminal" in capsys.readouterr().err
    google.join()
    assert google.consent_urls == [] and google.token_calls == []


def test_a_broken_manifest_is_found_before_the_consent_not_after(ring_with_client, monkeypatch, capsys):
    (_ring(ring_with_client) / "secret_manifest.json").write_text(
        json.dumps({"secrets": "neither a map nor a list"}), encoding="utf-8")
    google = _google(monkeypatch)
    assert _oauth() == 1
    assert "neither a map nor a list" in capsys.readouterr().err
    assert google.consent_urls == []


def test_a_key_added_during_the_consent_survives_it(ring_with_client, monkeypatch, tmp_path, capsys):
    """The ring is read again right before the write, so the minutes the consent takes
    cannot roll back a key added meanwhile."""
    google = _google(monkeypatch)
    meanwhile = tmp_path / "meanwhile.txt"
    meanwhile.write_text("meanwhile-dummy-value-S71", encoding="utf-8")
    browse = google.open_browser

    def open_and_add(url):
        assert intake.main(["add", "k-meanwhile", "--from-file", str(meanwhile), "--grant", "ops"]) == 0
        return browse(url)

    monkeypatch.setattr(oauth, "open_browser", open_and_add)
    assert _oauth() == 0
    google.join()
    assert _secret("k-meanwhile") == "meanwhile-dummy-value-S71"
    assert _secret() == REFRESH


def test_googles_error_text_is_shown_only_when_it_is_an_error_code(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch, requests=[("redirect", {"code": None, "error": "<b>evil</b> text"})])
    assert _oauth() == 1
    google.join()
    err = capsys.readouterr().err
    assert "Google answered 'an error'" in err and "evil" not in err


def test_the_token_endpoints_error_text_is_shown_only_when_it_is_an_error_code(ring_with_client, monkeypatch, capsys):
    google = _google(monkeypatch, token_status=400, token_payload={"error": "bad thing\nsecond line"})
    assert _oauth() == 1
    google.join()
    err = capsys.readouterr().err
    assert "Google refused the exchange (HTTP 400)" in err and "bad thing" not in err


def test_the_listener_only_serves_loopback_clients():
    listener = oauth._Listener("state-for-this-test")
    try:
        assert listener.verify_request(None, ("127.0.0.1", 50000)) is True
        assert listener.verify_request(None, ("10.0.0.5", 50000)) is False
        assert listener.verify_request(None, ("192.168.1.20", 50000)) is False
    finally:
        listener.server_close()


# --- showing the consent page ----------------------------------------------------------------

def test_the_address_is_printed_only_when_no_browser_opens(monkeypatch, capsys):
    url = "https://accounts.google.com/o/oauth2/v2/auth?client_id=x&state=s"
    opened = []
    monkeypatch.setattr(oauth, "open_browser", lambda u: opened.append(u) or True)
    intake._present_consent(False)(url, 50123)
    out = capsys.readouterr().out
    assert opened == [url] and url not in out and "127.0.0.1:50123" in out

    monkeypatch.setattr(oauth, "open_browser", lambda u: False)
    intake._present_consent(False)(url, 50123)
    assert url in capsys.readouterr().out

    opened.clear()
    monkeypatch.setattr(oauth, "open_browser", lambda u: opened.append(u) or True)
    intake._present_consent(True)(url, 50123)
    assert url in capsys.readouterr().out and opened == []


# --- through the gateway entrypoint ---------------------------------------------------------

def test_coreforged_mcp_keyring_oauth_delegates_to_intake(ring_with_client, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("_s71_cli", SRC / "coreforged_mcp" / "cfmcp_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    welcome = types.ModuleType("coreforged_mcp.cfmcp_welcome")
    welcome.show_welcome = lambda quiet=False: False
    monkeypatch.setitem(sys.modules, "coreforged_mcp.cfmcp_welcome", welcome)
    google = _google(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "keyring", "oauth", "google-ads",
                                      "--grant", "pmm", "--testing"])
    cli.main()
    google.join()
    captured = capsys.readouterr()
    assert "added 'cf-gads-refresh-token'" in captured.out
    assert _secret() == REFRESH
    _never_leaked(ring_with_client, captured, google)

    monkeypatch.setattr(sys, "argv", ["coreforged-mcp", "--quiet", "keyring", "oauth", "google-ads",
                                      "--grant", "pmm", "--timeout", "5"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
