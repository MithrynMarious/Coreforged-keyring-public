"""GW-07, CipherWard's note 4 (2026-11-17): the real context, on each path, verifies certificates and host names.

tests/test_gw07_tls_trust.py fakes the context, so it shows which path a request takes and not what the path builds.
These tests build the real context on each path and check what it enforces. They also check that no two requests share
a context (truststore 0.10.1 turns a context's verification off during a handshake, with no lock: the module's
docstring has the lines), and send a request to a local server whose certificate no store trusts, which the real opener
has to refuse. Nothing here goes beyond this computer.

truststore isn't installed with every Python, so each case that needs it skips, with its reason, where it's missing.
The fallback cases turn truststore off for the test, so they run for real where it is installed too.
"""
import datetime
import importlib.util
import ipaddress
import ssl
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "src" / "coreforged_mcp" / "plugins" / "keyring"
NO_TRUSTSTORE = "truststore isn't installed here (pyproject.toml asks for it, so a buyer's install has it)"
PATHS = ("truststore", "fallback")


@pytest.fixture()
def door():
    spec = importlib.util.spec_from_file_location("_gw07_real_context_http", PLUGIN / "cfkr_safe_http.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _take(path, monkeypatch):
    """Send the context down ``path``: through truststore (the case skips where it isn't installed), or, with
    truststore made unimportable for the test, down the fallback."""
    if path == "truststore":
        pytest.importorskip("truststore", reason=NO_TRUSTSTORE)
    else:
        monkeypatch.setitem(sys.modules, "truststore", None)  # an import that fails, as where it isn't installed


def _enforces(context):
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def _https_handler(opener):
    return next(handler for handler in opener.handlers if isinstance(handler, urllib.request.HTTPSHandler))


def test_the_truststore_path_builds_truststores_context_and_it_enforces_verification(door):
    truststore = pytest.importorskip("truststore", reason=NO_TRUSTSTORE)
    context = door._tls_context()
    assert isinstance(context, truststore.SSLContext)
    _enforces(context)


def test_the_fallback_with_certifi_builds_a_real_context_that_enforces_verification(door, monkeypatch):
    pytest.importorskip("certifi", reason="certifi isn't installed here")
    _take("fallback", monkeypatch)
    context = door._tls_context()
    assert isinstance(context, ssl.SSLContext)
    _enforces(context)
    assert context.cert_store_stats()["x509_ca"] > 0  # certifi's bundle is in it


def test_the_fallback_without_certifi_builds_the_systems_context_and_it_enforces_verification(door, monkeypatch):
    _take("fallback", monkeypatch)
    monkeypatch.setitem(sys.modules, "certifi", None)
    context = door._tls_context()
    assert isinstance(context, ssl.SSLContext)
    _enforces(context)


@pytest.mark.parametrize("path", PATHS)
def test_the_opener_carries_a_real_context_that_enforces_verification(path, door, monkeypatch):
    _take(path, monkeypatch)
    _enforces(_https_handler(door._build_opener())._context)


@pytest.mark.parametrize("path", PATHS)
def test_two_requests_never_share_a_context(path, door, monkeypatch):
    _take(path, monkeypatch)
    first, second = (_https_handler(door._build_opener())._context for _ in range(2))
    assert first is not second


def _certificate_no_store_trusts(folder: Path):
    """A self-signed certificate for 127.0.0.1 and its key, as PEM files in ``folder``."""
    pytest.importorskip("cryptography", reason="cryptography isn't installed here")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(minutes=5))
                   .not_valid_after(now + datetime.timedelta(days=1))
                   .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                                  critical=False)
                   .sign(key, hashes.SHA256()))
    certificate_file, key_file = folder / "certificate.pem", folder / "key.pem"
    certificate_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return certificate_file, key_file


class _Answers(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # truststore checks the certificate after the handshake, so a refusing client leaves a closed connection


@pytest.fixture()
def untrusted_server(tmp_path):
    """The address of an HTTPS server on this computer whose certificate no store trusts."""
    certificate_file, key_file = _certificate_no_store_trusts(tmp_path)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(certificate_file), str(key_file))
    server = _QuietServer(("127.0.0.1", 0), _Answers)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"https://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize("path", PATHS)
def test_a_server_no_store_trusts_is_refused_on_each_path(path, door, untrusted_server, monkeypatch):
    _take(path, monkeypatch)
    with pytest.raises(urllib.error.URLError) as refused:
        door.safe_urlopen(urllib.request.Request(untrusted_server), timeout=10)
    assert isinstance(refused.value.reason, ssl.SSLCertVerificationError)
    assert door.is_certificate_error(refused.value)


def test_the_floor_is_the_one_the_magistrate_ruled():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"truststore>=0.10.1"' in text  # his word, 2026-11-17: the version CipherWard read and ran
