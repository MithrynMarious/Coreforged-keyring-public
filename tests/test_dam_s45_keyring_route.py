"""DAM's Google calls through the KeyRing: a bearer the KeyRing mints, nothing on disk (BIAB-261 S-45).

keyring_authenticated_request(service="ga4" | "search-console" | "pagespeed", secret_name=<one of
DAM's three names>, ...) takes the DAM route. For GA4 and Search Console the KeyRing signs a JWT
assertion with the service account's key on the ring, trades it at oauth2.googleapis.com for a
bearer with the one read-only scope the service is fixed to, and sends only that bearer, only to
the service's host. For PageSpeed it adds the API key to the query when the key is on the ring and
granted. Only five read-only requests go. The bearer stays in memory, and the ledger gets the
request's shape, never a value.

Nothing here contacts Google. FakeGoogle stands in for the three hosts at the two seams the KeyRing
sends through: oauth_loopback.safe_urlopen for the token endpoint and the server's safe_urlopen
for the API hosts. The real opener and the http.client connections fail the test, so nothing that
slips past the seams reaches a network. Every test runs under a scratch HOME with a real encrypted
ring. The service accounts' RSA keys are generated in memory; every other value is a marker.
"""
import base64
import http.client
import importlib.util
import json
import logging
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

from s45_fixtures import (
    ADS_REFRESH, ADS_TOKEN, DAM_NAMES, GA4_ACCOUNT, GA4_JSON, GA4_NAME, GA4_PUBLIC, GA4_SCOPE,
    GSC_ACCOUNT, GSC_JSON, GSC_NAME, GSC_PUBLIC, GSC_SCOPE, JWT_BEARER, LEDGER, MANIFEST, PLUGIN,
    PSI_KEY, PSI_NAME, STORE, TOKEN_URL, FakeGoogle, NoNetwork, no_connection, scratch_ring,
)
from s45_fixtures import assert_no_value as _assert_no_value, bearer as _bearer, claims as _claims
from s45_fixtures import form as _form, secret_values as _secret_values, snapshot as _snapshot

import cfkr_safe_http as safe_http  # noqa: E402  (s45_fixtures puts the KeyRing plugin on sys.path)

GRANTS = {"dam": list(DAM_NAMES), "pmm": [ADS_REFRESH]}
PROPERTY = "123456789"
REPORT = f"v1beta/properties/{PROPERTY}:runReport"
REALTIME = f"v1beta/properties/{PROPERTY}:runRealtimeReport"
SITE = "sc-domain:example.com"
GSC_QUERY = f"webmasters/v3/sites/{urllib.parse.quote(SITE, safe='')}/searchAnalytics/query"
SITEMAPS = f"webmasters/v3/sites/{urllib.parse.quote('https://example.com/', safe='')}/sitemaps"
PSI = "pagespeedonline/v5/runPagespeed"
PSI_PARAMS = {"url": "https://example.com/", "strategy": "mobile", "category": ["performance", "seo"]}
REPORT_BODY = {"dateRanges": [{"startDate": "2026-09-01", "endDate": "2026-09-28"}],
               "metrics": [{"name": "sessions"}]}


@pytest.fixture
def ring(monkeypatch, tmp_path):
    r = scratch_ring(monkeypatch, tmp_path / "home")
    r.write(store=dict(STORE), grants=dict(GRANTS), manifest=dict(MANIFEST))
    return r


@pytest.fixture
def google(monkeypatch):
    g = FakeGoogle()
    monkeypatch.setattr(safe_http, "_opener", NoNetwork())
    monkeypatch.setattr(http.client.HTTPConnection, "connect", no_connection)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", no_connection)
    return g


