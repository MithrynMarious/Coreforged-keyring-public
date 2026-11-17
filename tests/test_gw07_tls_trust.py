"""GW-07 (2026-11 product review): the KeyRing's one outbound door checks TLS through the operating system's
trust store, falls back to certifi, and builds its opener for each request, not at import.

The walk's fresh Windows PC failed every first request to a new host with a bare URLError, and the fix needed a
Claude Desktop restart because the opener was built once at import. These tests make no network call.
"""
import importlib.util
import re
import ssl
import sys
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "src" / "coreforged_mcp" / "plugins" / "keyring"


def _load(name="_gw07_safe_http"):
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "cfkr_safe_http.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def http():
    return _load()


class _RecordingContext:
    """Stands for the default context: records the bundle loaded on top of it."""

    def __init__(self):
        self.loaded = []

    def load_verify_locations(self, cafile=None, **_):
        self.loaded.append(cafile)


def _fake_truststore(monkeypatch):
    made = []

    class Context:
        def __init__(self, protocol=None):
            self.protocol = protocol
            made.append(self)

    monkeypatch.setitem(sys.modules, "truststore", types.SimpleNamespace(SSLContext=Context))
    return made


def _fake_certifi(monkeypatch, where="C:/certs/cacert.pem"):
    monkeypatch.setitem(sys.modules, "certifi", types.SimpleNamespace(where=lambda: where))
    return where


def test_the_operating_systems_verifier_is_asked_first(http, monkeypatch):
    made = _fake_truststore(monkeypatch)
    context = http._tls_context()
    assert made == [context]
    assert context.protocol == ssl.PROTOCOL_TLS_CLIENT


def test_without_truststore_the_certifi_bundle_is_added_to_the_default_context(http, monkeypatch):
    monkeypatch.setitem(sys.modules, "truststore", None)  # an import that fails, as where it isn't installed
    where = _fake_certifi(monkeypatch)
    default = _RecordingContext()
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: default)
    assert http._tls_context() is default
    assert default.loaded == [where]


def test_with_neither_the_default_context_stands_as_it_is(http, monkeypatch):
    monkeypatch.setitem(sys.modules, "truststore", None)
    monkeypatch.setitem(sys.modules, "certifi", None)
    default = _RecordingContext()
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: default)
    assert http._tls_context() is default
    assert default.loaded == []


def test_a_certifi_bundle_that_cant_be_read_leaves_the_default_context_usable(http, monkeypatch):
    monkeypatch.setitem(sys.modules, "truststore", None)

    def broken():
        raise OSError("no bundle")

    monkeypatch.setitem(sys.modules, "certifi", types.SimpleNamespace(where=broken))
    default = _RecordingContext()
    monkeypatch.setattr(ssl, "create_default_context", lambda *a, **k: default)
    assert http._tls_context() is default


def test_no_opener_is_built_when_the_module_is_imported(monkeypatch):
    built = []
    real = urllib.request.build_opener
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **k: built.append(a) or real(*a, **k))
    _load("_gw07_import_only")
    assert built == []


def test_every_request_builds_its_own_opener_and_context(http, monkeypatch):
    contexts = []
    monkeypatch.setattr(http, "_tls_context", lambda: contexts.append(object()) or contexts[-1])
    opened = []

    class Opener:
        def open(self, req, timeout=None):
            opened.append((req, timeout))
            return "response"

    built = []
    real = urllib.request.build_opener
    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **k: built.append(a) or Opener())
    assert http.safe_urlopen("first", timeout=7) == "response"
    assert http.safe_urlopen("second") == "response"
    assert len(built) == 2 and len(contexts) == 2 and contexts[0] is not contexts[1]
    assert opened == [("first", 7), ("second", 30)]
    assert real is not None


def test_the_opener_follows_no_redirect_and_carries_the_context(http, monkeypatch):
    context = ssl.create_default_context()
    monkeypatch.setattr(http, "_tls_context", lambda: context)
    opener = http._build_opener()
    assert any(isinstance(handler, http._NoRedirect) for handler in opener.handlers)
    https = [handler for handler in opener.handlers if isinstance(handler, urllib.request.HTTPSHandler)]
    assert len(https) == 1 and https[0]._context is context
    redirect = http._NoRedirect()
    assert redirect.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/") is None
    sentinel = object()
    assert redirect.http_error_302(None, sentinel, 302, "Found", {}) is sentinel


def test_the_module_still_has_the_one_opener_name_the_fixtures_swap(http):
    assert hasattr(http._opener, "open")  # tests/s45_fixtures.py replaces it with an object that has `open`


def test_a_certificate_that_couldnt_be_verified_is_told_apart_from_other_failures(http):
    cert = ssl.SSLCertVerificationError(1, "unable to get local issuer certificate")
    assert http.is_certificate_error(cert) is True
    assert http.is_certificate_error(urllib.error.URLError(cert)) is True
    assert http.is_certificate_error(urllib.error.URLError(ConnectionRefusedError())) is False
    assert http.is_certificate_error(urllib.error.URLError(ssl.SSLError("handshake failure"))) is False
    assert http.is_certificate_error(TimeoutError()) is False


def test_the_gateway_asks_for_truststore_with_a_version_floor():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'"truststore>=\d+(\.\d+)*"', text)
