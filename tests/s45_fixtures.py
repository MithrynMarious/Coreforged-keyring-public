"""Shared pieces for the EPIC-BIAB-261 S-45 tests: Google at the KeyRing's two seams, a scratch
ring, service accounts whose RSA keys are made in memory, and the leak checks.

Nothing here contacts Google. FakeGoogle stands in for the token endpoint and the two API hosts
DAM uses; the tests swap it in for oauth_loopback.safe_urlopen (the token endpoint) and the
KeyRing server's safe_urlopen (the API hosts), and point the real opener and the http.client
connections at failures. Every value but the generated keys is an obvious marker.
"""
import base64
import hashlib
import http.client
import importlib
import importlib.util
import io
import json
import sys
import urllib.error
import urllib.parse
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "coreforged_mcp"
PLUGIN = SRC / "plugins" / "keyring"
DAM_DIR = SRC / "plugins" / "digital-analytics"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

KEYRING_MODULE = "_coreforged_plugin_keyring"  # where the gateway docks the KeyRing's server

# What each KeyRing module was called before its file took the cfkr_ prefix (EPIC-UPGRADEPATH-265
# S-14), each with the name that replaced it. A fixed record of the layout at 414a86a, the commit S-14
# renamed them from, never read from the folder: the 15 modules gateway 1.2.0 shipped but the one in
# KEYRING_REMOVED below, and adapters.google_analytics, which S-45 added after 1.2.0 and master already
# carries, so gateway 1.3.0 ships it under that name. The old names still resolve (cfkr_old_names), so DAM's
# code is refused them as well as the new ones. The adapter packages and their __init__ files kept their names.
KEYRING_RENAMED = {
    "agent_identity": "cfkr_agent_identity",
    "allowlist": "cfkr_allowlist",
    "cli_bridge": "cfkr_cli_bridge",
    "cli_policy": "cfkr_cli_policy",
    "crypto": "cfkr_crypto",
    "declarations": "cfkr_declarations",
    "hostbind_cli": "cfkr_hostbind_cli",
    "intake": "cfkr_intake",
    "keyring_paths": "cfkr_keyring_paths",
    "notes": "cfkr_notes",
    "oauth_loopback": "cfkr_oauth_loopback",
    "safe_http": "cfkr_safe_http",
    "server": "cfkr_server",
    "adapters.google_ads": "adapters.cfkr_google_ads",
    "adapters.google_analytics": "adapters.cfkr_google_analytics",
}
KEYRING_OLD_NAMES = frozenset(old for old in KEYRING_RENAMED if "." not in old)  # importable from the folder
# The KeyRing modules 414a86a had that the package no longer ships, by their name there: removed on purpose, not
# renamed, so no old name answers for them. The cloudsql CLI adapter (cli_adapters/cloudsql.py, later
# cli_adapters/cfkr_cloudsql.py) came out by the Magistrate's ruling of 2026-10-11 ("CloudSQL is city infrastructure
# not something we can rely on in a product"; EPIC-LAUNCHTRAIN-266 bullet S08g), and no shipped zip imports it.
KEYRING_REMOVED = frozenset({"cli_adapters.cloudsql"})

GA4_NAME = "cf-ga4-credentials"
GSC_NAME = "cf-gsc-credentials"
PSI_NAME = "cf-pagespeed-api-key"
ADS_REFRESH = "cf-gads-refresh-token"
DAM_NAMES = [GA4_NAME, GSC_NAME, PSI_NAME]

GA4_SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
GSC_SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWT_BEARER = "urn:ietf:params:oauth:grant-type:jwt-bearer"
LEDGER = "checkout_ledger.jsonl"


def _service_account(tag: str):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode("ascii")
    account = {
        "type": "service_account",
        "project_id": f"s45-{tag}-project",
        "private_key_id": f"s45{tag.upper()}PRIVATEKEYIDmarker0123",
        "private_key": pem,
        "client_email": f"dam-s45-{tag}@s45-{tag}-project.iam.gserviceaccount.com",
        "client_id": "104545454545454545454",
        # A key file names a token endpoint of its own. The KeyRing never uses it.
        "token_uri": "https://token.evil.example/token",
    }
    return account, key.public_key()