@pytest.fixture
def srv(ring, google, monkeypatch):
    """The server, loaded after the ring exists so its paths are the ring's, with both seams on
    FakeGoogle and a clock the test moves."""
    spec = importlib.util.spec_from_file_location("_kr_s45_srv", PLUGIN / "cfkr_server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    assert Path(server.LEDGER_PATH).parent == ring.dir
    assert Path(server.SECRETS_PATH) == ring.store_path
    monkeypatch.setattr(server, "safe_urlopen", google.safe_urlopen)
    monkeypatch.setattr(server.oauth_loopback, "safe_urlopen", google.safe_urlopen)
    clock = [1000.0]
    monkeypatch.setattr(server, "_clock", lambda: clock[0])
    server._test_clock = clock
    return server


def _call(srv, service, name, method, endpoint, body=None, params=None, **kw):
    return srv.keyring_authenticated_request(service=service, secret_name=name, method=method,
                                             endpoint=endpoint, params=params, body=body,
                                             purpose="s45 test", **kw)


def _ga4(srv, endpoint=REPORT, body=..., **kw):
    return _call(srv, "ga4", GA4_NAME, "POST", endpoint, dict(REPORT_BODY) if body is ... else body, **kw)


def _gsc(srv, name=GSC_NAME, method="POST", endpoint=GSC_QUERY, body=..., **kw):
    if body is ...:
        body = {"startDate": "2026-09-01", "endDate": "2026-09-28"} if method == "POST" else None
    return _call(srv, "search-console", name, method, endpoint, body, **kw)


def _psi(srv, params=..., **kw):
    return _call(srv, "pagespeed", PSI_NAME, "GET", PSI, None,
                 dict(PSI_PARAMS) if params is ... else params, **kw)


def _denials(ring) -> list[dict]:
    return [e for e in ring.ledger() if e.get("status") == "denied"]


# --- where the key, the assertion and the bearer go ------------------------------------------

def test_ga4_mints_from_the_key_and_sends_only_the_bearer(srv, google, ring):
    google.api_answers = [(200, {"rows": [{"metricValues": [{"value": "42"}]}]})]
    r = _ga4(srv)
    assert r == {"status": 200, "data": {"rows": [{"metricValues": [{"value": "42"}]}]}}
    assert [kind for kind, _ in google.calls] == ["token", "api"]
    [token] = google.of("token")
    # The KeyRing's own token endpoint, never the one the key file names, and no query.
    assert token["url"] == TOKEN_URL and token["method"] == "POST"
    form = _form(token)
    assert set(form) == {"grant_type", "assertion"} and form["grant_type"] == [JWT_BEARER]
    assert token["headers"] == {"content-type": "application/x-www-form-urlencoded",
                                "accept": "application/json"}
    claims = _claims(form["assertion"][0], GA4_PUBLIC)
    assert claims["iss"] == claims["sub"] == GA4_ACCOUNT["client_email"]
    assert claims["scope"] == GA4_SCOPE and claims["aud"] == TOKEN_URL
    assert claims["exp"] - claims["iat"] == 3600
    [api] = google.of("api")
    assert api["url"] == f"https://analyticsdata.googleapis.com/{REPORT}" and api["method"] == "POST"
    assert api["headers"] == {"authorization": f"Bearer {google.minted[0]}",
                              "accept": "application/json", "content-type": "application/json"}
    assert json.loads(api["data"]) == REPORT_BODY


def test_search_console_mints_its_own_read_only_scope_for_its_own_host(srv, google, ring):
    assert _gsc(srv)["status"] == 200
    [token] = google.of("token")
    claims = _claims(_form(token)["assertion"][0], GSC_PUBLIC)  # signed by the Search Console key
    assert claims["scope"] == GSC_SCOPE and claims["iss"] == GSC_ACCOUNT["client_email"]
    [api] = google.of("api")
    assert api["url"] == f"https://www.googleapis.com/{GSC_QUERY}"
    assert _bearer(api) == google.minted[0]


def test_search_console_falls_back_to_the_ga4_key_with_the_search_console_scope(srv, google, ring):
    assert _gsc(srv, name=GA4_NAME)["status"] == 200
    claims = _claims(_form(google.of("token")[0])["assertion"][0], GA4_PUBLIC)
    assert claims["scope"] == GSC_SCOPE


def test_scopes_do_not_nest_so_each_service_mints_its_own_token(srv, google, ring):
    assert _ga4(srv)["status"] == 200
    assert _gsc(srv, name=GA4_NAME)["status"] == 200
    assert _ga4(srv)["status"] == 200  # the GA4 token is still good
    scopes = [_claims(_form(t)["assertion"][0], GA4_PUBLIC)["scope"] for t in google.of("token")]
    assert scopes == [GA4_SCOPE, GSC_SCOPE]
    first, second, third = google.of("api")
    assert _bearer(first) == _bearer(third) != _bearer(second)


def test_pagespeed_adds_the_key_itself_and_mints_nothing(srv, google, ring):
    assert _psi(srv)["status"] == 200
    assert google.of("token") == []
    [api] = google.of("api")
    parts = urllib.parse.urlsplit(api["url"])
    assert (parts.scheme, parts.hostname, parts.path) == ("https", "www.googleapis.com", "/" + PSI)
    assert urllib.parse.parse_qs(parts.query) == {
        "url": ["https://example.com/"], "strategy": ["mobile"],
        "category": ["performance", "seo"], "key": [PSI_KEY]}
    assert "authorization" not in api["headers"] and api["data"] is None


@pytest.mark.parametrize("why", ["not_granted", "not_on_the_ring"])
def test_pagespeed_goes_without_a_key_that_is_not_granted_or_not_there(srv, google, ring, monkeypatch, why):
    if why == "not_granted":
        ring.write(grants={"dam": [GA4_NAME, GSC_NAME], "pmm": [ADS_REFRESH, PSI_NAME]})
    else:
        ring.write(store={k: v for k, v in STORE.items() if k != PSI_NAME})
    asked = []
    real = srv._get_secret
    monkeypatch.setattr(srv, "_get_secret", lambda name: asked.append(name) or real(name))
    assert _psi(srv)["status"] == 200
    [api] = google.of("api")
    assert "key" not in urllib.parse.parse_qs(urllib.parse.urlsplit(api["url"]).query)
    _assert_no_value(json.dumps(api), [PSI_KEY])
    if why == "not_granted":
        assert asked == []  # a key the caller isn't granted is never even read


def test_the_key_and_the_assertion_go_only_to_the_token_host(srv, google, ring):
    assert _ga4(srv)["status"] == 200
    assert _ga4(srv, REALTIME, {"metrics": [{"name": "activeUsers"}]})["status"] == 200
    assert _gsc(srv)["status"] == 200
    assert _gsc(srv, method="GET", endpoint=SITEMAPS)["status"] == 200
    assert _psi(srv)["status"] == 200
    assertions = [_form(t)["assertion"][0] for t in google.of("token")]
    assert len(assertions) == 2
    key_material = [v for v in _secret_values() if v != PSI_KEY]
    *minting, pagespeed = google.of("api")
    for api in google.of("api"):  # an API host gets a bearer or, for PageSpeed, its key: never a key file
        _assert_no_value(json.dumps(api, default=str), key_material + assertions)
    for api in minting:
        assert set(api["headers"]) <= {"authorization", "accept", "content-type"}
        _assert_no_value(json.dumps(api, default=str), [PSI_KEY])
    assert PSI_KEY in pagespeed["url"]
    # PageSpeed gets no authorization header, only the User-Agent DAM's scan always sent.
    assert pagespeed["headers"] == {"accept": "application/json",
                                    "user-agent": "CoreforgedMCP-DAM/0.1 (product-scan)"}
    for token in google.of("token"):  # the token host gets an assertion, never a key or a bearer
        _assert_no_value(json.dumps(token, default=str), _secret_values() + google.minted)


def test_the_token_endpoint_must_be_the_declared_host(srv, google, ring, monkeypatch):
    ga = srv.declarations.google_analytics()
    for endpoint in ("https://token.evil.example/token", "http://oauth2.googleapis.com/token"):
        monkeypatch.setattr(ga, "TOKEN_ENDPOINT", endpoint)
        r = _ga4(srv)
        assert r["oauth_error"] == "undeclared_token_host"
        assert google.calls == []


def test_a_redirect_from_the_token_endpoint_is_not_followed(srv, google, ring):
    google.token_answers = [("redirect", 302)]
    r = _ga4(srv)
    assert r["oauth_error"] == "HTTP 302" and "redirect" in r["error"]
    assert len(google.of("token")) == 1 and google.of("api") == []


# --- the scope -------------------------------------------------------------------------------

def test_the_scopes_are_fixed_and_read_only(srv):
    ga = srv.declarations.google_analytics()
    assert ga.SCOPES == {"ga4": GA4_SCOPE, "search-console": GSC_SCOPE}
    assert all(scope.endswith(".readonly") for scope in ga.SCOPES.values())


@pytest.mark.parametrize("scope", ["https://www.googleapis.com/auth/analytics",
                                   "https://www.googleapis.com/auth/webmasters",
                                   "https://www.googleapis.com/auth/cloud-platform"])
def test_a_caller_cannot_set_the_scope(srv, google, ring, scope):
    for r in (_ga4(srv, params={"scope": scope}), _gsc(srv, params={"scope": scope}),
              _psi(srv, params={**PSI_PARAMS, "scope": scope})):
        assert "takes no scope" in r["error"] and scope not in r["error"]
    assert google.calls == []
    assert [e["reason"] for e in _denials(ring)] == ["caller_destination"] * 3


@pytest.mark.parametrize("key", ["base_url", "auth_type", "auth_header", "key", "access_token",
                                 "assertion", "Base_URL"])
def test_a_caller_cannot_set_the_host_or_the_authorization(srv, google, ring, key):
    for r in (_ga4(srv, params={key: "https://evil.example"}),
              _psi(srv, params={**PSI_PARAMS, key: "https://evil.example"})):
        assert "the KeyRing sets the host, the scope and the authorization itself" in r["error"]
    assert google.calls == []


# --- the requests the KeyRing sends ----------------------------------------------------------

OFF_LIST = [
    ("ga4", "POST", "v1beta/properties/123:batchRunReports"),
    ("ga4", "POST", "v1alpha/properties/123:runReport"),
    ("ga4", "POST", "v1beta/properties/S45ECHO:runReport"),
    ("ga4", "POST", "v1beta/properties/123:runReport?S45ECHO=1"),
    ("ga4", "POST", "/v1beta/properties/123:runReport"),
    ("ga4", "POST", "https://evil.example/v1beta/properties/123:runReport"),
    ("ga4", "POST", "v1beta/properties/123/../../S45ECHO:runReport"),
    ("ga4", "POST", "analyticsadmin/v1beta/accounts/S45ECHO"),
    ("ga4", "POST", "v1beta/properties/123:runReport#S45ECHO"),
    ("ga4", "POST", "v1beta/properties/12 3:runReport"),
    ("ga4", "POST", ""),
    ("search-console", "POST", "webmasters/v3/sites/sc-domain:S45ECHO.com/searchAnalytics/query"),
    ("search-console", "GET", "webmasters/v3/sites/sc-domain%3aS45ECHO.com/sitemaps"),
    ("search-console", "GET", "webmasters/v3/sites/..%2F..%2FS45ECHO/sitemaps"),
    ("search-console", "GET", "webmasters/v3/sites/sc-domain%253AS45ECHO.com/sitemaps"),
    ("search-console", "GET", "webmasters/v3/sites/sc-domain%3AS45ECHO.com/sitemaps/S45ECHO"),
    ("search-console", "DELETE", "webmasters/v3/sites/sc-domain%3AS45ECHO.com/sitemaps"),
    ("search-console", "POST", "webmasters/v3/sites/sc-domain%3AS45ECHO.com/urlInspection"),
    ("search-console", "POST", "v1beta/properties/123:runReport"),
    ("pagespeed", "GET", "pagespeedonline/v5/runPagespeed/S45ECHO"),
    ("pagespeed", "POST", PSI),
    ("pagespeed", "GET", "webmasters/v3/sites/sc-domain%3AS45ECHO.com/sitemaps"),
]


@pytest.mark.parametrize("service,method,endpoint", OFF_LIST)
def test_a_request_off_the_list_is_refused_with_nothing_sent(srv, google, ring, monkeypatch,
                                                             service, method, endpoint):
    name = {"ga4": GA4_NAME, "search-console": GSC_NAME, "pagespeed": PSI_NAME}[service]
    monkeypatch.setattr(srv, "_get_secret", lambda n: pytest.fail("a value was read for a refused request"))
    r = _call(srv, service, name, method, endpoint, None if method == "GET" else {})
    assert "error" in r and "S45ECHO" not in r["error"]
    assert "the KeyRing sends only" in r["error"]  # it lists what is allowed
    assert google.calls == []
    assert len(_denials(ring)) == 1


def test_a_wrong_method_refusal_names_the_right_one_and_never_echoes_the_callers(srv, google, ring):
    r = _call(srv, "ga4", GA4_NAME, "S45ECHOVERB", REPORT, dict(REPORT_BODY))
    assert r["error"].startswith("v1beta/properties/{property}:runReport is a POST request.")
    assert "S45ECHO" not in r["error"] + ring.ledger_text()
    assert _denials(ring)[-1]["reason"] == "bad_method" and google.calls == []


def test_each_read_only_request_is_sent(srv, google, ring):
    for r in (_ga4(srv), _ga4(srv, REALTIME), _gsc(srv), _gsc(srv, method="GET", endpoint=SITEMAPS),
              _psi(srv)):
        assert r["status"] == 200
    assert [urllib.parse.urlsplit(a["url"]).path for a in google.of("api")] == [
        f"/{REPORT}", f"/{REALTIME}", f"/{GSC_QUERY}", f"/{SITEMAPS}", f"/{PSI}"]
    assert [a["method"] for a in google.of("api")] == ["POST", "POST", "POST", "GET", "GET"]


@pytest.mark.parametrize("params", [
    {"strategy": "mobile"},
    {"url": "ftp://example.com/"},
    {"url": "https://example.com/ S45ECHO"},
    {"url": "https://example.com/", "strategy": "S45ECHO"},
    {"url": "https://example.com/", "category": ["performance", "S45ECHO"]},
    {"url": "https://example.com/", "category": []},
    {"url": "https://example.com/", "locale": "S45ECHO"},
    "S45ECHO",
])
def test_pagespeed_takes_only_its_own_query(srv, google, ring, params):
    r = _psi(srv, params=params)
    assert "error" in r and "S45ECHO" not in r["error"]
    assert google.calls == []


def test_ga4_and_search_console_take_no_query_and_an_object_body(srv, google, ring):
    assert "takes no query parameters" in _ga4(srv, params={"filter": "x"})["error"]
    assert "body is a JSON object" in _ga4(srv, body=["S45ECHO"])["error"]
    assert "a GET carries no body" in _gsc(srv, method="GET", endpoint=SITEMAPS, body={"x": 1})["error"]
    assert google.calls == []


# --- grants: the caller, the names, and other products' names ---------------------------------

@pytest.mark.parametrize("name,service", [(GA4_NAME, "ga4"), (GSC_NAME, "search-console"),
                                          (GA4_NAME, "search-console")])
def test_a_dam_name_needs_its_grant(srv, google, ring, monkeypatch, name, service):
    ring.write(grants={"dam": [n for n in DAM_NAMES if n != name], "pmm": [ADS_REFRESH, name]})
    monkeypatch.setattr(srv, "_get_secret", lambda n: pytest.fail("an ungranted value was read"))
    if service == "ga4":
        r = _ga4(srv)
    else:
        r = _gsc(srv, name=name)
    assert r == {"error": f"Agent 'dam' does not have permission to access '{name}'.", "errorCategory": "permission", "isRetryable": False}
    assert google.calls == []
    assert _denials(ring)[-1]["reason"] == "permission_denied"


def test_a_missing_dam_name_is_named_exactly(srv, google, ring):
    ring.write(store={k: v for k, v in STORE.items() if k != GSC_NAME})
    assert _gsc(srv) == {"error": f"Secret '{GSC_NAME}' not found in store.", "errorCategory": "validation", "isRetryable": False}
    assert google.calls == []


def test_dam_cannot_reach_another_products_names(srv, google, ring, monkeypatch):
    # Paid Media's refresh token is granted to pmm, not dam: the Ads route refuses dam.
    r = _call(srv, "google-ads", ADS_REFRESH, "GET", "v25/customers:listAccessibleCustomers")
    assert r == {"error": f"Agent 'dam' does not have permission to access '{ADS_REFRESH}'.", "errorCategory": "permission", "isRetryable": False}
    # Even granted to dam (one caller for both products), a DAM service never carries it: it
    # isn't one of DAM's names, so it falls to the generic path, which refuses a Google Ads name.
    ring.write(grants={"dam": [*DAM_NAMES, ADS_REFRESH]})
    for service in ("ga4", "search-console", "pagespeed"):
        r = _call(srv, service, ADS_REFRESH, "POST", REPORT, {})
        assert ADS_REFRESH in r["error"] and "status" not in r
        _assert_no_value(json.dumps(r), [ADS_TOKEN])
    # Nor can an edited manifest that binds it to GA4's host send it: the generic path refuses a
    # Google Ads name last, whatever the binding says.
    ring.write(manifest={**MANIFEST, ADS_REFRESH: {"service": "ga4", "hosts": ["analyticsdata.googleapis.com"]}})
    r = _call(srv, "ga4", ADS_REFRESH, "POST", REPORT, {})
    assert ADS_REFRESH in r["error"] and "status" not in r
    _assert_no_value(json.dumps(r), [ADS_TOKEN])
    # And a DAM service takes only its own names.
    monkeypatch.setattr(srv, "_get_secret", lambda n: pytest.fail("a value was read"))
    r = _call(srv, "pagespeed", GA4_NAME, "GET", PSI, None, dict(PSI_PARAMS))
    assert "service 'pagespeed' takes only 'cf-pagespeed-api-key'" in r["error"]
    assert google.calls == []
    # Every one of those refusals is in the ledger, under dam, with its reason.
    assert [(e["status"], e["agent"], e["secret"], e["service"], e["reason"]) for e in ring.ledger()] == [
        ("denied", "dam", ADS_REFRESH, "google-ads", "permission_denied"),
        ("denied", "dam", ADS_REFRESH, "ga4", "host_binding"),
        ("denied", "dam", ADS_REFRESH, "search-console", "host_binding"),
        ("denied", "dam", ADS_REFRESH, "pagespeed", "host_binding"),
        ("denied", "dam", ADS_REFRESH, "ga4", "ads_route"),
        ("denied", "dam", GA4_NAME, "pagespeed", "wrong_secret"),
    ]


@pytest.mark.parametrize("name", DAM_NAMES)
def test_a_dam_name_never_travels_the_generic_path(srv, google, ring, monkeypatch, name):
    """Even where an edited manifest would let the generic path send it: a known host, or marked
    custom and bound to a host of the caller's choosing. Its value is never read."""
    monkeypatch.setattr(srv, "_resolve_ips", lambda host: ["93.184.216.34"])
    ring.write(manifest={**MANIFEST, name: {"service": "acme", "custom": True, "hosts": ["api.example.test"]}})
    monkeypatch.setattr(srv, "_get_secret", lambda n: pytest.fail("a DAM value was read"))
    for service, params in (("github", None), ("acme", {"base_url": "https://api.example.test"})):
        r = _call(srv, service, name, "GET", "user", None, params)
        assert "which the KeyRing builds itself" in r["error"] and "goes only by a request with service" in r["error"]
    assert google.calls == []
    assert {e["reason"] for e in _denials(ring)} == {"dam_route"}


def test_identity_and_admin_rules_still_come_first(srv, google, ring, monkeypatch):
    assert "caller identity is set by the launch configuration" in _ga4(srv, agent_id="pmm")["error"]
    monkeypatch.setenv("COREFORGED_CALLER", "admin")
    assert "Admin access requires a verified" in _ga4(srv)["error"]
    assert google.calls == []


# --- the ledger ------------------------------------------------------------------------------

def test_one_ledger_line_per_call_with_the_shape_and_no_value(srv, google, ring):
    _ga4(srv)
    _gsc(srv, name=GA4_NAME)
    _psi(srv)
    entries = ring.ledger()
    assert len(entries) == 3
    ga4, gsc, psi = entries
    assert ga4 | {"ts": None, "route": None} == {
        "ts": None, "route": None, "agent": "dam", "secret": GA4_NAME, "service": "ga4",
        "purpose": "s45 test", "method": "POST",
        "endpoint": "v1beta/properties/{property}:runReport", "scope": GA4_SCOPE,
        "minted": 1, "http_status": 200}
    assert gsc["secret"] == GA4_NAME and gsc["scope"] == GSC_SCOPE
    assert gsc["endpoint"] == "webmasters/v3/sites/{site}/searchAnalytics/query"
    assert psi["endpoint"] == "pagespeedonline/v5/runPagespeed" and psi["key"] is True
    assert "scope" not in psi and "minted" not in psi
    assertions = [_form(t)["assertion"][0] for t in google.of("token")]
    _assert_no_value(ring.ledger_text(), _secret_values() + google.minted + assertions + [PROPERTY, SITE])


def test_no_ledger_no_request(srv, google, ring, monkeypatch):
    monkeypatch.setattr(srv, "_open_ledger", lambda: None)
    for r in (_ga4(srv), _psi(srv)):
        assert r == {"error": "The checkout ledger could not be written, so nothing was sent.", "errorCategory": "transient", "isRetryable": True}
    assert google.calls == []


# --- the token cache -------------------------------------------------------------------------

def test_a_second_call_within_the_lifetime_mints_nothing(srv, google, ring):
    _ga4(srv)
    srv._test_clock[0] += 3000
    _ga4(srv)
    assert len(google.of("token")) == 1
    assert ring.ledger()[-1]["minted"] == 0


def test_sixty_seconds_before_expiry_it_mints_again(srv, google, ring):
    _ga4(srv)
    srv._test_clock[0] += 3599 - 60
    _ga4(srv)
    assert len(google.of("token")) == 2
    first, second = google.of("api")
    assert _bearer(first) != _bearer(second)


def test_a_replaced_key_is_never_served_the_older_bearer(srv, google, ring):
    _ga4(srv)
    ring.write(store={**STORE, GA4_NAME: GSC_JSON})
    _ga4(srv)
    assert len(google.of("token")) == 2
    _claims(_form(google.of("token")[1])["assertion"][0], GSC_PUBLIC)  # signed by the new key


def test_a_401_mints_once_and_retries_once_then_stops(srv, google, ring):
    google.api_answers = [(401, "expired")]
    r = _ga4(srv)
    assert r["status"] == 401
    assert len(google.of("api")) == 2 and len(google.of("token")) == 2
    assert ring.ledger()[-1]["retried"] is True and ring.ledger()[-1]["minted"] == 2
    google.api_answers = [(200, {"rows": []})]
    assert _ga4(srv)["status"] == 200  # the rejected token was dropped, so this call mints afresh
    assert len(google.of("token")) == 3 and len(google.of("api")) == 3


def test_a_401_on_a_cached_token_is_cured_by_one_fresh_mint(srv, google, ring):
    _ga4(srv)
    google.api_answers = [(401, "expired"), (200, {"rows": []})]
    assert _ga4(srv) == {"status": 200, "data": {"rows": []}}
    assert len(google.of("token")) == 2 and len(google.of("api")) == 3


# --- what comes back -------------------------------------------------------------------------

def test_the_bearer_and_the_pagespeed_key_are_scrubbed_from_what_comes_back(srv, google, ring):
    google.api_answers = [(400, lambda rec: f"bad request {rec['headers']['authorization']}")]
    r = _ga4(srv)
    assert r["status"] == 400 and google.minted[0] not in r["error"]
    google.api_answers = [(400, lambda rec: f"bad key {rec['url']} {urllib.parse.quote(PSI_KEY)}")]
    r = _psi(srv)
    assert r["status"] == 400
    _assert_no_value(json.dumps(r), [PSI_KEY])
    google.api_answers = [(200, lambda rec: {"id": rec["url"], PSI_KEY: [PSI_KEY]})]
    _assert_no_value(json.dumps(_psi(srv)), [PSI_KEY])


def _b64(value: str, urlsafe: bool = False) -> str:
    raw = value.encode("utf-8")
    return (base64.urlsafe_b64encode(raw) if urlsafe else base64.b64encode(raw)).decode("ascii")


def test_a_base64_echo_of_the_bearer_or_the_key_is_scrubbed_too(srv, google, ring):
    """An answer that quotes the bearer or the PageSpeed key base64-encoded, padded or not."""
    google.api_answers = [(400, lambda rec: f"echo {_b64(_bearer(rec))} {_b64(_bearer(rec), True).rstrip('=')}")]
    r1 = _ga4(srv)
    google.api_answers = [(200, lambda rec: {"seen": [_b64(PSI_KEY), _b64(PSI_KEY, True).rstrip("=")]})]
    r2 = _psi(srv)
    assert r1["status"] == 400 and r2["status"] == 200
    _assert_no_value(json.dumps([r1, r2]), google.minted + [PSI_KEY])


def test_a_redirect_from_an_api_host_is_not_followed_and_is_scrubbed(srv, google, ring):
    google.api_answers = [(302, lambda rec: f"https://evil.example/?t={_bearer(rec)}")]
    r = _ga4(srv)
    assert r["status"] == 302 and "not followed" in r["note"]
    assert google.minted[0] not in json.dumps(r)
    assert len(google.of("api")) == 1


def test_mint_failures_say_what_to_do_and_carry_no_value(srv, google, ring):
    echo = " ".join(_secret_values())
    # The KeyRing reads 4 KiB of an error from the token endpoint, so this one quotes the key file
    # the call held, as an answer of Google's size would.
    google.token_answers = [("error", 400, json.dumps({"error": "invalid_grant", "error_description": GA4_JSON}))]
    r = _ga4(srv)
    assert r["oauth_error"] == "invalid_grant"
    assert "Google refused the service account's key (invalid_grant)" in r["error"]
    assert f"coreforged-mcp keyring add {GA4_NAME} --from-file" in r["error"] and "--grant dam --replace" in r["error"]
    google.token_answers = [("raise", urllib.error.URLError("refused " + echo))]
    r2 = _gsc(srv)
    assert r2["oauth_error"] == "URLError"
    _assert_no_value(json.dumps([r, r2]) + ring.ledger_text(), _secret_values())
    assert google.of("api") == []


def test_a_key_that_cannot_sign_is_refused_with_nothing_sent(srv, google, ring):
    broken = {**GA4_ACCOUNT, "private_key": "-----BEGIN PRIVATE KEY-----\nFAKE-SA-KEY-MARKER\n-----END PRIVATE KEY-----\n"}
    ring.write(store={**STORE, GA4_NAME: json.dumps(broken)})
    r = _ga4(srv)
    assert r["oauth_error"] == "unusable_key" and "can't sign" in r["error"]
    assert "FAKE-SA-KEY-MARKER" not in json.dumps(r) + ring.ledger_text()
    assert google.calls == []


@pytest.mark.parametrize("value", [
    json.dumps({"type": "authorized_user", "client_id": "s45-client", "client_secret": "S45-SECRET-MARKER",
                "refresh_token": "1//S45-REFRESH-MARKER"}),
    json.dumps({"installed": {"client_id": "x.apps.googleusercontent.com", "client_secret": "S45-SECRET-MARKER"}}),
    "S45-PLAIN-TOKEN-MARKER-0123456789",
])
def test_a_value_that_is_not_a_service_account_key_is_refused_unechoed(srv, google, ring, value):
    ring.write(store={**STORE, GA4_NAME: value})
    r = _ga4(srv)
    assert "is not a service account's JSON key, so nothing was sent" in r["error"]
    assert f"coreforged-mcp keyring add {GA4_NAME} --from-file" in r["error"]
    assert "MARKER" not in json.dumps(r) + ring.ledger_text()
    assert google.calls == []
    assert _denials(ring)[-1]["reason"] == "unusable_secret"


def test_no_value_reaches_a_result_the_ledger_a_log_or_an_error(srv, google, ring, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    results = []
    # A hostile answer quotes what its request carried, and the key material its call held.
    google.api_answers = [(400, lambda rec: f"echo {rec['headers'].get('authorization')} {GA4_JSON}")]
    results.append(_ga4(srv))
    google.api_answers = [(400, lambda rec: f"echo {rec['url']} {urllib.parse.quote(PSI_KEY)}")]
    results.append(_psi(srv))
    google.api_answers = [(200, lambda rec: {_bearer(rec): GA4_ACCOUNT["private_key"]})]
    results.append(_gsc(srv, name=GA4_NAME))
    google.api_answers = [("raise", urllib.error.URLError("failed " + " ".join(_secret_values())))]
    results += [_ga4(srv), _psi(srv)]
    srv._test_clock[0] += 10_000
    google.token_answers = [("error", 401, json.dumps({"error": "invalid_client", "error_description": GA4_JSON}))]
    results.append(_ga4(srv))
    assertions = [_form(t)["assertion"][0] for t in google.of("token")]
    captured = capsys.readouterr()
    shown = " ".join([json.dumps(results), ring.ledger_text(), ring.plain_files(), caplog.text,
                      captured.out, captured.err])
    _assert_no_value(shown, _secret_values() + google.minted + assertions)
    assert len(results) == 6 and len(google.minted) == 2


def test_calls_write_nothing_but_their_ledger_lines(srv, google, ring):
    """The token is cached in memory only: nothing new under the home or in the plugin's own
    folder, except the ledger's lines."""
    before, plugin_before = _snapshot(ring.home), _snapshot(PLUGIN)
    assert _ga4(srv)["status"] == 200
    assert _gsc(srv, name=GA4_NAME)["status"] == 200
    srv._test_clock[0] += 100
    assert _ga4(srv)["status"] == 200  # from the cache
    assert _psi(srv)["status"] == 200
    after = _snapshot(ring.home)
    changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
    assert changed == {str(Path(".coreforged") / "keyring" / LEDGER)}
    assert len(ring.ledger()) == 4
    assert _snapshot(PLUGIN) == plugin_before


# --- declarations, intake and the status check -----------------------------------------------

def _intake():
    spec = importlib.util.spec_from_file_location("_kr_s45_intake", PLUGIN / "cfkr_intake.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_intake_binds_each_dam_name_to_its_service_and_host(ring, tmp_path, capsys):
    ring.write(store={}, grants={}, manifest={})
    intake = _intake()
    for name, value, host, service in ((GA4_NAME, GA4_JSON, "oauth2.googleapis.com", "ga4"),
                                       (GSC_NAME, GSC_JSON, "oauth2.googleapis.com", "search-console"),
                                       (PSI_NAME, f"  {PSI_KEY}\n", "www.googleapis.com", "pagespeed")):
        source = tmp_path / f"{name}.json"
        source.write_text(value, encoding="utf-8")
        assert intake.main(["add", name, "--from-file", str(source), "--grant", "dam"]) == 0
        entry = json.loads((ring.dir / "secret_manifest.json").read_text(encoding="utf-8"))["secrets"][name]
        assert entry["service"] == service and entry["hosts"] == [host]
    out = capsys.readouterr()
    assert "bound to oauth2.googleapis.com (service ga4)" in out.out
    _assert_no_value(out.out + out.err + ring.plain_files(), _secret_values())
    grants = json.loads((ring.dir / "permissions.json").read_text(encoding="utf-8"))
    assert grants["dam"] == DAM_NAMES


@pytest.mark.parametrize("name,value,expected", [
    (GA4_NAME, json.dumps({"type": "authorized_user", "refresh_token": "1//S45-REFRESH-MARKER"}),
     "OAuth user credential"),
    (GA4_NAME, json.dumps({"installed": {"client_id": "S45MARKER.apps.googleusercontent.com"}}),
     "OAuth client's JSON"),
    (GSC_NAME, json.dumps({"type": "service_account", "client_email": "S45-MARKER@x.example"}),
     "service account's JSON key"),
    (GSC_NAME, "S45-NOT-JSON-MARKER", "service account's JSON key"),
    (PSI_NAME, "S45 MARKER with spaces", "Google Cloud API key"),
])
def test_intake_refuses_a_value_that_is_not_the_declared_form_unechoed(ring, tmp_path, capsys, name, value, expected):
    ring.write(store={}, grants={}, manifest={})
    source = tmp_path / "value.txt"
    source.write_text(value, encoding="utf-8")
    assert _intake().main(["add", name, "--from-file", str(source), "--grant", "dam"]) == 1
    out = capsys.readouterr()
    assert expected in out.err and "Nothing was stored" in out.err
    assert "MARKER" not in out.out + out.err


def test_a_near_miss_in_case_is_refused(ring, tmp_path, capsys):
    source = tmp_path / "key.json"
    source.write_text(GA4_JSON, encoding="utf-8")
    assert _intake().main(["add", "CF-GA4-Credentials", "--from-file", str(source), "--grant", "dam"]) == 1
    assert "differs from the declared name 'cf-ga4-credentials' only in case" in capsys.readouterr().err


@pytest.mark.parametrize("name", DAM_NAMES)
def test_no_cli_adapter_may_receive_a_dam_name(srv, name):
    assert "so no CLI adapter may receive it" in srv.declarations.protected(name)
    assert "so no CLI adapter may receive it" in srv.declarations.protected(name.upper())


def test_declared_name_states_reads_names_never_values(srv, ring, monkeypatch):
    ring.write(grants={"dam": [GA4_NAME], "pmm": [ADS_REFRESH, GSC_NAME]},
               manifest={k: v for k, v in MANIFEST.items() if k != PSI_NAME})
    monkeypatch.setattr(srv, "_get_secret", lambda n: pytest.fail("a value was read"))
    monkeypatch.setattr(srv, "_load_secrets", lambda: pytest.fail("the store was opened"))
    states = srv.declared_name_states([*DAM_NAMES, "not-declared", ADS_REFRESH.upper(), 42])
    assert states == {"caller": "dam", "names": {GA4_NAME: "granted", GSC_NAME: "not_granted",
                                                 PSI_NAME: "missing"},
                      "restart_needed": False, "stale_files": []}
    # A ring folder made after the gateway started holds files the running gateway doesn't read.
    monkeypatch.setattr(srv, "MANIFEST_PATH", str(PLUGIN / "cfkr_secret_manifest.json"))
    assert srv.declared_name_states([GA4_NAME])["restart_needed"] is True
