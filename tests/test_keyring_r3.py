"""Round-3 final-Judge fixes for the product keyring plugin (KEYRING-220 S-65 r3).

Mirrors the City r3 properties that apply to this product:
- P2c private-key detection breadth (case, whitespace, PGP, BOM, unicode escapes,
  nested field, JWK 'd');
- P6a endpoint whitespace/control-char refusal and error-text scrubbing (a secret in
  an exception message must not travel out);
- P4 CGNAT/metadata SSRF (100.64/10, Alibaba 100.100.100.200) and the 64-char label;
- item 9 https-only on the caller-directed path;
- item 10 custom+wildcard refused at send time;
- P6b a malformed base_url is ledgered, not a 500;
- P8 keyring_list_available derives identity from the launch caller, not agent_id.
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
    spec = importlib.util.spec_from_file_location("_kr_r3_test", PLUGIN / "cfkr_server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# --- P2c: private-key detection matrix (module-level, no fixture) ---

@pytest.mark.parametrize("blob", [
    "-----BEGIN PRIVATE KEY-----\nMII",
    "-----begin private key-----\nMII",
    "-----Begin Private Key-----\nMII",
    "-----BEGIN\tPRIVATE KEY-----\nMII",
    "-----BEGIN PRIVATE  KEY-----\nMII",
    "-----BEGIN PGP PRIVATE KEY BLOCK-----\nlQ",
    "\ufeff" + json.dumps({"type": "service_account", "private_key": "-----BEGIN PRIVATE KEY-----\nx"}),
    '{"credentials":{"private_key":"\\u002d\\u002d\\u002d\\u002d\\u002dBEGIN PRIVATE KEY"}}',
    '{"Private_Key":"\\u002d\\u002d\\u002d\\u002d\\u002dBEGIN PRIVATE KEY"}',
    '{"kty":"RSA","n":"AQAB","e":"AQAB","d":"DUMMYd"}',
])
def test_private_key_variants_detected(blob):
    assert _load()._is_private_key_material(blob) is True


@pytest.mark.parametrize("blob", ["sk_live_plain_token", '{"note":"no key here"}', "", "AIza-plain"])
def test_non_private_key_values_pass(blob):
    assert _load()._is_private_key_material(blob) is False


# --- P4: SSRF ranges via _ssrf_error with a stubbed resolver ---

@pytest.mark.parametrize("ip", ["100.64.0.1", "100.100.100.200", "::ffff:127.0.0.1",
                                "::ffff:169.254.169.254", "198.18.0.1", "192.0.2.5"])
def test_ssrf_blocks_nonglobal(monkeypatch, ip):
    server = _load()
    monkeypatch.setattr(server, "_resolve_ips", lambda h: [ip])
    assert server._ssrf_error("host.test")


@pytest.mark.parametrize("ip", ["93.184.216.34", "2606:4700::1"])
def test_ssrf_allows_public(monkeypatch, ip):
    server = _load()
    monkeypatch.setattr(server, "_resolve_ips", lambda h: [ip])
    assert server._ssrf_error("host.test") is None


def test_long_label_fails_closed():
    # A DNS label over 63 chars raises UnicodeError from the idna codec; _resolve_ips
    # must swallow it and return [] rather than let it escape (item 8).
    server = _load()
    assert server._resolve_ips("a" * 64 + ".example.com") == []


# --- served fixture for the request-path properties ---

@pytest.fixture
def srv(monkeypatch, tmp_path):
    monkeypatch.delenv("COREFORGED_CALLER", raising=False)
    monkeypatch.delenv("KEYRING_DEFAULT_CALLER", raising=False)
    server = _load()
    secrets = {
        "acme-tok": "acme_plain",
        "acme-wild": "wild_plain",
        "leaky-tok": "line1\nline2-SECRETMARKER",
        "pub-secret": "pub_plain",
    }
    manifest = tmp_path / "secret_manifest.json"
    manifest.write_text(json.dumps({"secrets": {
        "acme-tok": {"service": "acme", "custom": True, "hosts": ["api.example.test"]},
        "acme-wild": {"service": "acme", "custom": True, "hosts": ["*.example.test"]},
        "leaky-tok": {"service": "acme", "custom": True, "hosts": ["api.example.test"]},
        "pub-secret": {"service": "github"},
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


# --- P6a: endpoint whitespace/control chars ---

@pytest.mark.parametrize("endpoint", ["a b", "a\nb", "a\tb", "a\x00b", "path\r\nHost: evil"])
def test_endpoint_forbidden_chars_refused(srv, endpoint):
    r = srv.keyring_authenticated_request(
        service="github", secret_name="pub-secret", endpoint=endpoint)
    assert "error" in r and _denied(srv, "pub-secret")
    assert srv._secrets["pub-secret"] not in json.dumps(r)


# --- P6a: an exception carrying a secret in a header is scrubbed ---

def test_header_exception_does_not_leak_secret(srv, monkeypatch):
    # A multi-line secret would make http.client raise ValueError whose message
    # echoes the header value; the catch-all must return only the class name.
    secret = srv._secrets["leaky-tok"]

    def _boom(req, timeout=30):
        raise ValueError(f"Invalid header value 'Bearer {secret}'")

    monkeypatch.setattr(srv, "safe_urlopen", _boom)
    r = srv.keyring_authenticated_request(
        service="acme", secret_name="leaky-tok",
        params={"base_url": "https://api.example.test"})
    assert "error" in r
    assert "SECRETMARKER" not in json.dumps(r)
    assert r["error"] == "Request failed (ValueError)."


# --- item 9: https required on the caller-directed path ---

def test_http_destination_refused(srv):
    r = srv.keyring_authenticated_request(
        service="acme", secret_name="acme-tok",
        params={"base_url": "http://api.example.test"})
    assert "error" in r and _denied(srv, "acme-tok")
    reasons = [d["reason"] for d in _denied(srv, "acme-tok")]
    assert "insecure_scheme" in reasons


# --- item 10: a custom secret bound to a wildcard is refused at send time ---

def test_custom_wildcard_binding_refused(srv):
    r = srv.keyring_authenticated_request(
        service="acme", secret_name="acme-wild",
        params={"base_url": "https://sub.example.test"})
    assert "error" in r and _denied(srv, "acme-wild")
    reasons = [d["reason"] for d in _denied(srv, "acme-wild")]
    assert "wildcard_custom" in reasons


# --- P6b: a malformed base_url is ledgered, not a 500 ---

def test_malformed_base_url_is_ledgered(srv):
    r = srv.keyring_authenticated_request(
        service="acme", secret_name="acme-tok",
        params={"base_url": "https://[bad"})
    assert "error" in r and _denied(srv, "acme-tok")
    reasons = [d["reason"] for d in _denied(srv, "acme-tok")]
    assert "bad_url" in reasons


# --- P4 integration: a bound host that resolves into CGNAT is refused ---

@pytest.mark.parametrize("ip", ["100.64.0.1", "100.100.100.200"])
def test_bound_host_resolving_to_cgnat_refused(srv, monkeypatch, ip):
    monkeypatch.setattr(srv, "_resolve_ips", lambda h: [ip])
    r = srv.keyring_authenticated_request(
        service="acme", secret_name="acme-tok",
        params={"base_url": "https://api.example.test"})
    assert "error" in r and _denied(srv, "acme-tok")
    reasons = [d["reason"] for d in _denied(srv, "acme-tok")]
    assert "ssrf" in reasons


# --- P8: keyring_list_available takes identity from the launch caller ---

@pytest.fixture
def restricted(monkeypatch, tmp_path):
    monkeypatch.delenv("COREFORGED_CALLER", raising=False)
    monkeypatch.delenv("KEYRING_DEFAULT_CALLER", raising=False)
    server = _load()
    manifest = tmp_path / "secret_manifest.json"
    manifest.write_text(json.dumps({"secrets": {
        "pub-secret": {"service": "github", "description": "public"},
        "admin-only": {"service": "github", "description": "secret"},
    }}), encoding="utf-8")
    perms = tmp_path / "permissions.json"
    # The launch default ('default') may see only pub-secret; _admin may see all.
    perms.write_text(json.dumps({"default": ["pub-secret"], "_admin": ["*"], "_default": []}),
                     encoding="utf-8")
    monkeypatch.setattr(server, "MANIFEST_PATH", str(manifest))
    monkeypatch.setattr(server, "PERMISSIONS_PATH", str(perms))
    return server


def test_list_available_ignores_admin_claim(restricted):
    # agent_id='_admin' must not expand the listing beyond the launch caller's grants.
    r = restricted.keyring_list_available(agent_id="_admin")
    assert "admin-only" not in r["available_secrets"]
    assert set(r["available_secrets"]) == {"pub-secret"}
    assert r["agent"] == "default"


def test_list_available_bound_to_launch_caller(restricted, monkeypatch):
    # Setting the launch caller to _admin is the only way to get the full listing.
    monkeypatch.setenv("COREFORGED_CALLER", "_admin")
    r = restricted.keyring_list_available()
    assert set(r["available_secrets"]) == {"pub-secret", "admin-only"}


# --- item 11: the shipped binding CLI (no more hand-editing the manifest) ---

def _load_cli():
    spec = importlib.util.spec_from_file_location("_kr_r3_cli", PLUGIN / "cfkr_hostbind_cli.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _a_person_answers(monkeypatch, name):
    """The person at the console: a bind asks for the key's name, and the stand-in types it."""
    import cfkr_intake  # on the path once the module above has loaded
    monkeypatch.setattr(cfkr_intake, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(cfkr_intake, "_console_answer", lambda prompt: name, raising=False)


@pytest.fixture
def manifest_path(tmp_path):
    p = tmp_path / "secret_manifest.json"
    p.write_text(json.dumps({"secrets": {
        "acme-tok": {"service": "acme"},
        "already-custom": {"service": "acme", "custom": True, "hosts": ["api.example.test"]},
    }}), encoding="utf-8")
    return p


def test_cli_custom_refuses_wildcard(manifest_path):
    cli = _load_cli()
    rc = cli.main(["--manifest", str(manifest_path), "bind", "acme-tok", "*.example.test", "--custom"])
    assert rc == 1
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert "hosts" not in doc["secrets"]["acme-tok"]  # nothing written on refusal


def test_cli_wildcard_refused_on_already_custom(manifest_path):
    cli = _load_cli()
    rc = cli.main(["--manifest", str(manifest_path), "bind", "already-custom", "*.example.test"])
    assert rc == 1


def test_cli_custom_opt_in_sets_flag_and_exact_host(manifest_path, monkeypatch):
    cli = _load_cli()
    _a_person_answers(monkeypatch, "acme-tok")
    rc = cli.main(["--manifest", str(manifest_path), "bind", "acme-tok", "api.example.test", "--custom"])
    assert rc == 0
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert doc["secrets"]["acme-tok"]["custom"] is True
    assert doc["secrets"]["acme-tok"]["hosts"] == ["api.example.test"]


def test_cli_bind_without_custom_does_not_set_flag(manifest_path, monkeypatch):
    cli = _load_cli()
    _a_person_answers(monkeypatch, "acme-tok")
    rc = cli.main(["--manifest", str(manifest_path), "bind", "acme-tok", "api.example.test"])
    assert rc == 0
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert "custom" not in doc["secrets"]["acme-tok"]
