"""UPGRADEPATH-265 S-18 round 3: the judge's recheck of round 2 (cfmcp_meter).

- MEDIUM: the check-in takes the route verify-shard takes, through urllib's proxy lookup: the environment's
  HTTP(S)_PROXY and NO_PROXY, and on Windows its Internet Settings. One deadline still covers the whole call, through
  a proxy too, and a proxy's password goes the way urllib sends it.
- LOW: the TLS context the check-in uses verifies certificates and hostnames; and a 404 stops the new case as
  licence_refused even when the ledger can't keep the refusal.
- A call abandoned during its name lookup never connects: the lookup comes first.

The proxies and servers here listen on 127.0.0.1, on ports each test opens and closes, and every name lookup but
127.0.0.1's is a stub: nothing leaves the machine.
"""
import base64
import contextlib
import http.client
import os
import socket
import ssl
import threading
import time
import urllib.request

import pytest

from coreforged_mcp import cfmcp_docked, cfmcp_email_on_file, cfmcp_identity, cfmcp_meter
from test_up265_s18_admit import DAM, EMAIL, SHARD, SITES, T0, WEBSITES, FakeCoreForged

ENDPOINT = "http://checkin.example.invalid/functions/v1/license-check-in"
WORKER = "coreforged-meter-check-in"
REAL_GETADDRINFO = socket.getaddrinfo


@pytest.fixture(autouse=True)
def _never_the_network(monkeypatch):
    def refuse(url, body, timeout):
        raise AssertionError("a test reached for the network")

    monkeypatch.setattr(cfmcp_meter, "_transport", refuse, raising=False)
    monkeypatch.setattr(cfmcp_meter, "_TRIED", {}, raising=False)


@pytest.fixture(autouse=True)
def _no_proxy_from_this_machine(monkeypatch):
    """Each test sets its own proxies: neither this machine's environment nor its settings route a test."""
    for name in list(os.environ):
        if name.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(urllib.request, "getproxies_registry", lambda: {}, raising=False)
    monkeypatch.setattr(urllib.request, "proxy_bypass_registry", lambda host: False, raising=False)


@pytest.fixture
def names(monkeypatch):
    """The name lookup, stubbed: 127.0.0.1 as itself, the names a test maps to a local port, and no other."""
    mapped = {}

    def lookup(host, port, *args, **kwargs):
        if host in mapped:
            return REAL_GETADDRINFO("127.0.0.1", mapped[host], *args, **kwargs)
        if host == "127.0.0.1":
            return REAL_GETADDRINFO(host, port, *args, **kwargs)
        raise socket.gaierror(socket.EAI_NONAME, "no such name, in a test")

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    return mapped


@pytest.fixture
def claimed(monkeypatch):
    shards = {DAM: SHARD}
    monkeypatch.setattr(cfmcp_identity, "load_all_identities",
                        lambda write_back=True: {slug: {"shard": shard} for slug, shard in shards.items()})
    monkeypatch.setattr(cfmcp_email_on_file, "load_email", lambda: EMAIL)
    return shards


@pytest.fixture
def clock(monkeypatch):
    now = {"at": T0}
    monkeypatch.setattr(cfmcp_meter, "_now", lambda: now["at"])
    return now


def _http(status, body=b""):
    head = f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close"
    return (head + "\r\n\r\n").encode("ascii") + body


def _read_request(connection):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = connection.recv(65536)
        if not chunk:
            break
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = {key.strip().lower(): value.strip() for key, _, value in (line.partition(":") for line in lines[1:])}
    while len(body) < int(headers.get("content-length", "0")):
        chunk = connection.recv(65536)
        if not chunk:
            break
        body += chunk
    return lines[0], headers, body


class _Served:
    """One connection on 127.0.0.1: it keeps the request it was sent and sends ``answer(request)``, at once or a byte
    every ``trickle`` seconds, for at most 6 s."""

    def __init__(self, answer, trickle=0.0):
        self.answer, self.trickle, self.requests = answer, trickle, []
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.listener.settimeout(6.0)
        self.port = self.listener.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        with contextlib.suppress(OSError):
            connection, _ = self.listener.accept()
            with connection:
                connection.settimeout(6.0)
                request = _read_request(connection)
                self.requests.append(request)
                response = self.answer(request)
                if not self.trickle:
                    connection.sendall(response)
                    return
                stop = time.monotonic() + 6.0
                for byte in response:
                    if time.monotonic() > stop:
                        break
                    connection.sendall(bytes([byte]))
                    time.sleep(self.trickle)