GA4_ACCOUNT, GA4_PUBLIC = _service_account("ga4")
GSC_ACCOUNT, GSC_PUBLIC = _service_account("gsc")
GA4_JSON = json.dumps(GA4_ACCOUNT)
GSC_JSON = json.dumps(GSC_ACCOUNT)
PSI_KEY = "AIzaS45pagespeedKEYmarker0123456789abc"
ADS_TOKEN = "1//0s45ADSrefreshMARKER-abcdefghijklmnop"
STORE = {GA4_NAME: GA4_JSON, GSC_NAME: GSC_JSON, PSI_NAME: PSI_KEY, ADS_REFRESH: ADS_TOKEN}
MANIFEST = {  # as intake writes them: each declared name bound to its one host
    GA4_NAME: {"service": "ga4", "hosts": ["oauth2.googleapis.com"]},
    GSC_NAME: {"service": "search-console", "hosts": ["oauth2.googleapis.com"]},
    PSI_NAME: {"service": "pagespeed", "hosts": ["www.googleapis.com"]},
    ADS_REFRESH: {"service": "google-oauth", "hosts": ["oauth2.googleapis.com"]},
}


def access(n: int) -> str:
    """The access token FakeGoogle mints the n-th time."""
    return f"ya29.s45ACCESSmarker-{n:02d}-zyxwvutsrq"


def pem_lines(account: dict) -> list[str]:
    return [ln for ln in account["private_key"].splitlines() if len(ln) >= 16 and "-----" not in ln]


def secret_values() -> list[str]:
    """Everything on the ring that must never come back: the key files whole, their keys and
    every PEM line, the key IDs, the PageSpeed key and the Google Ads token."""
    return [GA4_JSON, GSC_JSON, GA4_ACCOUNT["private_key"], GSC_ACCOUNT["private_key"],
            GA4_ACCOUNT["private_key_id"], GSC_ACCOUNT["private_key_id"], PSI_KEY, ADS_TOKEN,
            *pem_lines(GA4_ACCOUNT), *pem_lines(GSC_ACCOUNT)]


