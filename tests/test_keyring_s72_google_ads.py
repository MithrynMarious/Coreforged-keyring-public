"""Google Ads requests through the KeyRing: a minted bearer and the ring's IDs (KEYRING-220 S-72).

keyring_authenticated_request(service="google-ads", secret_name="cf-gads-refresh-token", ...)
mints a short-lived bearer at oauth2.googleapis.com from the refresh token and the Desktop OAuth
client, and sends only that bearer to googleads.googleapis.com. It sends only the three
read-only requests in ADS_READ_ONLY, and refuses any other (every ':mutate' among them) before
a grant is read. It fills {customer_id} and {login_customer_id} from the ring after a 10-digit
re-check, and adds login-customer-id when that ID is on the ring and granted. The access token
stays in memory, and the ledger gets the endpoint as the caller wrote it. No developer-token
header is ever sent.

Nothing here contacts Google. FakeGoogle stands in for both hosts at the two seams the KeyRing
sends through: oauth_loopback.safe_urlopen for the token endpoint (as in the S-71 tests) and the
server's safe_urlopen for the Ads host (as in test_keyring_r4.py). The real opener and the
http.client connections are replaced by ones that fail the test, so nothing that slips past
the seams can reach a network. Every test runs under a scratch HOME with a real encrypted ring,
and every value is an obvious marker.
"""
import hashlib
import http.client
import importlib
import importlib.util
import io
import json
import logging
import sys
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "src" / "coreforged_mcp" / "plugins" / "keyring"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import cfkr_safe_http as safe_http  # noqa: E402

REFRESH_NAME = "cf-gads-refresh-token"
CLIENT_NAME = "cf-gads-oauth-client"
CUSTOMER_NAME = "cf-gads-customer-id"
LOGIN_NAME = "cf-gads-login-customer-id"
DEV_NAME = "cf-gads-developer-token"  # retired; a ring set up before 2026-09-09 may still hold it
NAMES = [REFRESH_NAME, CLIENT_NAME, CUSTOMER_NAME, LOGIN_NAME]

ADS_SCOPE = "https://www.googleapis.com/auth/adwords"
REFRESH = "1//0s72REFRESHmarker-abcdefghijklmnopqrstuvwx"
CLIENT_ID = "123456789012-s72markerclient.apps.googleusercontent.com"
CLIENT_SECRET = "GOCSPX-s72CLIENTsecretMARKER"
CLIENT_JSON = json.dumps({"installed": {
    "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": ["http://localhost"]}})
CUSTOMER = "5551237272"
LOGIN = "5559997272"
DEV_TOKEN = "s72DEVELOPERtokenMARKER"
STORE = {REFRESH_NAME: REFRESH, CLIENT_NAME: CLIENT_JSON, CUSTOMER_NAME: CUSTOMER, LOGIN_NAME: LOGIN,
         DEV_NAME: DEV_TOKEN}
MANIFEST = {  # as intake writes them: each declared name bound to its one host
    REFRESH_NAME: {"service": "google-oauth", "hosts": ["oauth2.googleapis.com"]},
    CLIENT_NAME: {"service": "google-oauth", "hosts": ["oauth2.googleapis.com"]},
    CUSTOMER_NAME: {"service": "google-ads", "hosts": ["googleads.googleapis.com"]},
    LOGIN_NAME: {"service": "google-ads", "hosts": ["googleads.googleapis.com"]},
}

LIST = "v25/customers:listAccessibleCustomers"
SEARCH = "v25/customers/{customer_id}/googleAds:search"
MANAGER = "v25/customers/{login_customer_id}/googleAds:search"
QUERY = {"query": "SELECT customer.id, customer.test_account FROM customer"}
LEDGER = "checkout_ledger.jsonl"


def access(n: int) -> str:
    """The access token FakeGoogle mints the n-th time."""
    return f"ya29.s72ACCESSmarker-{n:02d}-zyxwvutsrq"


def _forms(value: str) -> set[str]:
    return {value, urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value), json.dumps(value)[1:-1]}


def _assert_no_value(text: str, values) -> None:
    for value in values:
        for form in _forms(value):
            assert form not in text, f"a value leaked: {value[:12]}..."


# --- Google, in this process -----------------------------------------------------------------

class _Resp:
    def __init__(self, status, body=b"", headers=None):
        self.status = status
        self._body = body
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self._body


def _http_error(url, status, body):
    body = body.encode("utf-8") if isinstance(body, str) else body
    return urllib.error.HTTPError(url, status, "x", {}, io.BytesIO(body))


# The KeyRing's lookups for the approval list (082700b), by how each query starts: the names Google gives a
# batch's places and languages, and the account's currency.
LOOKUPS = (("SELECT geo_target_constant.", "places"), ("SELECT language_constant.", "languages"),
           ("SELECT customer.currency_code FROM customer", "currency"))


