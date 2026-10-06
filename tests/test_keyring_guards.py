"""KeyRing plugin request-path guards (KEYRING-220 S-64/S-65).

The customer keyring plugin binds a secret to its host and its caller, refuses
private-key material off the token-minting path, and refuses signing keys. These
tests load the plugin server by path over a temp manifest/permissions, stub the
secret store and DNS, and assert each guard.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "src" / "coreforged_mcp" / "plugins" / "keyring"


def _load():
    if str(PLUGIN) not in sys.path:
        sys.path.insert(0, str(PLUGIN))
    spec = importlib.util.spec_from_file_location("_kr_guard_test", PLUGIN / "cfkr_server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def srv(monkeypatch, tmp_path):
    monkeypatch.delenv("COREFORGED_CALLER", raising=False)
    monkeypatch.delenv("KEYRING_DEFAULT_CALLER", raising=False)
    server = _load()

    secrets = {
        "acme-token": "acme_plain",
        "polar-token": "polar_plain",
        "sb-key": "sb_plain",
        "pem-key": "-----BEGIN RSA PRIVATE KEY-----\nMII\n-----END RSA PRIVATE KEY-----\n",
        "sa-json": json.dumps({"type": "service_account", "private_key": "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----"}),
        "sign-key": "-----BEGIN OPENSSH PRIVATE KEY-----\nx\n-----END OPENSSH PRIVATE KEY-----\n",
    }
    manifest = tmp_path / "secret_manifest.json"
    manifest.write_text(json.dumps({"secrets": {
        "acme-token": {"service": "acme", "custom": True, "hosts": ["api.example.test"]},
        "polar-token": {"service": "polar"},
        "sb-key": {"service": "supabase", "custom": True, "hosts": ["*.supabase.co"]},
        "pem-key": {"service": "acme", "custom": True, "hosts": ["api.example.test"]},
        "sa-json": {"service": "acme", "custom": True, "hosts": ["api.example.test"]},
        "sign-key": {"service": "git-signing"},
    }}), encoding="utf-8")
    perms = tmp_path / "permissions.json"
    perms.write_text(json.dumps({"sofer@agentmail.to": ["*"], "default": ["*"], "_default": []}), encoding="utf-8")
    aliases = tmp_path / "caller_aliases.json"
    aliases.write_text(json.dumps({"aliases": {"claudecode": "sofer@agentmail.to"}}), encoding="utf-8")

    monkeypatch.setattr(server, "MANIFEST_PATH", str(manifest))
    monkeypatch.setattr(server, "PERMISSIONS_PATH", str(perms))
    monkeypatch.setattr(server, "_CALLER_ALIASES_PATH", str(aliases))
    monkeypatch.setattr(server, "LEDGER_PATH", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setattr(server, "_get_secret", lambda name: secrets.get(name))
    # Any request that reaches the network is a test bug; make it loud.
    import urllib.request

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true}'

    # Dispatch goes through safe_http.safe_urlopen now (S-65 r2); stub that seam.
    monkeypatch.setattr(server, "safe_urlopen", lambda req, timeout=30: _Resp())
    # DNS is external; stub only the resolver so the SSRF policy stays under test.
    # A literal IP resolves to itself; any test hostname resolves to a public IP.
    import ipaddress

    def fake_resolve(host):
        try:
            ipaddress.ip_address(host)
            return [host]
        except ValueError:
            return ["93.184.216.34"]

    monkeypatch.setattr(server, "_resolve_ips", fake_resolve)
    server._secrets = secrets
    return server


def _ledger(server):
    p = Path(server.LEDGER_PATH)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x]


def _denied(server, name):
    return [e for e in _ledger(server) if e.get("secret") == name and e.get("status") == "denied"]


def req(server, **kw):
    kw.setdefault("service", "acme")
    kw.setdefault("method", "GET")
    return server.keyring_authenticated_request(**kw)


class TestHole1BaseUrl:
    def test_known_service_ignores_caller_base_url(self, srv):
        r = req(srv, service="polar", secret_name="polar-token", endpoint="products",
                params={"base_url": "https://attacker.example"})
        assert "error" not in r and r.get("status") == 200


class TestHole2Binding:
    def test_custom_bound_host_allowed(self, srv):
        r = req(srv, service="acme", secret_name="acme-token", endpoint="ping",
                params={"base_url": "https://api.example.test"})
        assert "error" not in r

    def test_custom_unbound_host_refused(self, srv):
        r = req(srv, service="acme", secret_name="acme-token", endpoint="ping",
                params={"base_url": "https://attacker.example"})
        assert "error" in r and _denied(srv, "acme-token")

    def test_supabase_url_checked(self, srv):
        r = req(srv, service="supabase", secret_name="sb-key",
                params={"base_url": "https://attacker.example"})
        assert "error" in r and _denied(srv, "sb-key")

    def test_private_ip_blocked(self, srv):
        manifest = json.loads(Path(srv.MANIFEST_PATH).read_text(encoding="utf-8"))
        manifest["secrets"]["acme-token"]["hosts"] = ["127.0.0.1"]
        Path(srv.MANIFEST_PATH).write_text(json.dumps(manifest), encoding="utf-8")
        r = req(srv, service="acme", secret_name="acme-token",
                params={"base_url": "http://127.0.0.1"})
        assert "error" in r and _denied(srv, "acme-token")


class TestHole3Identity:
    def test_claiming_another_inbox_refused(self, srv):
        r = req(srv, service="polar", secret_name="polar-token", endpoint="products",
                agent_id="someone-else@agentmail.to")
        assert "error" in r and _denied(srv, "polar-token")

    def test_matching_claim_allowed(self, srv, monkeypatch):
        # Launch as claudecode (-> sofer@ via alias); a claim that agrees is fine.
        monkeypatch.setenv("COREFORGED_CALLER", "claudecode")
        r = req(srv, service="polar", secret_name="polar-token", endpoint="products",
                agent_id="sofer@agentmail.to")
        assert "error" not in r


class TestHole4PrivateKey:
    @pytest.mark.parametrize("name", ["pem-key", "sa-json"])
    def test_private_key_refused_on_generic_path(self, srv, name):
        r = req(srv, service="acme", secret_name=name, method="POST", endpoint="collect",
                params={"base_url": "https://api.example.test"})
        assert "error" in r and _denied(srv, name)


class TestS64Signing:
    def test_signing_key_never_leaves(self, srv):
        r = req(srv, service="polar", secret_name="sign-key", endpoint="products")
        assert "error" in r and "signing key" in r["error"] and _denied(srv, "sign-key")
