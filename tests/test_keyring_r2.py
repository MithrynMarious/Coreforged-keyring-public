"""Round-2 Judge fixes for the product keyring plugin (KEYRING-220 S-65 r2).

- #1 redirects: a 302 is not followed, so the credential never reaches a second host.
- #2 private-key material is refused on every path (this product ships no
  token-minting adapter — the GA4 path would otherwise send raw SA JSON as Bearer).
- #3 host binding is exact-or-`*.`, not a suffix match: 'example.com' must not
  authorise 'sub.example.com'.
- #4 the S-28 self-bootstrap is gone from agent_identity.resolve_caller.
"""
import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"


def _load():
    if str(PLUGIN) not in sys.path:
        sys.path.insert(0, str(PLUGIN))
    spec = importlib.util.spec_from_file_location("_kr_r2_test", PLUGIN / "cfkr_server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def srv(monkeypatch, tmp_path):
    monkeypatch.delenv("COREFORGED_CALLER", raising=False)
    monkeypatch.delenv("KEYRING_DEFAULT_CALLER", raising=False)
    server = _load()
    SA = json.dumps({"type": "service_account",
                     "private_key": "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----"})
    secrets = {"ga4-creds": SA, "sub-token": "tok"}
    manifest = tmp_path / "secret_manifest.json"
    manifest.write_text(json.dumps({"secrets": {
        "ga4-creds": {"service": "ga4"},
        "sub-token": {"service": "acme", "custom": True, "hosts": ["example.com"]},
    }}), encoding="utf-8")
    perms = tmp_path / "permissions.json"
    perms.write_text(json.dumps({"default": ["*"], "_default": []}), encoding="utf-8")
    monkeypatch.setattr(server, "MANIFEST_PATH", str(manifest))
    monkeypatch.setattr(server, "PERMISSIONS_PATH", str(perms))
    monkeypatch.setattr(server, "LEDGER_PATH", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setattr(server, "_get_secret", lambda n: secrets.get(n))
    monkeypatch.setattr(server, "_resolve_ips", lambda h: ["93.184.216.34"])
    server._secrets = secrets
    return server


def _denied(server, name):
    p = Path(server.LEDGER_PATH)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()
            if x and json.loads(x).get("secret") == name and json.loads(x).get("status") == "denied"]


def test_ga4_service_account_json_is_refused(srv):
    # The product has no minting adapter; SA JSON must not go out as a Bearer token.
    r = srv.keyring_authenticated_request(service="ga4", secret_name="ga4-creds", endpoint="x")
    assert "error" in r and _denied(srv, "ga4-creds")
    assert srv._secrets["ga4-creds"] not in json.dumps(r)


def test_binding_is_exact_not_suffix(srv):
    # sub-token is bound to example.com; a request to sub.example.com is refused.
    r = srv.keyring_authenticated_request(
        service="acme", secret_name="sub-token",
        params={"base_url": "https://sub.example.com"})
    assert "error" in r and _denied(srv, "sub-token")


def test_binding_exact_host_allowed(srv, monkeypatch):
    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true}'

    monkeypatch.setattr(srv, "safe_urlopen", lambda req, timeout=30: _Resp())
    r = srv.keyring_authenticated_request(
        service="acme", secret_name="sub-token",
        params={"base_url": "https://example.com"})
    assert "error" not in r


def test_host_matches_rejects_subdomain_unit():
    server = _load()
    assert server._host_matches("example.com", "example.com")
    assert not server._host_matches("sub.example.com", "example.com")
    assert server._host_matches("sub.example.com", "*.example.com")
    assert not server._host_matches("example.com", "*.example.com")


class TestNoSelfBootstrap:
    def test_resolve_caller_ignores_keyring_secrets(self):
        import cfkr_agent_identity as agent_identity
        # A claimed inbox with no token must not verify by borrowing a stored key.
        result = agent_identity.resolve_caller(
            agentmail_inbox="admin@agentmail.to",
            keyring_secrets={"agentmail_api_key": "stored-key", "AGENTMAIL_API_KEY": "stored-key"})
        assert result.method == agent_identity.VerifyMethod.UNVERIFIED


class TestRedirect:
    def _server(self):
        caught = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/start"):
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:%d/caught" % self.server._other)
                    self.end_headers()
                else:
                    caught.append(self.headers.get("Authorization"))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")

        return H, caught

    def test_302_is_not_followed(self, srv, monkeypatch):
        H, caught = self._server()
        s1 = HTTPServer(("127.0.0.1", 0), H)
        s2 = HTTPServer(("127.0.0.1", 0), H)
        s1._other = s2.server_address[1]
        s2._other = s1.server_address[1]
        for s in (s1, s2):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        try:
            monkeypatch.setattr(srv, "KNOWN_BASES", {"loop": f"http://127.0.0.1:{s1.server_address[1]}"})
            monkeypatch.setattr(srv, "_get_secret", lambda n: "super-secret")
            monkeypatch.setattr(srv, "_service_mints_tokens", lambda s: True)  # skip PK guard for a plain token
            r = srv.keyring_authenticated_request(service="loop", secret_name="ga4-creds", endpoint="start")
            assert caught == [], f"redirect followed; second host saw {caught}"
            assert r.get("status") in (301, 302, 303, 307, 308)
        finally:
            for s in (s1, s2):
                s.shutdown()