def forms(value: str) -> set[str]:
    """The forms a value could leak in: as it is, URL-encoded, JSON-escaped, and base64-encoded —
    whole (standard and URL-safe, padded or not), and the interior fragment for each of the three
    byte alignments, so a value encoded after a prefix (its bytes off the 3-byte boundary) is
    caught too."""
    raw = value.encode("utf-8")
    b64 = {base64.b64encode(raw).decode("ascii"), base64.urlsafe_b64encode(raw).decode("ascii")}
    embedded: set[str] = set()
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        for pre in range(3):
            blob = encode(b"\x00" * pre + raw).decode("ascii").rstrip("=")
            frag = blob[-(-pre * 8 // 6):(pre * 8 + len(raw) * 8) // 6]
            if len(frag) > 8:
                embedded.add(frag)
    return ({value, urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value), json.dumps(value)[1:-1]}
            | b64 | {form.rstrip("=") for form in b64} | embedded)


def assert_no_value(text: str, values) -> None:
    for value in values:
        for form in forms(value):
            assert form not in text, f"a value leaked: {value[:12]}..."


def _b64d(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def claims(assertion: str, public_key) -> dict:
    """The assertion's claims, after checking it is RS256 and signed by ``public_key``."""
    header, body, signature = assertion.split(".")
    public_key.verify(_b64d(signature), f"{header}.{body}".encode("ascii"),
                      padding.PKCS1v15(), hashes.SHA256())
    assert json.loads(_b64d(header)) == {"alg": "RS256", "typ": "JWT"}
    return json.loads(_b64d(body))


def form(record) -> dict:
    return urllib.parse.parse_qs(record["data"].decode("ascii"), strict_parsing=True)


def bearer(record) -> str:
    return record["headers"]["authorization"].split(" ", 1)[1]


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}


# --- Google, in this process -----------------------------------------------------------------

class Resp:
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


def http_error(url, status, body):
    body = body.encode("utf-8") if isinstance(body, str) else body
    return urllib.error.HTTPError(url, status, "x", {}, io.BytesIO(body))


class FakeGoogle:
    """The token endpoint and the two API hosts. Each records what it was sent and answers from a
    script, one answer per request, repeating the last. An API answer may be a callable that is
    handed the request's record, so a hostile answer can echo what it received."""

    # INTENT: code does make nine requests to Google's APIs in a full ingest (wb24 adds Search Console's page rows); check counted a ninth as a
    # loop; spec says (the Magistrate, 2026-11-25, "Yes, all three") ingest also pulls Search Console by page, so the cap moves to nine.
    LOOP_CAP = 9  # past this many requests to one kind of host, the test has found a loop
    API_HOSTS = ("analyticsdata.googleapis.com", "www.googleapis.com")

    def __init__(self):
        self.calls = []  # ("token" | "api", record), in order
        self.token_answers = [("ok", 3599)]
        self.api_answers = [(200, {"rows": []})]
        self.minted = []

    def of(self, kind):
        return [record for k, record in self.calls if k == kind]

    @staticmethod
    def _next(answers):
        return answers.pop(0) if len(answers) > 1 else answers[0]

    def safe_urlopen(self, req, timeout=30):
        host = urllib.parse.urlsplit(req.full_url).hostname
        record = {"url": req.full_url, "host": host, "method": req.get_method(), "data": req.data,
                  "headers": {k.lower(): v for k, v in req.header_items()}}
        kind = "token" if host == "oauth2.googleapis.com" else "api" if host in self.API_HOSTS else "other"
        self.calls.append((kind, record))
        if kind == "other":
            raise AssertionError(f"a request went to {host}")
        if len(self.of(kind)) > self.LOOP_CAP:
            raise AssertionError(f"the {kind} host was called in a loop")
        return self._token(req) if kind == "token" else self._api(req, record)

    def _token(self, req):
        answer = self._next(self.token_answers)
        if answer[0] == "ok":
            self.minted.append(access(len(self.minted) + 1))
            payload = {"access_token": self.minted[-1], "token_type": "Bearer"}
            if answer[1] is not None:
                payload["expires_in"] = answer[1]
            return Resp(200, json.dumps(payload).encode("utf-8"))
        if answer[0] == "error":
            raise http_error(req.full_url, answer[1], answer[2])
        if answer[0] == "raise":
            raise answer[1]
        return Resp(answer[1], b"", {"Location": "https://evil.example/token"})  # ("redirect", 302)

    def _api(self, req, record):
        status, payload = self._next(self.api_answers)
        if status == "raise":
            raise payload
        payload = payload(record) if callable(payload) else payload
        if 300 <= status < 400:
            return Resp(status, b"", {"Location": payload})
        if status >= 400:
            raise http_error(req.full_url, status, payload)
        return Resp(status, json.dumps(payload).encode("utf-8"))


class NoNetwork:
    def open(self, req, timeout=None):
        raise AssertionError("a request reached the real opener")


def no_connection(self, *a, **k):
    raise AssertionError("a connection was opened")


def guard_network(monkeypatch) -> FakeGoogle:
    """A FakeGoogle for the test to hand the KeyRing's seams, with the real opener and every
    http.client connection made to fail the test."""
    monkeypatch.setattr(importlib.import_module("cfkr_safe_http"), "_opener", NoNetwork())
    monkeypatch.setattr(http.client.HTTPConnection, "connect", no_connection)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", no_connection)
    return FakeGoogle()


def dock_keyring(monkeypatch, google: FakeGoogle, name: str = "_s45_docked_keyring"):
    """The KeyRing plugin's server, loaded fresh (after the scratch HOME, so its paths are the
    ring's) and docked where the gateway docks it, with both seams on ``google`` and a clock the
    test moves through server._test_clock."""
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "cfkr_server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    monkeypatch.setitem(sys.modules, KEYRING_MODULE, server)
    monkeypatch.setattr(server, "safe_urlopen", google.safe_urlopen)
    monkeypatch.setattr(server.oauth_loopback, "safe_urlopen", google.safe_urlopen)
    clock = [1000.0]
    monkeypatch.setattr(server, "_clock", lambda: clock[0])
    server._test_clock = clock
    return server


# --- the ring --------------------------------------------------------------------------------

class Ring:
    def __init__(self, home: Path, store_path: Path):
        self.home = home
        self.dir = home / ".coreforged" / "keyring"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.store_path = store_path

    def write(self, store=None, grants=None, manifest=None):
        """Replace the store, the grants and the manifest. The server reads all three on every call."""
        if store is not None:
            crypto = importlib.import_module("cfkr_crypto")
            self.store_path.write_text(crypto.encrypt_store(store), encoding="utf-8")
        if grants is not None:
            (self.dir / "permissions.json").write_text(json.dumps({**grants, "_default": []}), encoding="utf-8")
        if manifest is not None:
            (self.dir / "secret_manifest.json").write_text(json.dumps({"secrets": manifest}), encoding="utf-8")

    def ledger(self) -> list[dict]:
        p = self.dir / LEDGER
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []

    def ledger_text(self) -> str:
        p = self.dir / LEDGER
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def plain_files(self) -> str:
        """Every file in the ring but the encrypted store and its key."""
        crypto = importlib.import_module("cfkr_crypto")
        skip = {self.store_path.resolve(), Path(crypto._master_key_path()).resolve()}
        return "".join(p.read_text(encoding="utf-8", errors="replace") for p in self.dir.rglob("*")
                       if p.is_file() and p.resolve() not in skip)


def scratch_ring(monkeypatch, home: Path, caller: str = "dam") -> Ring:
    """A scratch HOME with an empty ring folder. The store goes by KEYRING_SECRET_STORE to a file
    of the test's own naming, inside that folder."""
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for var in ("KEYRING_DEFAULT_CALLER", "COREFORGED_PLUGINS", "COREFORGED_LOADOUT"):
        monkeypatch.delenv(var, raising=False)
    store = home / ".coreforged" / "keyring" / "ring-store.json"
    monkeypatch.setenv("KEYRING_SECRET_STORE", str(store))
    if caller is None:
        monkeypatch.delenv("COREFORGED_CALLER", raising=False)
    else:
        monkeypatch.setenv("COREFORGED_CALLER", caller)
    return Ring(home, store)


def s20_meter_ready(monkeypatch, home: Path, sites=("example.com",)) -> None:
    """For DAM's tests written before the licence meter (UPGRADEPATH-265 S-20): DAM is claimed here, the meter decides
    offline, the GA4 properties these tests name have a web stream in DAM's cache, and their site is already a known
    case. So a test's own count of requests, ledger lines and files under HOME is what it was before the meter."""
    from coreforged_mcp import cfmcp_email_on_file, cfmcp_identity, cfmcp_meter
    records = {"digital-analytics-manager": {"shard": "s20-fixture-shard-0123456789abcdef"}}
    monkeypatch.setattr(cfmcp_identity, "load_all_identities", lambda write_back=True: dict(records))
    monkeypatch.setattr(cfmcp_email_on_file, "load_email", lambda *a, **k: "buyer@example.com")

    def offline(url, body, timeout):
        raise OSError("tests never reach CoreForged")
    monkeypatch.setattr(cfmcp_meter, "_transport", offline)
    monkeypatch.setattr(cfmcp_meter, "_TRIED", {})
    cache = home / ".coreforged" / "dam" / "ga4_web_streams.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"properties": {p: ["https://example.com/"] for p in ("123", "123456789")}}),
                     encoding="utf-8")
    for site in sites:
        assert cfmcp_meter.admit("digital-analytics-manager", cfmcp_meter.Terms("website", 5), site).allowed
