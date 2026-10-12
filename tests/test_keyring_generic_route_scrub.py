"""A host that sends the key back doesn't put it in the agent's conversation.

keyring_authenticated_request's generic route returns what the host answers: the parsed body of a 2xx, the
first 500 characters of an error body, and a redirect's Location. Each is scrubbed of the key before it comes
back: in the forms a host may hand it back in (as is, JSON-escaped, URL-encoded, base64) and, for Basic auth,
the exact header value the route sent. An error body is scrubbed before it is cut, so a key that straddles the
cut leaves no part of itself behind.

The host is a stand-in that answers in process, like httpbin's /headers or with an error or a redirect that
carries the key. No request leaves the test, and the key is made up.
"""
import base64
import importlib.util
import io
import json
import sys
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"

REDACTED = "***REDACTED***"
# Made up. It holds "/", "+" and a double quote, so its URL-encoded and JSON-escaped forms differ from it. Its length
# is 1 more than a multiple of 3, so the last characters of its Basic header carry the key's final bits.
KEY = 'zk_test/Ab+Cd"Ef9GhIjKlMnOpQrStUvWxYz'


def _forms(value):
    """The key as a host might hand it back."""
    raw = value.encode("utf-8")
    return {
        "plain": value,
        "JSON-escaped": json.dumps(value)[1:-1],
        "URL-encoded": urllib.parse.quote(value, safe=""),
        "base64": base64.b64encode(raw).decode("ascii"),
        "URL-safe base64": base64.urlsafe_b64encode(raw).decode("ascii"),
    }


FORMS = _forms(KEY)