@contextlib.contextmanager
def served(answer, trickle=0.0):
    server = _Served(answer, trickle)
    try:
        yield server
    finally:
        server.listener.close()
        server.thread.join(8)


def _workers_end_within(seconds):
    end = time.monotonic() + seconds
    for thread in [t for t in threading.enumerate() if t.name == WORKER]:
        thread.join(max(0.0, end - time.monotonic()))
    return not [t for t in threading.enumerate() if t.name == WORKER and t.is_alive()]


# --- MEDIUM: the route verify-shard takes -----------------------------------------------------------------------

def test_with_http_proxy_set_the_check_in_goes_through_the_proxy(names, monkeypatch):
    with served(lambda request: _http(200, b'{"through": "the proxy"}')) as proxy:
        monkeypatch.setenv("HTTP_PROXY", proxy.url)
        assert cfmcp_meter._post(ENDPOINT, b'{"a": 1}', 3.0) == (200, b'{"through": "the proxy"}')
    ((line, headers, body),) = proxy.requests
    assert line == f"POST {ENDPOINT} HTTP/1.1" and body == b'{"a": 1}'
    assert headers["host"] == "checkin.example.invalid"


def test_admit_checks_in_through_the_proxy_and_coreforgeds_answer_rules(claimed, clock, names, monkeypatch):
    fake = FakeCoreForged()

    def forward(request):
        return _http(*fake(ENDPOINT, request[2], 5.0))

    with served(forward) as proxy:
        monkeypatch.setenv("HTTP_PROXY", proxy.url)
        monkeypatch.setattr(cfmcp_identity, "VERIFY_ENDPOINT", ENDPOINT.rsplit("/", 1)[0] + "/verify-shard")
        decision = cfmcp_meter.admit(DAM, WEBSITES, SITES[0], transport=cfmcp_meter._post)
    assert (decision.allowed, decision.reason, decision.source) == (True, "recorded", "coreforged")
    assert cfmcp_meter.status(DAM, WEBSITES).coreforged_count == 1


def test_no_proxy_sends_the_check_in_direct(names, monkeypatch):
    with served(lambda request: _http(200, b'{"via": "proxy"}')) as proxy, \
            served(lambda request: _http(200, b'{"via": "direct"}')) as endpoint:
        names["checkin.example.invalid"] = endpoint.port
        monkeypatch.setenv("HTTP_PROXY", proxy.url)
        monkeypatch.setenv("NO_PROXY", "checkin.example.invalid")
        assert cfmcp_meter._post(ENDPOINT, b"{}", 3.0) == (200, b'{"via": "direct"}')
    assert proxy.requests == [] and len(endpoint.requests) == 1


def test_a_loopback_endpoint_never_goes_through_a_proxy(names, monkeypatch):
    with served(lambda request: _http(200, b'{"via": "proxy"}')) as proxy, \
            served(lambda request: _http(200, b'{"via": "direct"}')) as endpoint:
        monkeypatch.setenv("HTTP_PROXY", proxy.url)
        assert cfmcp_meter._post(endpoint.url + "/functions/v1/license-check-in", b"{}", 3.0) \
            == (200, b'{"via": "direct"}')
    assert proxy.requests == [] and len(endpoint.requests) == 1


def test_a_trickling_proxy_still_ends_at_the_deadline_and_its_thread_ends(names, monkeypatch):
    with served(lambda request: _http(200, b"{}"), trickle=0.2) as proxy:
        monkeypatch.setenv("HTTP_PROXY", proxy.url)
        started = time.monotonic()
        with pytest.raises(OSError):  # TimeoutError among them
            cfmcp_meter._post(ENDPOINT, b"{}", 1.0)
        elapsed = time.monotonic() - started
        assert _workers_end_within(2.0)
    assert len(proxy.requests) == 1 and elapsed < 1.5