class FakeGoogle:
    """The token endpoint and the Ads host. Each records what it was sent and answers from a
    script, one answer per request, repeating the last. An answer may be a callable that is
    handed the request's record, so a hostile answer can echo what it received. The KeyRing's
    lookups for the approval list (LOOKUPS) have their own scripts in lookup_answers, apart from
    the Ads script, and are recorded as "lookups". By default Google names nothing, so a list
    reads as it did before the lookups."""

    LOOP_CAP = 8  # past this many requests to one host, the test has found a loop

    def __init__(self):
        self.calls = []  # ("token" | "ads" | "lookups" | "other", record), in order
        self.token_answers = [("ok", 3599)]
        self.ads_answers = [(200, {"results": []})]
        self.lookup_answers = {lookup: [(200, {"results": []})] for _, lookup in LOOKUPS}
        self.minted = []

    def of(self, kind):
        return [record for k, record in self.calls if k == kind]

    @staticmethod
    def _next(answers):
        return answers.pop(0) if len(answers) > 1 else answers[0]

    def safe_urlopen(self, req, timeout=30):
        host = urllib.parse.urlsplit(req.full_url).hostname
        record = {"url": req.full_url, "method": req.get_method(), "data": req.data,
                  "headers": {k.lower(): v for k, v in req.header_items()}}
        kind = {"oauth2.googleapis.com": "token", "googleads.googleapis.com": "ads"}.get(host, "other")
        lookup = self._lookup(record) if kind == "ads" else None
        if lookup is not None:
            kind, record["lookup"] = "lookups", lookup
        self.calls.append((kind, record))
        if kind == "other":
            raise AssertionError(f"a request went to {host}")
        if len(self.of(kind)) > self.LOOP_CAP:
            raise AssertionError(f"the {kind} host was called in a loop")
        if kind == "lookups":
            return self._ads(req, record, self.lookup_answers[lookup])
        return self._token(req, record) if kind == "token" else self._ads(req, record)

    @staticmethod
    def _lookup(record):
        """Which of the KeyRing's lookups a request is, or None."""
        if not record["url"].endswith("googleAds:search"):
            return None
        try:
            sent = json.loads(record["data"] or b"")
        except ValueError:
            return None
        query = sent.get("query") if isinstance(sent, dict) else None
        return next((lookup for start, lookup in LOOKUPS if isinstance(query, str) and query.startswith(start)),
                    None)

    def _token(self, req, record):
        answer = self._next(self.token_answers)
        if answer[0] == "ok":
            self.minted.append(access(len(self.minted) + 1))
            payload = {"access_token": self.minted[-1], "token_type": "Bearer", "scope": ADS_SCOPE}
            if answer[1] is not None:
                payload["expires_in"] = answer[1]
            return _Resp(200, json.dumps(payload).encode("utf-8"))
        if answer[0] == "error":
            raise _http_error(req.full_url, answer[1], answer[2])
        if answer[0] == "raise":
            raise answer[1]
        if answer[0] == "redirect":
            return _Resp(answer[1], b"", {"Location": "https://evil.example/token"})
        return _Resp(200, answer[1].encode("utf-8"))  # ("raw", body)

    def _ads(self, req, record, answers=None):
        status, payload = self._next(self.ads_answers if answers is None else answers)
        if status == "raise":
            raise payload
        payload = payload(record) if callable(payload) else payload
        if 300 <= status < 400:
            return _Resp(status, b"", {"Location": payload})
        if status >= 400:
            raise _http_error(req.full_url, status, payload)
        return _Resp(status, json.dumps(payload).encode("utf-8"))


class _NoNetwork:
    def open(self, req, timeout=None):
        raise AssertionError("a request reached the real opener")


def _no_connection(self, *a, **k):
    raise AssertionError("a connection was opened")


# --- the ring --------------------------------------------------------------------------------

class Ring:
    def __init__(self, home: Path):
        self.home = home
        self.dir = home / ".coreforged" / "keyring"
        self.dir.mkdir(parents=True)

    def write(self, store=None, grants=None, manifest=None):
        """Replace the store, the caller's grants and the manifest. The server reads all
        three on every call."""
        if store is not None:
            crypto = importlib.import_module("cfkr_crypto")
            (self.dir / ".secrets.json").write_text(crypto.encrypt_store(store), encoding="utf-8")
        if grants is not None:
            (self.dir / "permissions.json").write_text(
                json.dumps({"pmm": grants, "_default": []}), encoding="utf-8")
        if manifest is not None:
            (self.dir / "secret_manifest.json").write_text(
                json.dumps({"secrets": manifest}), encoding="utf-8")

    def ledger(self) -> list[dict]:
        p = self.dir / LEDGER
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []

    def ledger_text(self) -> str:
        p = self.dir / LEDGER
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def plain_files(self) -> str:
        """Every file in the ring except the encrypted store and its key."""
        return "".join(p.read_text(encoding="utf-8", errors="replace") for p in self.dir.rglob("*")
                       if p.is_file() and p.name not in (".secrets.json", ".master_key"))


def _snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}