def _strings(obj):
    """Every string in a result, dictionary keys included."""
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for key, value in obj.items():
            yield from _strings(key)
            yield from _strings(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _strings(value)


def _assert_key_redacted(result):
    """No form of the key is in the result, and the redaction is: the echo did not just go missing."""
    strings = list(_strings(result))
    leaked = [name for name, form in FORMS.items() if any(form in s for s in strings)]
    assert not leaked, f"the key came back in these forms: {leaked}"
    assert any(REDACTED in s for s in strings), f"{REDACTED} is nowhere in the result"


def _headers(pairs):
    return {name.lower(): value for name, value in pairs}


def _load():
    if str(PLUGIN) not in sys.path:
        sys.path.insert(0, str(PLUGIN))
    spec = importlib.util.spec_from_file_location("_kr_generic_scrub_test", PLUGIN / "cfkr_server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Reply:
    """What safe_urlopen hands back: a status, a body and the headers a redirect needs."""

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


def _http_error(status, body):
    return urllib.error.HTTPError("https://echo.example.com/headers", status, "x", {}, io.BytesIO(body.encode("utf-8")))


class Host:
    """The destination. It keeps each request it is sent and, unless a test sets `answer`, answers like httpbin's
    /headers: the headers it was sent, back as JSON. An answer may be a reply, or an error to raise."""

    def __init__(self):
        self.requests = []
        self.answer = self._echo

    @staticmethod
    def _echo(req):
        return Reply(200, json.dumps({"headers": dict(req.header_items())}).encode("utf-8"))

    def __call__(self, req, timeout=30):
        self.requests.append(req)
        outcome = self.answer(req)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.fixture
def host():
    return Host()


@pytest.fixture
def srv(monkeypatch, tmp_path, host):
    monkeypatch.delenv("COREFORGED_CALLER", raising=False)
    monkeypatch.delenv("KEYRING_DEFAULT_CALLER", raising=False)
    server = _load()
    secrets = {"echo-key": KEY, "gh-key": KEY}
    manifest = tmp_path / "secret_manifest.json"
    manifest.write_text(json.dumps({"secrets": {
        "echo-key": {"service": "echo", "custom": True, "hosts": ["echo.example.com"]},
        "gh-key": {"service": "github"},
    }}), encoding="utf-8")
    perms = tmp_path / "permissions.json"
    perms.write_text(json.dumps({"default": ["*"], "_default": []}), encoding="utf-8")
    monkeypatch.setattr(server, "MANIFEST_PATH", str(manifest))
    monkeypatch.setattr(server, "PERMISSIONS_PATH", str(perms))
    monkeypatch.setattr(server, "LEDGER_PATH", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setattr(server, "_get_secret", lambda name: secrets.get(name))
    monkeypatch.setattr(server, "_resolve_ips", lambda h: ["93.184.216.34"])
    monkeypatch.setattr(server, "safe_urlopen", host)
    return server


def _echo_request(srv, **params):
    """GET https://echo.example.com/headers with the custom secret that host is bound to."""
    return srv.keyring_authenticated_request(
        service="echo", secret_name="echo-key", endpoint="headers",
        params={"base_url": "https://echo.example.com", **params})


def test_a_bearer_key_the_host_echoes_back_is_redacted(srv, host):
    r = _echo_request(srv)

    assert r["status"] == 200 and "error" not in r
    assert _headers(host.requests[0].header_items())["authorization"] == f"Bearer {KEY}"
    assert _headers(r["data"]["headers"].items())["authorization"] == f"Bearer {REDACTED}"
    _assert_key_redacted(r)


def test_a_basic_header_the_host_echoes_back_is_redacted_whole(srv, host):
    encoded = base64.b64encode(f"{KEY}:".encode()).decode()
    r = _echo_request(srv, auth_type="basic")

    assert _headers(host.requests[0].header_items())["authorization"] == f"Basic {encoded}"
    # The header is not the key's own base64 with a suffix, so the key's forms alone would leave its last characters.
    assert base64.b64encode(KEY.encode()).decode().rstrip("=") not in encoded
    assert _headers(r["data"]["headers"].items())["authorization"] == f"Basic {REDACTED}"
    _assert_key_redacted(r)


def test_a_key_sent_in_a_named_header_and_echoed_back_is_redacted(srv, host):
    r = _echo_request(srv, auth_type="header", auth_header="X-Api-Key")

    assert _headers(host.requests[0].header_items())["x-api-key"] == KEY
    assert _headers(r["data"]["headers"].items())["x-api-key"] == REDACTED
    _assert_key_redacted(r)


def test_a_known_services_echoed_key_is_redacted(srv, host):
    r = srv.keyring_authenticated_request(service="github", secret_name="gh-key", endpoint="user")

    assert host.requests[0].full_url == "https://api.github.com/user"
    assert r["status"] == 200 and "error" not in r
    assert _headers(r["data"]["headers"].items())["authorization"] == f"Bearer {REDACTED}"
    _assert_key_redacted(r)


def test_an_error_body_is_scrubbed_before_it_is_cut_to_500_characters(srv, host):
    # The key starts at character 480, so a cut at 500 first would keep its first 20 characters.
    body = "x" * 480 + KEY + " is not accepted"
    host.answer = lambda req: _http_error(401, body)
    r = _echo_request(srv)

    assert r["status"] == 401
    assert len(r["error"]) == 500
    assert KEY[:9] not in r["error"]
    _assert_key_redacted(r)


def test_an_error_bodys_json_escaped_and_url_encoded_key_are_redacted(srv, host):
    body = ('{"error": "invalid key ' + json.dumps(KEY)[1:-1] + '", "docs": "https://docs.example.com/keys?value='
            + urllib.parse.quote(KEY, safe="") + '"}')
    host.answer = lambda req: _http_error(400, body)
    r = _echo_request(srv)

    assert r["status"] == 400
    assert r["error"] == ('{"error": "invalid key ***REDACTED***", '
                          '"docs": "https://docs.example.com/keys?value=***REDACTED***"}')
    _assert_key_redacted(r)


def test_a_redirects_location_is_scrubbed_and_the_redirect_is_not_followed(srv, host):
    location = "https://login.example.net/callback?token=" + urllib.parse.quote(KEY, safe="") + "&next=%2Fhome"
    host.answer = lambda req: Reply(302, headers={"Location": location})
    r = _echo_request(srv)

    assert len(host.requests) == 1
    assert r == {"status": 302,
                 "redirect": "https://login.example.net/callback?token=***REDACTED***&next=%2Fhome",
                 "note": "redirect not followed; credential not forwarded"}
    _assert_key_redacted(r)


def test_a_response_without_the_key_comes_back_as_the_host_sent_it(srv, host):
    # A near miss is not the key: its first 12 characters, and the key short of its last one.
    sent = {"ok": True, "count": 3, "ratio": 0.5, "none": None, "items": [{"name": "alpha"}, "beta", 7],
            "near": [KEY[:12], KEY[:-1]]}
    host.answer = lambda req: Reply(200, json.dumps(sent).encode("utf-8"))
    r = _echo_request(srv)

    assert r == {"status": 200, "data": sent}