@pytest.mark.skipif(os.name != "nt", reason="Windows' Internet Settings")
def test_windows_proxy_settings_are_used_when_the_environment_names_none(names, monkeypatch):
    with served(lambda request: _http(200, b'{"via": "settings"}')) as proxy:
        monkeypatch.setattr(urllib.request, "getproxies_registry", lambda: {"http": proxy.url, "https": proxy.url})
        assert cfmcp_meter._post(ENDPOINT, b"{}", 3.0) == (200, b'{"via": "settings"}')
    assert len(proxy.requests) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows' Internet Settings")
def test_windows_proxy_bypass_list_sends_the_check_in_direct(names, monkeypatch):
    with served(lambda request: _http(200, b'{"via": "settings"}')) as proxy, \
            served(lambda request: _http(200, b'{"via": "direct"}')) as endpoint:
        names["checkin.example.invalid"] = endpoint.port
        monkeypatch.setattr(urllib.request, "getproxies_registry", lambda: {"http": proxy.url})
        monkeypatch.setattr(urllib.request, "proxy_bypass_registry", lambda host: host == "checkin.example.invalid")
        assert cfmcp_meter._post(ENDPOINT, b"{}", 3.0) == (200, b'{"via": "direct"}')
    assert proxy.requests == []


def test_a_proxy_that_needs_a_password_gets_the_one_in_its_address(names, monkeypatch):
    with served(lambda request: _http(200, b"{}")) as proxy:
        monkeypatch.setenv("HTTP_PROXY", proxy.url.replace("http://", "http://user:secret@"))
        assert cfmcp_meter._post(ENDPOINT, b"{}", 3.0) == (200, b"{}")
    ((_line, headers, _body),) = proxy.requests
    assert headers["proxy-authorization"] == "Basic " + base64.b64encode(b"user:secret").decode("ascii")


def test_a_proxy_asking_for_a_password_it_was_not_given_is_an_answer_coreforged_could_not_give(names, monkeypatch):
    with served(lambda request: _http(407, b"")) as proxy:
        monkeypatch.setenv("HTTP_PROXY", proxy.url)
        status, _body = cfmcp_meter._post(ENDPOINT, b"{}", 3.0)
    assert status == 407 and len(proxy.requests) == 1
    assert cfmcp_meter._read_answer(status, b"", True) == (None, "http_407")


# --- LOW: the TLS context, and the 404 --------------------------------------------------------------------------

def test_the_check_in_verifies_certificates_and_hostnames(names, monkeypatch):
    seen = []

    class Recording(http.client.HTTPSConnection):
        def __init__(self, *args, **kwargs):
            seen.append(kwargs.get("context"))
            raise OSError("recorded, and never connected")

    monkeypatch.setattr(http.client, "HTTPSConnection", Recording)
    with pytest.raises(OSError):
        cfmcp_meter._post("https://checkin.example.invalid/functions/v1/license-check-in", b"{}", 2.0)
    (context,) = seen
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True


def test_a_404_stops_the_new_case_even_when_the_ledger_cannot_keep_the_refusal(claimed, clock, monkeypatch):
    fake = FakeCoreForged()
    cfmcp_meter.admit(DAM, WEBSITES, SITES[0], transport=fake)
    fake.script = [(404, b'{"error":"check_in_refused"}')]
    monkeypatch.setattr(cfmcp_docked, "_LOCK_WAIT", 0.2)
    with cfmcp_docked._lock_beside(cfmcp_meter.ledger_path(DAM)):
        stopped = cfmcp_meter.admit(DAM, WEBSITES, SITES[1], transport=fake)
    assert (stopped.allowed, stopped.reason, stopped.stop) == (False, "licence_refused", "licence_refused")


# --- an abandoned call never connects ---------------------------------------------------------------------------

def test_a_call_abandoned_during_its_name_lookup_never_connects(monkeypatch):
    listener = socket.create_server(("127.0.0.1", 0))
    port, released = listener.getsockname()[1], threading.Event()

    def stalled(host, port_, *args, **kwargs):
        released.wait(3)  # the lookup answers only after the call is abandoned
        return REAL_GETADDRINFO("127.0.0.1", port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", stalled)
    try:
        with pytest.raises(OSError):
            cfmcp_meter._post(ENDPOINT, b"{}", 0.3)
        released.set()
        assert _workers_end_within(2.0)
        listener.settimeout(0.5)
        with pytest.raises(TimeoutError):  # nobody connected
            listener.accept()
    finally:
        listener.close()