@pytest.fixture
def ring(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for var in ("KEYRING_DEFAULT_CALLER", "KEYRING_SECRET_STORE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("COREFORGED_CALLER", "pmm")
    r = Ring(home)
    r.write(store=dict(STORE), grants=[*NAMES, DEV_NAME], manifest=dict(MANIFEST))
    return r


@pytest.fixture
def google(monkeypatch):
    g = FakeGoogle()
    monkeypatch.setattr(safe_http, "_opener", _NoNetwork())
    monkeypatch.setattr(http.client.HTTPConnection, "connect", _no_connection)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", _no_connection)
    return g


@pytest.fixture
def srv(ring, google, monkeypatch):
    """The server, loaded after the ring exists so its paths are the ring's, with both seams
    on FakeGoogle and a clock the test moves."""
    spec = importlib.util.spec_from_file_location("_kr_s72_srv", PLUGIN / "cfkr_server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    assert Path(server.LEDGER_PATH).parent == ring.dir
    monkeypatch.setattr(server, "safe_urlopen", google.safe_urlopen)
    monkeypatch.setattr(server.oauth_loopback, "safe_urlopen", google.safe_urlopen)
    clock = [1000.0]
    monkeypatch.setattr(server, "_clock", lambda: clock[0])
    server._test_clock = clock
    return server


def _ads(srv, method="POST", endpoint=SEARCH, body=..., **kw):
    if body is ...:
        body = dict(QUERY) if method == "POST" else None
    return srv.keyring_authenticated_request(
        service="google-ads", secret_name=REFRESH_NAME, method=method, endpoint=endpoint,
        body=body, purpose="s72 test", **kw)


def _denials(ring) -> list[dict]:
    return [e for e in ring.ledger() if e.get("status") == "denied"]


# --- the token request -----------------------------------------------------------------------

def test_the_token_request_is_a_form_to_the_declared_endpoint(srv, google, ring):
    r = _ads(srv, "GET", LIST)
    assert r == {"status": 200, "data": {"results": []}}
    [token] = google.of("token")
    assert token["url"] == "https://oauth2.googleapis.com/token"  # the declared host, no query
    assert token["method"] == "POST"
    assert urllib.parse.parse_qs(token["data"].decode("ascii"), strict_parsing=True) == {
        "grant_type": ["refresh_token"], "refresh_token": [REFRESH],
        "client_id": [CLIENT_ID], "client_secret": [CLIENT_SECRET]}
    assert token["headers"] == {"content-type": "application/x-www-form-urlencoded",
                                "accept": "application/json"}
    _assert_no_value(token["url"], [REFRESH, CLIENT_SECRET, CLIENT_ID])
    # The token request comes before the Ads request, and is the only one to the token host.
    assert [kind for kind, _ in google.calls] == ["token", "ads"]


def test_a_redirect_from_the_token_endpoint_is_not_followed(srv, google, ring):
    google.token_answers = [("redirect", 302)]
    r = _ads(srv)
    assert r["oauth_error"] == "HTTP 302" and "redirect" in r["error"]
    assert len(google.of("token")) == 1 and google.of("ads") == [] and google.of("other") == []


def test_the_token_endpoint_must_be_the_declared_host(srv, google, ring, monkeypatch):
    gads = srv.declarations.google_ads()
    for endpoint in ("https://token.evil.example/token", "http://oauth2.googleapis.com/token"):
        monkeypatch.setattr(gads, "TOKEN_ENDPOINT", endpoint)
        r = _ads(srv)
        assert r["oauth_error"] == "undeclared_token_host"
        assert "the one host the client secret is declared for" in r["error"]
    assert google.calls == []


# --- the Ads request -------------------------------------------------------------------------

def test_only_the_minted_bearer_reaches_the_ads_host(srv, google, ring):
    r = _ads(srv, "POST", SEARCH)
    assert r == {"status": 200, "data": {"results": []}}
    [ads] = google.of("ads")
    assert ads["url"] == f"https://googleads.googleapis.com/v25/customers/{CUSTOMER}/googleAds:search"
    assert ads["method"] == "POST"
    assert ads["headers"] == {"authorization": f"Bearer {access(1)}", "content-type": "application/json",
                              "login-customer-id": LOGIN}
    assert json.loads(ads["data"]) == QUERY
    sent = ads["url"] + json.dumps(ads["headers"]) + ads["data"].decode("utf-8")
    _assert_no_value(sent, [REFRESH, CLIENT_SECRET, CLIENT_ID, CLIENT_JSON, DEV_TOKEN])


def test_a_get_carries_no_body_and_no_content_type(srv, google, ring):
    assert _ads(srv, "GET", LIST)["status"] == 200
    [ads] = google.of("ads")
    assert ads["url"] == "https://googleads.googleapis.com/v25/customers:listAccessibleCustomers"
    assert ads["method"] == "GET" and ads["data"] is None
    assert ads["headers"] == {"authorization": f"Bearer {access(1)}", "login-customer-id": LOGIN}


@pytest.mark.parametrize("method,endpoint", [("GET", LIST), ("POST", SEARCH), ("POST", MANAGER)])
def test_no_header_name_contains_developer(srv, google, ring, method, endpoint):
    """Google retired the developer token on 2026-09-09. A ring that still holds one, granted,
    never sends it."""
    assert _ads(srv, method, endpoint)["status"] == 200
    for ads in google.of("ads"):
        assert not any("developer" in name for name in ads["headers"])
    for _kind, record in google.calls:
        sent = record["url"] + json.dumps(record["headers"]) + (record["data"] or b"").decode("utf-8")
        _assert_no_value(sent, [DEV_TOKEN])


@pytest.mark.parametrize("on_ring,granted,sent", [
    (True, True, True), (True, False, False), (False, True, False), (False, False, False)])
def test_login_customer_id_goes_only_when_on_the_ring_and_granted(srv, google, ring, on_ring, granted, sent):
    store = {k: v for k, v in STORE.items() if on_ring or k != LOGIN_NAME}
    grants = [n for n in NAMES if granted or n != LOGIN_NAME]
    ring.write(store=store, grants=grants)
    assert _ads(srv, "POST", SEARCH)["status"] == 200
    [ads] = google.of("ads")
    assert ("login-customer-id" in ads["headers"]) is sent
    if sent:
        assert ads["headers"]["login-customer-id"] == LOGIN


def test_query_parameters_go_in_params(srv, google, ring):
    assert _ads(srv, "GET", LIST, params={"pageSize": "10"})["status"] == 200
    assert google.of("ads")[0]["url"].endswith("v25/customers:listAccessibleCustomers?pageSize=10")


@pytest.fixture
def reads(srv, monkeypatch):
    """Every grant check and secret read the server makes, in order."""
    seen = []
    check, get = srv._check_permission, srv._get_secret
    monkeypatch.setattr(srv, "_check_permission",
                        lambda caller, name: seen.append(("grant", name)) or check(caller, name))
    monkeypatch.setattr(srv, "_get_secret", lambda name: seen.append(("secret", name)) or get(name))
    return seen


def test_the_keyring_refuses_ads_requests_outside_its_read_only_list(srv, google, ring, reads):
    """Replaces test_the_keyring_does_not_choose_which_ads_endpoints_are_called, which pinned the
    pass-through. An agent can call the KeyRing's tool directly, so the KeyRing, not the plugin,
    keeps a Google Ads request read-only (S-72 C1, reversed for 1.2.0)."""
    r = _ads(srv, "POST", "v25/customers/{customer_id}/campaigns:mutate", body={"operations": []})
    assert "(':mutate')" in r["error"] and "read-only" in r["error"]
    assert google.calls == [] and reads == []
    assert _denials(ring)[-1]["reason"] == "read_only"


def test_the_read_only_list_is_exactly_three_requests(srv):
    """The same three shapes the plugin's own allowlist names (pmm_ads.check_allowlist)."""
    gads = srv.declarations.google_ads()
    assert isinstance(gads.ADS_READ_ONLY, frozenset)
    assert gads.ADS_READ_ONLY == {
        ("GET", "customers:listAccessibleCustomers"),
        ("POST", "customers/{customer_id}/googleAds:search"),
        ("POST", "customers/{login_customer_id}/googleAds:search")}
    assert all(gads.ADS_VERSION.fullmatch(v) for v in ("v25", "v1", "v100"))
    assert not any(gads.ADS_VERSION.fullmatch(v) for v in ("v25.1", "25", "v", "V25", "v25 ", "v٢٥"))


@pytest.mark.parametrize("version", ["v25", "v26", "v1000"])
@pytest.mark.parametrize("method,template,sent", [
    ("GET", "<v>/customers:listAccessibleCustomers", "<v>/customers:listAccessibleCustomers"),
    ("POST", "<v>/customers/{customer_id}/googleAds:search", f"<v>/customers/{CUSTOMER}/googleAds:search"),
    ("POST", "<v>/customers/{login_customer_id}/googleAds:search", f"<v>/customers/{LOGIN}/googleAds:search"),
], ids=["list", "search", "manager-search"])
def test_each_read_only_request_is_sent(srv, google, ring, version, method, template, sent):
    assert _ads(srv, method, template.replace("<v>", version))["status"] == 200
    assert google.of("ads")[0]["url"] == "https://googleads.googleapis.com/" + sent.replace("<v>", version)


@pytest.mark.parametrize("method,endpoint,why", [
    ("POST", "v25/customers/{customer_id}/campaignBudgets:mutate", "(':mutate')"),
    ("POST", "v25/customers/{customer_id}:mutate", "(':mutate')"),
    ("POST", "v25/customers/{login_customer_id}/customerClientLinks:mutate", "(':mutate')"),
    ("POST", "v25/customers/{customer_id}/campaignBudgets:Mutate", "(':mutate')"),
    ("GET", "v25/customers/{customer_id}/campaigns:mutate", "(':mutate')"),
    ("PUT", "v25/customers/{customer_id}/campaigns:mutate", "(':mutate')"),
    ("POST", "v25/customers/{customer_id}:uploadClickConversions", "is not one of the requests"),
    ("POST", "v25/customers/{customer_id}/offlineUserDataJobs:create", "is not one of the requests"),
    ("POST", "v25/customers/{customer_id}/googleAds:searchStream", "is not one of the requests"),
    ("POST", "v25/customers/{customer_id}/googleAds:search/extra", "is not one of the requests"),
    ("GET", "v25/customers/{customer_id}/campaigns/123", "is not one of the requests"),
    ("GET", "v25/googleAdsFields/campaign.name", "is not one of the requests"),
    ("POST", "v25/customers:listAccessibleCustomers", "is not one of the requests"),
    ("GET", "v25/customers/{customer_id}/googleAds:search", "is not one of the requests"),
    ("POST", "v25/customers/1112223333/googleAds:search", "names a customer ID"),
    ("POST", "v25/customers/111-222-3333/googleAds:search", "names a customer ID"),
    ("GET", "v25.1/customers:listAccessibleCustomers", "is not one of the requests"),
    ("GET", "25/customers:listAccessibleCustomers", "is not one of the requests"),
    ("GET", "V25/customers:listAccessibleCustomers", "is not one of the requests"),
    ("GET", "customers:listAccessibleCustomers", "starts with a scheme"),
    ("GET", "v" + "9" * 2100 + "/customers:listAccessibleCustomers", "is longer than 2048 characters"),
], ids=["campaignBudgets-mutate", "customer-mutate", "manager-link-mutate",
        "mutate-any-case", "mutate-by-get", "mutate-by-put", "upload-conversions", "offline-job",
        "search-stream", "search-extra", "a-resource", "fields", "list-by-post", "search-by-get",
        "raw-id", "raw-id-dashes", "minor-version", "no-v", "capital-v", "no-version",
        "huge-version"])
def test_a_request_outside_the_read_only_list_is_refused_before_anything_is_read(
        srv, google, ring, reads, method, endpoint, why):
    """No grant read, no secret read, no mint, nothing sent."""
    r = _ads(srv, method, endpoint, body=dict(QUERY) if method == "POST" else None)
    assert why in r["error"], r["error"]
    assert "The KeyRing sends only these read-only Google Ads requests" in r["error"]
    assert google.calls == [] and google.of("token") == [] and reads == []
    assert _denials(ring)[-1]["reason"] in ("read_only", "bad_endpoint")


@pytest.mark.parametrize("method,endpoint,body,why", [
    ("PUT", LIST, {}, "a GET or a POST"), ("DELETE", LIST, None, "a GET or a POST"),
    ("", LIST, None, "a GET or a POST"), ("GET", LIST, {"query": "x"}, "a GET carries no body"),
    ("GET", LIST, {}, "a GET carries no body"), ("POST", SEARCH, ["not", "an", "object"], "a JSON object")])
def test_only_a_get_or_a_post_with_an_object_body(srv, google, ring, reads, method, endpoint, body, why):
    r = _ads(srv, method, endpoint, body=body)
    assert why in r["error"] and google.calls == [] and reads == []


# --- placeholders ----------------------------------------------------------------------------

@pytest.mark.parametrize("endpoint,path", [
    (SEARCH, f"v25/customers/{CUSTOMER}/googleAds:search"),
    (MANAGER, f"v25/customers/{LOGIN}/googleAds:search"),
])
def test_each_placeholder_is_filled_from_the_ring(srv, google, ring, endpoint, path):
    assert _ads(srv, "POST", endpoint)["status"] == 200
    assert google.of("ads")[0]["url"] == f"https://googleads.googleapis.com/{path}"


@pytest.mark.parametrize("endpoint", [
    "v25/customers/{x}/googleAds:search", "v25/customers/{customer_ID}/googleAds:search",
    "v25/customers/{customerid}/googleAds:search", "v25/customers/{customer_id/googleAds:search",
    "v25/customers/customer_id}/googleAds:search", "v25/customers/{{customer_id}}/googleAds:search",
    "v25/customers/{developer_token}/googleAds:search"])
def test_an_unknown_placeholder_is_refused(srv, google, ring, endpoint):
    r = _ads(srv, "POST", endpoint)
    assert "placeholder other than {customer_id} and {login_customer_id}" in r["error"]
    assert google.calls == []


@pytest.mark.parametrize("bad", ["123-456-7890", "12345", "123456789012", "12345abcde", " 5551237272",
                                 "5551237272\n", "５５５１２３７２７２",
                                 "555123727/"])
@pytest.mark.parametrize("name,endpoint", [(CUSTOMER_NAME, SEARCH), (LOGIN_NAME, MANAGER), (LOGIN_NAME, LIST)],
                         ids=["customer-in-path", "login-in-path", "login-in-header"])
def test_a_bad_ring_id_is_refused_before_anything_is_sent(srv, google, ring, bad, name, endpoint):
    ring.write(store={**STORE, name: bad})
    r = _ads(srv, "POST" if "googleAds" in endpoint else "GET", endpoint)
    assert r == {"error": f"'{name}' on the ring is not a 10-digit customer ID, so nothing was sent. "
                          f"Replace it in your own terminal: coreforged-mcp keyring add {name} --prompt "
                          f"--grant pmm --replace.", "errorCategory": "validation", "isRetryable": False}
    assert google.calls == []
    line = {k: v for k, v in _denials(ring)[-1].items() if k != "ts"}  # a timestamp may hold digits
    assert line["reason"] == "bad_customer_id" and line["secret"] == name
    assert bad.strip() not in json.dumps(r) + json.dumps(line)


@pytest.mark.parametrize("name,endpoint", [(CUSTOMER_NAME, SEARCH), (LOGIN_NAME, MANAGER)])
def test_a_placeholder_needs_its_own_grant(srv, google, ring, name, endpoint):
    ring.write(grants=[n for n in NAMES if n != name])
    r = _ads(srv, "POST", endpoint)
    assert r == {"error": f"Agent 'pmm' does not have permission to access '{name}'.", "errorCategory": "permission", "isRetryable": False}
    assert google.calls == []
    assert _denials(ring)[-1]["secret"] == name and _denials(ring)[-1]["reason"] == "permission_denied"


@pytest.mark.parametrize("name", [REFRESH_NAME, CLIENT_NAME])
def test_the_refresh_token_and_the_client_always_need_their_grants(srv, google, ring, name):
    ring.write(grants=[n for n in NAMES if n != name])
    r = _ads(srv, "GET", LIST)
    assert r == {"error": f"Agent 'pmm' does not have permission to access '{name}'.", "errorCategory": "permission", "isRetryable": False}
    assert google.calls == []


@pytest.mark.parametrize("name,endpoint", [(REFRESH_NAME, LIST), (CLIENT_NAME, LIST),
                                           (CUSTOMER_NAME, SEARCH), (LOGIN_NAME, MANAGER)])
def test_a_missing_secret_is_named_exactly(srv, google, ring, name, endpoint):
    ring.write(store={k: v for k, v in STORE.items() if k != name})
    r = _ads(srv, "POST" if "googleAds" in endpoint else "GET", endpoint)
    assert r == {"error": f"Secret '{name}' not found in store.", "errorCategory": "validation", "isRetryable": False}
    assert google.calls == []


def test_a_customer_id_the_call_does_not_use_need_not_be_granted_or_on_the_ring(srv, google, ring):
    ring.write(store={k: v for k, v in STORE.items() if k != CUSTOMER_NAME},
               grants=[REFRESH_NAME, CLIENT_NAME])
    assert _ads(srv, "GET", LIST)["status"] == 200


def test_an_unusable_refresh_token_or_client_on_the_ring_is_refused_unechoed(srv, google, ring):
    ring.write(store={**STORE, REFRESH_NAME: "has a space s72"})
    r = _ads(srv, "GET", LIST)
    assert "not a usable refresh token" in r["error"] and "coreforged-mcp keyring oauth google-ads" in r["error"]
    assert "has a space" not in r["error"]
    web = json.dumps({"web": {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}})
    ring.write(store={**STORE, CLIENT_NAME: web})
    r = _ads(srv, "GET", LIST)
    assert "not a Desktop app OAuth client's JSON" in r["error"]
    _assert_no_value(r["error"], [CLIENT_SECRET, CLIENT_ID])
    assert google.calls == []


# --- the endpoint ----------------------------------------------------------------------------

@pytest.mark.parametrize("endpoint,why", [
    ("https://evil.example/v25/customers:listAccessibleCustomers", "starts with a scheme"),
    ("http:evil.example", "starts with a scheme"),
    ("//evil.example/v25/customers:listAccessibleCustomers", "contains '//'"),
    ("v25//customers:listAccessibleCustomers", "contains '//'"),
    ("v25/customers/../../evil", "contains '..'"),
    ("v25/..", "contains '..'"),
    ("evil@googleads.googleapis.com/v25", "contains '@'"),
    ("v25\\customers/googleAds:search", "contains a backslash"),
    ("v25/customers:listAccessibleCustomers?pageSize=1", "contains '?'"),
    ("v25/customers:listAccessibleCustomers#evil", "contains '#'"),
    ("v25/%2e%2e/evil", "contains '%'"),
    ("v25/customers list", "whitespace or control characters"),
    ("v25/customers\t", "whitespace or control characters"),
    ("v25/customers\r\nX-Evil: 1", "whitespace or control characters"),
    ("v25/customers\x00", "whitespace or control characters"),
    ("v25/customers ", "whitespace or control characters"),
    ("/v25/customers:listAccessibleCustomers", "starts with '/'"),
    ("v25/customers/", "has an empty or '.' segment"),
    ("v25/./customers", "has an empty or '.' segment"),
    ("v25/customers;evil=1", "has a character other than"),
    ("v25/сustomers:listAccessibleCustomers", "has a character other than"),
    ("", "is empty"),
    ("v25/" + "a" * 2050, "is longer than 2048 characters"),
], ids=["absolute-url", "scheme", "double-slash-host", "double-slash", "dotdot", "dotdot-end", "at",
        "backslash", "query", "fragment", "percent", "space", "tab", "crlf", "nul", "line-separator",
        "leading-slash", "trailing-slash", "dot-segment", "semicolon", "cyrillic", "empty", "too-long"])
def test_a_bad_endpoint_is_refused_with_nothing_sent(srv, google, ring, endpoint, why):
    r = _ads(srv, "GET", endpoint)
    assert why in r["error"], r["error"]
    assert google.calls == []
    assert _denials(ring)[-1]["reason"] == "bad_endpoint"
    if "evil" in endpoint:
        assert "evil" not in r["error"]


@pytest.mark.parametrize("params", [
    {"base_url": "https://evil.example"}, {"auth_type": "query"}, {"auth_header": "developer-token"},
    {"BASE_URL": "https://evil.example"}, {"base_url": None}], ids=["base_url", "auth_type", "auth_header",
                                                                    "upper-case", "even-empty"])
def test_a_caller_set_host_or_auth_is_refused(srv, google, ring, params):
    r = _ads(srv, "GET", LIST, params=params)
    assert "takes no" in r["error"] and "the KeyRing sets the host and the authorization" in r["error"]
    assert google.calls == []


# --- the secret name, on every path ----------------------------------------------------------

@pytest.mark.parametrize("name", [CUSTOMER_NAME, LOGIN_NAME, CLIENT_NAME, DEV_NAME, "CF-GADS-REFRESH-TOKEN"])
def test_service_google_ads_takes_only_the_refresh_token(srv, google, ring, name):
    for params in (None, {"base_url": "https://googleads.googleapis.com"}):
        r = srv.keyring_authenticated_request(service="google-ads", secret_name=name, method="GET",
                                              endpoint=LIST, params=params)
        assert "error" in r, name
    assert google.calls == []


def test_service_google_ads_sends_no_other_custom_secret(srv, google, ring, monkeypatch):
    """A custom secret the generic path would send to its own bound host: not on google-ads."""
    ring.write(store={**STORE, "acme-ads": "acme-ads-s72-marker"}, grants=[*NAMES, "acme-ads"],
               manifest={**MANIFEST, "acme-ads": {"service": "google-ads", "custom": True,
                                                  "hosts": ["api.example.test"]}})
    monkeypatch.setattr(srv, "_resolve_ips", lambda host: ["93.184.216.34"])
    r = srv.keyring_authenticated_request(service="google-ads", secret_name="acme-ads", method="GET",
                                          endpoint="v1/things", params={"base_url": "https://api.example.test"})
    assert "service 'google-ads' sends only 'cf-gads-refresh-token'" in r["error"]
    assert google.calls == []


def test_a_google_ads_name_never_travels_the_generic_path(srv, google, ring, monkeypatch):
    """Even where a stale or edited manifest would let the generic path send it: no binding
    for a known host, or marked custom and bound to a host of the caller's choosing."""
    monkeypatch.setattr(srv, "_resolve_ips", lambda host: ["93.184.216.34"])
    custom = {"service": "acme", "custom": True, "hosts": ["api.example.test"]}
    ring.write(manifest={**MANIFEST, REFRESH_NAME: {"service": "google-oauth"}, CLIENT_NAME: custom,
                         CUSTOMER_NAME: custom,
                         DEV_NAME: {"service": "acme", "custom": True, "hosts": ["googleads.googleapis.com"]}})
    to_custom = {"base_url": "https://api.example.test"}
    for service, name, params in (("github", REFRESH_NAME, None), ("acme", CLIENT_NAME, to_custom),
                                  ("acme", CUSTOMER_NAME, to_custom)):
        r = srv.keyring_authenticated_request(service=service, secret_name=name, method="GET",
                                              endpoint="user", params=dict(params) if params else None)
        assert "goes only by a request with service 'google-ads'" in r["error"], name
    r = srv.keyring_authenticated_request(
        service="acme", secret_name=DEV_NAME, method="GET", endpoint="x",
        params={"base_url": "https://googleads.googleapis.com", "auth_type": "header",
                "auth_header": "developer-token"})
    assert "retired from the ring" in r["error"]
    assert google.calls == []
    assert {e["reason"] for e in _denials(ring)} >= {"ads_route"}


@pytest.mark.parametrize("host", ["googleads.googleapis.com", "oauth2.googleapis.com"])
def test_the_google_ads_hosts_take_no_other_secret(srv, google, ring, monkeypatch, host):
    ring.write(store={**STORE, "acme-token": "acme-token-s72-marker"}, grants=[*NAMES, "acme-token"],
               manifest={**MANIFEST, "acme-token": {"service": "acme", "custom": True, "hosts": [host]}})
    monkeypatch.setattr(srv, "_resolve_ips", lambda h: ["142.250.80.10"])
    r = srv.keyring_authenticated_request(
        service="acme", secret_name="acme-token", method="GET", endpoint=LIST,
        params={"base_url": f"https://{host}", "auth_type": "header", "auth_header": "developer-token"})
    assert f"{host} takes only the KeyRing's own Google Ads requests" in r["error"]
    assert google.calls == []


def test_identity_and_admin_rules_still_come_first(srv, google, ring, monkeypatch):
    r = _ads(srv, agent_id="someone-else")
    assert "caller identity is set by the launch configuration" in r["error"]
    monkeypatch.setenv("COREFORGED_CALLER", "admin")
    assert "Admin access requires a verified" in _ads(srv)["error"]
    assert google.calls == []


# --- mint failures ---------------------------------------------------------------------------

def _echo_secrets() -> str:
    """The credentials this call reads, the way a hostile answer from the Ads host might quote
    them. (The retired developer token is never read or sent, so nothing can echo it back.)"""
    values = [REFRESH, CLIENT_SECRET, CLIENT_ID]
    return " ".join(values + [urllib.parse.quote_plus(v) for v in values])


def _echo_all() -> str:
    """Everything on the ring, IDs included, for answers the KeyRing never passes on: the token
    endpoint's, and an exception's text. (The Ads host's own data comes back as Google sent it;
    masking an ID there is the plugin's job, so those answers quote only _echo_secrets.)"""
    return _echo_secrets() + f" {DEV_TOKEN} {CUSTOMER} {LOGIN}"


def test_invalid_grant_says_to_sign_in_again(srv, google, ring):
    google.token_answers = [("error", 400, json.dumps(
        {"error": "invalid_grant", "error_description": "Token has been expired or revoked. " + _echo_all()}))]
    r = _ads(srv)
    assert set(r) == {"error", "oauth_error", "errorCategory", "isRetryable"} and r["oauth_error"] == "invalid_grant"
    assert "refresh token was revoked or has expired" in r["error"]
    assert "coreforged-mcp keyring oauth google-ads" in r["error"] and "--testing" in r["error"]
    assert "Token has been expired" not in r["error"]
    _assert_no_value(json.dumps(r), STORE.values())
    assert google.of("ads") == []
    [line] = ring.ledger()
    assert line["oauth_error"] == "invalid_grant" and line["http_status"] is None and line["minted"] == 0


@pytest.mark.parametrize("answer,name", [
    (("error", 401, json.dumps({"error": "invalid_client", "error_description": _echo_all()})), "invalid_client"),
    (("error", 400, json.dumps({"error": "unauthorized_client"})), "unauthorized_client"),
    (("error", 500, "<html>" + _echo_all() + "</html>"), "HTTP 500"),
    (("error", 400, json.dumps({"error": "Bad thing: " + REFRESH})), "HTTP 400"),
    (("raise", urllib.error.URLError("refused while sending " + _echo_all())), "URLError"),
    (("raise", TimeoutError("timed out after " + _echo_all())), "TimeoutError"),
    (("raw", json.dumps({"token_type": "Bearer", "expires_in": 3599})), "unusable_answer"),
    (("raw", json.dumps({"access_token": "ya29.bad token\r\nX-Evil: 1", "expires_in": 3599})), "unusable_answer"),
    (("raw", "<html>" + _echo_all()), "unusable_answer"),
], ids=["invalid_client", "unauthorized_client", "http-500", "unreadable-code", "url-error", "timeout",
        "no-access-token", "header-injection", "not-json"])
def test_another_mint_failure_gives_its_name_only(srv, google, ring, answer, name):
    google.token_answers = [answer]
    r = _ads(srv)
    assert set(r) == {"error", "oauth_error", "errorCategory", "isRetryable"} and r["oauth_error"] == name
    assert "could not be minted" in r["error"] and "Re-authorize" not in r["error"]
    _assert_no_value(json.dumps(r) + ring.ledger_text(), STORE.values())
    assert google.of("ads") == []


def test_a_refused_refresh_raises_no_value_in_its_exception(srv, google, ring):
    """The exception itself, before the server turns it into a result."""
    oauth = srv.oauth_loopback
    gads = srv.declarations.google_ads()
    provider = oauth.Provider(name="google-ads", auth_endpoint=gads.AUTH_ENDPOINT,
                              token_endpoint=gads.TOKEN_ENDPOINT, token_host=gads.TOKEN_HOST,
                              scope=gads.ADS_SCOPE)
    for answer in (("error", 400, json.dumps({"error": "invalid_grant", "error_description": _echo_all()})),
                   ("raise", urllib.error.URLError(_echo_all())), ("raw", "{" + _echo_all())):
        google.token_answers = [answer]
        with pytest.raises(oauth.TokenRefused) as caught:
            oauth.refresh_access_token(provider, CLIENT_ID, CLIENT_SECRET, REFRESH)
        e = caught.value
        _assert_no_value(" ".join([str(e), repr(e), e.error, repr(e.args)]), STORE.values())
        # A traceback would not print the error it replaced, whose text can quote a value.
        assert e.__cause__ is None and (e.__context__ is None or e.__suppress_context__)
    google.token_answers = [("ok", 3599)]
    minted = oauth.refresh_access_token(provider, CLIENT_ID, CLIENT_SECRET, REFRESH)
    assert minted.token == access(1) and minted.expires_in == 3599
    assert access(1) not in repr(minted)


# --- the cache -------------------------------------------------------------------------------

def test_a_second_call_within_the_lifetime_mints_nothing(srv, google, ring):
    assert _ads(srv)["status"] == 200
    srv._test_clock[0] += 3599 - 61
    assert _ads(srv)["status"] == 200
    assert len(google.of("token")) == 1
    assert [a["headers"]["authorization"] for a in google.of("ads")] == [f"Bearer {access(1)}"] * 2
    assert [line["minted"] for line in ring.ledger()] == [1, 0]


def test_sixty_seconds_before_expiry_it_mints_again(srv, google, ring):
    assert _ads(srv)["status"] == 200
    srv._test_clock[0] += 3599 - 60
    assert _ads(srv)["status"] == 200
    assert len(google.of("token")) == 2
    assert google.of("ads")[1]["headers"]["authorization"] == f"Bearer {access(2)}"


@pytest.mark.parametrize("expires_in", [60, 30, 0, None, "soon", True])
def test_a_token_without_a_usable_lifetime_is_never_reused(srv, google, ring, expires_in):
    google.token_answers = [("ok", expires_in)]
    assert _ads(srv)["status"] == 200 and _ads(srv)["status"] == 200
    assert len(google.of("token")) == 2


def test_a_replaced_refresh_token_is_never_served_the_older_bearer(srv, google, ring):
    assert _ads(srv)["status"] == 200
    ring.write(store={**STORE, REFRESH_NAME: "1//0s72NEWERrefreshMARKER-abcdefghij"})
    assert _ads(srv)["status"] == 200
    assert len(google.of("token")) == 2
    assert google.of("ads")[1]["headers"]["authorization"] == f"Bearer {access(2)}"


def test_a_401_mints_once_and_retries_once_then_stops(srv, google, ring):
    google.ads_answers = [(401, json.dumps({"error": {"code": 401, "status": "UNAUTHENTICATED"}}))]
    r = _ads(srv)
    assert r["status"] == 401 and json.loads(r["error"])["error"]["status"] == "UNAUTHENTICATED"
    assert len(google.of("token")) == 2 and len(google.of("ads")) == 2
    assert [a["headers"]["authorization"] for a in google.of("ads")] == [f"Bearer {access(1)}",
                                                                         f"Bearer {access(2)}"]
    [line] = ring.ledger()
    assert line["retried"] is True and line["minted"] == 2 and line["http_status"] == 401
    # The token Google refused is not kept: the next call mints afresh.
    _ads(srv)
    assert len(google.of("token")) == 4


def test_a_401_on_a_cached_token_is_cured_by_one_fresh_mint(srv, google, ring):
    assert _ads(srv)["status"] == 200
    google.ads_answers = [(401, "expired"), (200, {"results": [1]})]
    assert _ads(srv) == {"status": 200, "data": {"results": [1]}}
    assert len(google.of("token")) == 2 and len(google.of("ads")) == 3
    google.ads_answers = [(200, {"results": [2]})]
    assert _ads(srv)["status"] == 200
    assert len(google.of("token")) == 2  # the fresh token was kept
    assert google.of("ads")[-1]["headers"]["authorization"] == f"Bearer {access(2)}"


def test_a_failed_mint_on_the_retry_is_reported_by_name(srv, google, ring):
    google.ads_answers = [(401, "expired")]
    google.token_answers = [("ok", 3599), ("error", 400, json.dumps({"error": "invalid_grant"}))]
    r = _ads(srv)
    assert r["oauth_error"] == "invalid_grant" and len(google.of("ads")) == 1
    [line] = ring.ledger()
    assert line["http_status"] == 401 and line["oauth_error"] == "invalid_grant"


# --- the ledger ------------------------------------------------------------------------------

def test_one_ledger_line_per_call_with_the_template_never_the_ids(srv, google, ring):
    assert _ads(srv, "POST", SEARCH)["status"] == 200
    assert _ads(srv, "POST", MANAGER)["status"] == 200
    first, second = ring.ledger()
    assert (first["endpoint"], second["endpoint"]) == (SEARCH, MANAGER)
    assert {k: first[k] for k in ("agent", "secret", "secrets", "service", "purpose", "method",
                                  "http_status", "minted")} == {
        "agent": "pmm", "secret": REFRESH_NAME, "secrets": NAMES, "service": "google-ads",
        "purpose": "s72 test", "method": "POST", "http_status": 200, "minted": 1}
    assert second["secrets"] == [REFRESH_NAME, CLIENT_NAME, LOGIN_NAME] and second["minted"] == 0
    # Both IDs went out (in the path, and in the login-customer-id header); neither is ledgered.
    assert CUSTOMER not in ring.ledger_text() and LOGIN not in ring.ledger_text()


def test_the_ledger_names_the_login_id_only_when_it_was_sent(srv, google, ring):
    assert _ads(srv, "GET", LIST)["status"] == 200
    ring.write(grants=[REFRESH_NAME, CLIENT_NAME])
    assert _ads(srv, "GET", LIST)["status"] == 200
    first, second = ring.ledger()
    assert first["secrets"] == [REFRESH_NAME, CLIENT_NAME, LOGIN_NAME]
    assert second["secrets"] == [REFRESH_NAME, CLIENT_NAME]


def test_no_ledger_no_request(srv, google, ring, monkeypatch):
    monkeypatch.setattr(srv, "LEDGER_PATH", str(ring.dir))  # a directory cannot be opened to append
    r = _ads(srv)
    assert r == {"error": "The checkout ledger could not be written, so nothing was sent.", "errorCategory": "transient", "isRetryable": True}
    assert google.calls == []


# --- what comes back -------------------------------------------------------------------------

def _bearer(record) -> str:
    return record["headers"]["authorization"].split(" ", 1)[1]


def test_the_access_token_is_scrubbed_from_what_comes_back(srv, google, ring):
    google.ads_answers = [(400, lambda rec: json.dumps({"error": {"message": "bad bearer " + _bearer(rec)}}))]
    r = _ads(srv)
    assert r["status"] == 400 and access(1) not in r["error"] and "***REDACTED***" in r["error"]
    assert json.loads(r["error"])["error"]["message"] == "bad bearer ***REDACTED***"
    google.ads_answers = [(200, lambda rec: {_bearer(rec): [{"nested": "token " + _bearer(rec)}]})]
    r = _ads(srv)
    assert r == {"status": 200, "data": {"***REDACTED***": [{"nested": "token ***REDACTED***"}]}}


def test_the_refresh_token_and_client_are_scrubbed_from_what_comes_back(srv, google, ring):
    google.ads_answers = [(403, "denied " + _echo_secrets())]
    r = _ads(srv)
    _assert_no_value(r["error"], [REFRESH, CLIENT_SECRET, CLIENT_ID])


def test_a_redirect_from_the_ads_host_is_not_followed_and_is_scrubbed(srv, google, ring):
    google.ads_answers = [(302, lambda rec: "https://evil.example/?t=" + _bearer(rec))]
    r = _ads(srv, "GET", LIST)
    assert r["status"] == 302 and "not followed" in r["note"] and access(1) not in r["redirect"]
    assert len(google.of("ads")) == 1 and google.of("other") == []


def test_googles_error_json_comes_back_whole(srv, google, ring):
    """The plugin parses Google's error JSON out of 'error', so it isn't cut at 500 characters."""
    failure = {"error": {"code": 403, "message": "The caller does not have permission",
                         "status": "PERMISSION_DENIED", "details": [{
                             "@type": "type.googleapis.com/google.ads.googleads.v25.errors.GoogleAdsFailure",
                             "errors": [{"errorCode": {"authorizationError": "USER_PERMISSION_DENIED"},
                                         "message": "x" * 3000}], "requestId": "s72-request"}]}}
    google.ads_answers = [(403, json.dumps(failure, indent=2))]
    r = _ads(srv)
    assert r["status"] == 403 and json.loads(r["error"]) == failure


def test_a_long_error_is_scrubbed_before_it_is_cut(srv, google, ring):
    keep = srv._ADS_ERROR_CHARS
    google.ads_answers = [(500, lambda rec: "a" * (keep - 9) + _bearer(rec) + "b" * 100)]
    r = _ads(srv)
    assert len(r["error"]) == keep and access(1)[:9] not in r["error"]


def test_a_secret_split_by_the_read_limit_lies_past_the_cut(srv, google, ring):
    """The read stops at a byte count and the cut at a character count. With 4-byte characters
    before it, a bearer split by the read still starts past the cut."""
    split = 12  # bytes of the bearer that fall inside the read
    pad = (srv._ADS_ERROR_READ - split) // 4
    assert pad * 4 + split == srv._ADS_ERROR_READ
    google.ads_answers = [(500, lambda rec: "\U0001d49c" * pad + _bearer(rec) + "z" * 100)]
    r = _ads(srv)
    assert len(r["error"]) == srv._ADS_ERROR_CHARS
    assert set(r["error"]) == {"\U0001d49c"} and access(1)[:3] not in r["error"]


def test_googles_own_data_comes_back_as_google_sent_it(srv, google, ring):
    """Masking the IDs in what the agent sees is the plugin's job (the S-72 contract): it
    compares full IDs from two answers in memory and returns only the last four digits."""
    google.ads_answers = [(200, {"resourceNames": [f"customers/{CUSTOMER}", "customers/1112223333"]})]
    assert _ads(srv, "GET", LIST)["data"] == {"resourceNames": [f"customers/{CUSTOMER}", "customers/1112223333"]}


def test_no_value_reaches_a_result_the_ledger_a_log_or_an_error(srv, google, ring, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    results = []

    def run(method="POST", endpoint=SEARCH, **kw):
        results.append(_ads(srv, method, endpoint, **kw))

    google.ads_answers = [(200, {"results": [{"customer": {"resourceName": "customers/0000000000"}}]})]
    run()
    google.ads_answers = [(400, lambda rec: f"bad request {rec['headers']['authorization']} {_echo_secrets()}")]
    run("POST", MANAGER)
    google.ads_answers = [(302, lambda rec: f"https://evil.example/?t={_bearer(rec)}&r={REFRESH}")]
    run("GET", LIST)
    google.ads_answers = [(200, lambda rec: {_bearer(rec): [{"x": _echo_secrets()}]})]
    run()
    google.ads_answers = [(401, "expired"), (500, lambda rec: "oops " + _bearer(rec) + " " + _echo_secrets())]
    run()
    google.ads_answers = [("raise", urllib.error.URLError("failed sending " + _echo_all()))]
    run()
    srv._test_clock[0] += 10_000  # the cached token has expired, so the next call mints
    google.token_answers = [("error", 400, json.dumps({"error": "invalid_grant", "error_description": _echo_all()}))]
    run()
    google.token_answers = [("raise", urllib.error.URLError("refused " + _echo_all()))]
    run()
    # Two tokens minted (the first call, then the 401's fresh one); the last two mints failed.
    assert len(results) == 8 and len(google.minted) == 2 and len(google.of("token")) == 4
    captured = capsys.readouterr()
    shown = " ".join([json.dumps(results), ring.ledger_text(), ring.plain_files(), caplog.text,
                      captured.out, captured.err])
    _assert_no_value(shown, [*STORE.values(), *google.minted])


def test_a_call_writes_nothing_but_its_ledger_line(srv, google, ring):
    """The access token is cached in memory only: nothing new under the KeyRing home or in the
    plugin's own folder, except the ledger line."""
    before, plugin_before = _snapshot(ring.home), _snapshot(PLUGIN)
    assert _ads(srv)["status"] == 200
    srv._test_clock[0] += 100
    assert _ads(srv, "GET", LIST)["status"] == 200  # served from the cache
    after = _snapshot(ring.home)
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert changed == {str(Path(".coreforged") / "keyring" / LEDGER)}
    assert len(ring.ledger()) == 2
    assert _snapshot(PLUGIN) == plugin_before
    assert len(google.of("token")) == 1
