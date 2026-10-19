"""The download call and the signed link's fetch, under caps (UNBOXING-228 S-16, route (a), bullet 3).

cfmcp_product_download asks the download service for a claimed product's package (request_download) and fetches it from
the signed link into a file (fetch_package). Every call here goes to a fake service on 127.0.0.1, an http.server in a
thread, with the module's URL and the scheme and host its link check allows pointed at it, and a guard fails any test
that reaches for another address. The fake answers as the live function does (coreforged-sites 4991bb1) and as the
upgrade that checks the email does (up265-web). Every shard, email, token and link is made up.

urllib finds no proxy on the machine these were written on. Where it finds one, the fixture gives the module the same
opener with ProxyHandler({}), so the fake is still reached directly.
"""
import ast
import dataclasses
import errno
import http.client
import http.server
import json
import logging
import re
import socket
import socketserver
import sys
import threading
import traceback
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from coreforged_mcp import cfmcp_identity as identity
from coreforged_mcp import cfmcp_product_download as dl
from coreforged_mcp import cfmcp_product_install as products

SHARD = "5e" * 32  # made up, 64 hex characters as the service wants
EMAIL = "leak.canary@example.test"  # made up
PRODUCT = "digital-analytics-manager"
TOKEN = "eyJtYWRlIjoidXAifQ.LEAKCANARY.c2lnbmVk"  # made up: the signed link's token
HOST = urllib.parse.urlsplit(identity.VERIFY_ENDPOINT).netloc
SIGNED_PATH = "/storage/v1/object/sign/product-downloads/coreforgedmcp-digital-analytics/per-buyer/0123456789abcdef.zip"
LINK = f"https://{HOST}{SIGNED_PATH}?token={TOKEN}&download=CoreforgedMCP_DigitalAnalytics_latest.zip"
PACKAGE = bytes(range(256)) * 300  # every byte value, and more than one chunk: a write in text mode would change it


def live_answer(link: str = LINK) -> dict:
    """A 200 as the live function (coreforged-sites 4991bb1) writes it."""
    return {"package_url": link, "guidebook_url": link, "expires_in": 300,
            "filename": "CoreforgedMCP_DigitalAnalytics_latest.zip",
            "guidebook_filename": "CoreforgedMCP_DigitalAnalytics_Guidebook.zip", "download_count": 3,
            "max_downloads": 10, "email_masked": "l***@e***.test", "encoded_files": 12}


def upgraded_answer(link: str = LINK) -> dict:
    """A 200 as the upgrade that checks the email (up265-web) writes it: downloads aren't limited, so it sends no
    max_downloads."""
    return {"package_url": link, "guidebook_url": link, "expires_in": 300,
            "filename": "CF_Digital_Analytics_Manager_V_0_1_4.zip", "download_count": 1,
            "email_masked": "l***@e***.test", "encoded_files": 12}


def without(key: str) -> dict:
    answer = live_answer()
    del answer[key]
    return answer


def changed(key: str, value) -> dict:
    return {**live_answer(), key: value}


# The refusals the gateway tells apart: the status, the body as the function writes it, and the code.
REFUSALS = {
    "shard_not_found": (404, {"error": "shard_not_found"}, "not_found"),
    "shard_email_mismatch": (404, {"error": "shard_email_mismatch"}, "email_mismatch"),
    "shard_revoked": (403, {"error": "shard_revoked"}, "revoked"),
    "download_limit_exceeded": (403, {"error": "download_limit_exceeded", "download_count": 10, "max_downloads": 10},
                                "download_limit"),
    "product_mismatch": (400, {"error": "product_mismatch", "detail": "Shard is for a different product"},
                         "bad_request"),
    "invalid_shard": (400, {"error": "invalid_shard", "detail": "Shard must be 64 hex characters"}, "bad_request"),
    "missing_product": (400, {"error": "missing_product"}, "bad_request"),
    "invalid_json": (400, {"error": "invalid_json"}, "bad_request"),
}

# Answers that are server_error: the status, the body, and the detail kept from it.
SERVER_ERRORS = {
    "405 method_not_allowed": (405, {"error": "method_not_allowed"}, "method_not_allowed"),
    "500 update_failed": (500, {"error": "update_failed"}, "update_failed"),
    "500 package_not_found": (500, {"error": "package_not_found", "detail": "No package at x/x-latest.zip"},
                              "package_not_found"),
    "500 zip_url_failed": (500, {"error": "zip_url_failed"}, "zip_url_failed"),
    "503 lookup_unavailable": (503, {"error": "lookup_unavailable"}, "lookup_unavailable"),
    "429 too_many_attempts": (429, {"error": "too_many_attempts"}, "too_many_attempts"),
    "403 edition_not_owned": (403, {"error": "edition_not_owned",
                                    "detail": "This license does not include that edition"}, "edition_not_owned"),
    "400 invalid_edition": (400, {"error": "invalid_edition", "detail": "Edition must be a whole number from 1"},
                            "invalid_edition"),
    "a known code under another status": (404, {"error": "shard_revoked"}, "shard_revoked"),
    "the platform's own 404": (404, {"code": "NOT_FOUND", "message": "Requested function was not found"}, None),
    "418 with no body": (418, b"", None),
    "502 in html": (502, b"<html><body>Bad Gateway</body></html>", None),
    "an error that echoes the shard": (500, {"error": SHARD}, None),
    "an error that echoes the email": (404, {"error": EMAIL}, None),
    "an error in prose": (400, {"error": "Invalid shard, see the docs"}, None),
}

# 200s that carry no ticket.
NOT_A_TICKET = {
    "not json": b"<html>Your download</html>",
    "not utf-8": b'{"package_url": "\xff"}',
    "a list": b"[]",
    "null": b"null",
    "no link": without("package_url"),
    "an empty link": changed("package_url", ""),
    "a link that isn't text": changed("package_url", 5),
    "no file name": without("filename"),
    "no masked email": without("email_masked"),
    "no count": without("download_count"),
    "no expiry": without("expires_in"),
    "the expiry as text": changed("expires_in", "300"),
    "a count that is true": changed("download_count", True),
    "a negative count": changed("download_count", -1),
    "a fractional count": changed("download_count", 1.5),
    "the limit as text": changed("max_downloads", "10"),
    "an error under 200": {"error": "shard_not_found"},
    "too long to be one": {**live_answer(), "padding": "x" * 70_000},
}


# --- the fake service -------------------------------------------------------------------------------------------------

class _Server(http.server.ThreadingHTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)  # HTTPServer's own looks up 127.0.0.1's name, which can take seconds
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        pass  # a client that hangs up mid-answer is part of several tests; the default prints a traceback


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass  # the request line holds the link's token, so the fake prints nothing

    def do_GET(self):
        self.server.fake.serve(self)

    do_POST = do_GET


@dataclasses.dataclass
class Seen:
    method: str
    path: str
    headers: dict
    body: bytes


class FakeService:
    """The download service and its Storage on 127.0.0.1. ``reply(handler)`` answers each request, and ``seen`` records
    each one. A reply that stalls waits on ``release``, which close() sets."""

    def __init__(self):
        self.reply = lambda handler: send(handler, 404)
        self.seen: list[Seen] = []
        self.release = threading.Event()
        self._server = _Server(("127.0.0.1", 0), _Handler)
        self._server.fake = self
        self.port = self._server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        # shutdown() waits for the loop's next poll, which is half a second by default, at every test's end
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def serve(self, handler):
        length = int(handler.headers.get("Content-Length") or 0)
        body = handler.rfile.read(length) if length else b""
        self.seen.append(Seen(handler.command, handler.path, dict(handler.headers.items()), body))
        self.reply(handler)

    def link(self, path: str = SIGNED_PATH) -> str:
        return f"{self.origin}{path}?token={TOKEN}&download=CF_Digital_Analytics_Manager_V_0_1_4.zip"

    def close(self):
        self.release.set()
        self._server.shutdown()
        self._server.server_close()


def send(handler, status: int, body: bytes = b"", headers: dict | None = None):
    handler.send_response(status)
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def answer(status: int, body):
    """A reply with ``body`` as the service writes it: a dict as JSON, bytes as they are."""
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    return lambda handler: send(handler, status, data, {"Content-Type": "application/json"})


def package(data: bytes = PACKAGE, framing: str = "length"):
    """A reply with ``data`` as Storage's body: with its Content-Length ("length"), read until the connection closes
    ("close"), or in chunks ("chunked")."""
    def reply(handler):
        if framing == "length":
            send(handler, 200, data, {"Content-Type": "application/zip"})
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "application/zip")
        handler.send_header(*(("Transfer-Encoding", "chunked") if framing == "chunked" else ("Connection", "close")))
        handler.end_headers()
        for start in range(0, len(data), 8192):
            piece = data[start:start + 8192]
            handler.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece) if framing == "chunked" else piece)
        if framing == "chunked":
            handler.wfile.write(b"0\r\n\r\n")
        handler.close_connection = True
    return reply


def endless(framing: str):
    """A reply that streams with no Content-Length until the client hangs up, or 64 MiB."""
    def reply(handler):
        handler.send_response(200)
        handler.send_header(*(("Transfer-Encoding", "chunked") if framing == "chunked" else ("Connection", "close")))
        handler.end_headers()
        piece = b"z" * 8192
        sent = 0
        try:
            while sent < 64 * 1024 * 1024:
                handler.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece) if framing == "chunked" else piece)
                sent += len(piece)
        except OSError:
            pass  # the client stopped reading and hung up
        handler.close_connection = True
    return reply


def head_only(service: FakeService, length: int):
    """A reply that declares ``length`` bytes and sends none: a fetch that waited for the body would time out."""
    def reply(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", str(length))
        handler.end_headers()
        service.release.wait(10)
    return reply


def cut_off(framing: str):
    """A reply whose body stops at 70,000 of PACKAGE's 76,800 bytes and whose connection then closes."""
    def reply(handler):
        handler.send_response(200)
        handler.send_header(*(("Content-Length", str(len(PACKAGE))) if framing == "length"
                              else ("Transfer-Encoding", "chunked")))
        handler.end_headers()
        handler.wfile.write(PACKAGE[:70_000] if framing == "length" else b"%x\r\n%s" % (len(PACKAGE), PACKAGE[:70_000]))
        handler.close_connection = True
    return reply


def redirect_to(location: str, status: int = 302):
    return lambda handler: send(handler, status, b"", {"Location": location})


def ticket_for(link: str) -> dl.Ticket:
    return dl.Ticket(link, 300, "CF_Digital_Analytics_Manager_V_0_1_4.zip", 1, None, "l***@e***.test")


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def refusal(call) -> dl.DownloadRefused:
    with pytest.raises(dl.DownloadRefused) as refused:
        call()
    return refused.value


@pytest.fixture(autouse=True)
def _nothing_reaches_past_127_0_0_1(monkeypatch):
    """No test reaches the real download service, or any address but the fake's."""
    connect = socket.create_connection

    def loopback_only(address, *args, **kwargs):
        if address[0] != "127.0.0.1":
            raise AssertionError(f"a test reached for {address[0]}")
        return connect(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", loopback_only)


@pytest.fixture
def reads(monkeypatch) -> list[int]:
    """The size of each piece of a body read through http.client, in order."""
    read = http.client.HTTPResponse.read
    taken = []

    def counted(self, amt=None):
        data = read(self, amt)
        taken.append(len(data))
        return data

    monkeypatch.setattr(http.client.HTTPResponse, "read", counted)
    return taken


@pytest.fixture
def service(monkeypatch):
    fake = FakeService()
    monkeypatch.setattr(dl, "DOWNLOAD_URL", f"{fake.origin}/functions/v1/generate-download-url")
    monkeypatch.setattr(dl, "_LINK_SCHEME", "http")
    monkeypatch.setattr(dl, "_LINK_HOST", f"127.0.0.1:{fake.port}")
    if urllib.request.getproxies():
        monkeypatch.setattr(dl, "_OPENER", urllib.request.build_opener(dl._NoRedirects(),
                                                                       urllib.request.ProxyHandler({})))
        monkeypatch.setattr(urllib.request, "_opener", urllib.request.build_opener(urllib.request.ProxyHandler({})))
    yield fake
    fake.close()


# --- where the call goes ----------------------------------------------------------------------------------------------

def test_the_download_service_is_verify_shards_neighbour_and_its_links_must_be_https_on_that_host():
    assert dl.DOWNLOAD_URL == identity.VERIFY_ENDPOINT.rsplit("/", 1)[0] + "/generate-download-url"
    assert (dl._LINK_SCHEME, dl._LINK_HOST, dl._LINK_PATH) == ("https", HOST, "/storage/v1/object/sign/")


def test_no_environment_variable_can_move_the_service_or_the_links_it_trusts():
    source = Path(dl.__file__).read_text(encoding="utf-8")
    assert "environ" not in source and "getenv" not in source


def test_the_module_imports_only_the_standard_library_and_the_gateways_own_modules():
    tree = ast.parse(Path(dl.__file__).read_text(encoding="utf-8"))
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    names |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    tops = {name.split(".")[0] for name in names}
    assert tops - set(sys.stdlib_module_names) == {"coreforged_mcp"}


def test_the_opener_follows_no_redirect():
    redirects = [h for h in dl._OPENER.handlers if isinstance(h, urllib.request.HTTPRedirectHandler)]
    assert [type(h) for h in redirects] == [dl._NoRedirects]


# --- the request ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("email, keys", [
    (None, {"shard", "product"}),
    ("", {"shard", "product"}),
    (EMAIL, {"shard", "product", "email"}),
], ids=["no email", "an empty email", "an email"])
def test_the_request_is_a_json_post_of_the_shard_and_product_with_the_email_only_when_one_is_given(service, email,
                                                                                                    keys):
    service.reply = answer(200, live_answer())
    dl.request_download(SHARD, PRODUCT, email, timeout=5)
    (seen,) = service.seen
    assert (seen.method, seen.path) == ("POST", "/functions/v1/generate-download-url")
    body = json.loads(seen.body)
    assert set(body) == keys
    assert (body["shard"], body["product"], body.get("email")) == (SHARD, PRODUCT, email or None)


def test_the_request_carries_exactly_the_headers_verify_shard_sends_content_type_and_no_key(service, monkeypatch):
    service.reply = answer(200, {"valid": True, "product": PRODUCT, "email_masked": "l***@e***.test"})
    monkeypatch.setattr(identity, "VERIFY_ENDPOINT", f"{service.origin}/functions/v1/verify-shard")
    identity.verify_shard(SHARD, timeout=5)
    service.reply = answer(200, live_answer())
    dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)
    verify, download = ({name.lower(): value for name, value in seen.headers.items()
                         if name.lower() != "content-length"} for seen in service.seen)
    assert download == verify
    assert download["content-type"] == "application/json"
    # what urllib and http.client add on their own, beside the one header the call sets
    assert set(download) == {"accept-encoding", "connection", "content-type", "host", "user-agent"}


def test_a_200_from_the_live_function_is_a_ticket_with_its_link_expiry_name_counts_and_masked_email(service):
    service.reply = answer(200, live_answer())
    ticket = dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)
    assert ticket == dl.Ticket(LINK, 300, "CoreforgedMCP_DigitalAnalytics_latest.zip", 3, 10, "l***@e***.test")


def test_a_200_from_the_upgrade_which_limits_no_downloads_is_a_ticket_with_no_limit(service):
    service.reply = answer(200, upgraded_answer())
    ticket = dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)
    assert ticket == dl.Ticket(LINK, 300, "CF_Digital_Analytics_Manager_V_0_1_4.zip", 1, None, "l***@e***.test")


def test_the_ticket_keeps_its_link_out_of_its_repr_and_str_and_cannot_be_changed(service):
    service.reply = answer(200, live_answer())
    ticket = dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)
    assert ticket.package_url == LINK
    for text in (repr(ticket), str(ticket), f"{ticket}"):
        assert LINK not in text and TOKEN not in text and "package_url" not in text, text
    with pytest.raises(dataclasses.FrozenInstanceError):
        ticket.package_url = "https://elsewhere.example/"


@pytest.mark.parametrize("status, body, code", REFUSALS.values(), ids=REFUSALS.keys())
def test_each_refusal_the_gateway_tells_apart_has_its_own_code_and_keeps_the_services_as_detail(service, status, body,
                                                                                                code):
    service.reply = answer(status, body)
    refused = refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5))
    assert (refused.code, refused.detail, str(refused)) == (code, body["error"], code)


@pytest.mark.parametrize("status, body, detail", SERVER_ERRORS.values(), ids=SERVER_ERRORS.keys())
def test_any_other_answer_is_a_server_error_and_keeps_only_a_code_shaped_detail(service, status, body, detail):
    service.reply = answer(status, body)
    refused = refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5))
    assert (refused.code, refused.detail, str(refused)) == ("server_error", detail, "server_error")


@pytest.mark.parametrize("body", NOT_A_TICKET.values(), ids=NOT_A_TICKET.keys())
def test_a_200_that_carries_no_ticket_is_a_server_error(service, body):
    service.reply = answer(200, body)
    assert refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)).code == "server_error"


def test_an_answer_with_no_end_is_read_no_further_than_64_kib_and_is_a_server_error(service, reads):
    service.reply = endless("chunked")
    assert refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)).code == "server_error"
    assert sum(reads) == 64 * 1024 + 1


def test_a_ticket_under_any_status_but_200_is_a_server_error(service):
    service.reply = answer(201, live_answer())
    assert refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)).code == "server_error"


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_from_the_service_is_a_server_error_and_is_not_followed(service, status):
    def reply(handler):
        if handler.command == "POST":
            redirect_to(f"{service.origin}/elsewhere", status)(handler)
        else:
            answer(200, live_answer())(handler)

    service.reply = reply
    assert refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)).code == "server_error"
    assert [seen.method for seen in service.seen] == ["POST"]


def test_a_closed_port_is_a_network_error(monkeypatch):
    monkeypatch.setattr(dl, "DOWNLOAD_URL", f"http://127.0.0.1:{closed_port()}/functions/v1/generate-download-url")
    assert refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)).code == "network_error"


def test_an_answer_that_never_comes_is_a_network_error_once_the_timeout_passes(service):
    service.reply = lambda handler: service.release.wait(10)
    assert refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=0.5)).code == "network_error"


def test_a_connection_closed_with_no_answer_is_a_network_error(service):
    service.reply = lambda handler: None
    assert refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)).code == "network_error"


def test_an_answer_cut_off_short_of_its_content_length_is_a_network_error(service):
    def reply(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "500")
        handler.end_headers()
        handler.wfile.write(json.dumps(live_answer()).encode()[:100])
        handler.close_connection = True

    service.reply = reply
    assert refusal(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5)).code == "network_error"


# --- the link check ---------------------------------------------------------------------------------------------------

GOOD_LINKS = {
    "the function's own shape": LINK,
    "the upgrade's shape": f"https://{HOST}/storage/v1/object/sign/product-downloads/coreforgedmcp-paid-media/"
                           f"per-buyer/fedcba9876543210-v0.1.0.zip?token={TOKEN}"
                           f"&download=CF_Paid_Media_Manager_V_0_1_0.zip",
    "the scheme and host in capitals": f"HTTPS://{HOST.upper()}{SIGNED_PATH}?token={TOKEN}",
}

BAD_LINKS = {
    "http": f"http://{HOST}{SIGNED_PATH}?token={TOKEN}",
    "another host": f"https://evil.example{SIGNED_PATH}?token={TOKEN}",
    "the host as a prefix": f"https://{HOST}.evil.example{SIGNED_PATH}?token={TOKEN}",
    "the host in the path": f"https://evil.example/{HOST}{SIGNED_PATH}?token={TOKEN}",
    "another project": f"https://abcdefghijklmnopqrst.supabase.co{SIGNED_PATH}?token={TOKEN}",
    "the storage subdomain": f"https://{HOST.replace('.supabase.', '.storage.supabase.')}{SIGNED_PATH}?token={TOKEN}",
    "a user": f"https://user@{HOST}{SIGNED_PATH}?token={TOKEN}",
    "a user and password": f"https://user:secret@{HOST}{SIGNED_PATH}?token={TOKEN}",
    "the host as the user": f"https://{HOST}@evil.example{SIGNED_PATH}?token={TOKEN}",
    "empty user-info": f"https://@{HOST}{SIGNED_PATH}?token={TOKEN}",
    "a port": f"https://{HOST}:8443{SIGNED_PATH}?token={TOKEN}",
    "the default port named": f"https://{HOST}:443{SIGNED_PATH}?token={TOKEN}",
    "a trailing dot": f"https://{HOST}.{SIGNED_PATH}?token={TOKEN}",
    "a public object": f"https://{HOST}/storage/v1/object/public/product-downloads/x.zip",
    "an object by key": f"https://{HOST}/storage/v1/object/product-downloads/x.zip",
    "a function": f"https://{HOST}/functions/v1/verify-shard",
    "the prefix without its slash": f"https://{HOST}/storage/v1/object/signed/x.zip?token={TOKEN}",
    "a path that climbs out": f"https://{HOST}/storage/v1/object/sign/../../../rest/v1/license_keys",
    "a path that climbs out, encoded": f"https://{HOST}/storage/v1/object/sign/%2e%2e/%2E%2E/public/x.zip",
    "a dot part": f"https://{HOST}/storage/v1/object/sign/./x.zip?token={TOKEN}",
    "a backslash": f"https://{HOST}\\@evil.example{SIGNED_PATH}?token={TOKEN}",
    "an encoded backslash": f"https://{HOST}/storage/v1/object/sign/..%5c..%5cpublic/x.zip",
    "a space": f"https://{HOST}/storage/v1/object/sign/a b.zip?token={TOKEN}",
    "a newline": f"https://{HOST}{SIGNED_PATH}?token={TOKEN}\n",
    "a tab in the host": f"https://{HOST[:5]}\t{HOST[5:]}{SIGNED_PATH}?token={TOKEN}",
    "a letter past ascii in the host": f"https://{HOST.replace('o', 'о', 1)}{SIGNED_PATH}?token={TOKEN}",
    "no scheme": f"//{HOST}{SIGNED_PATH}?token={TOKEN}",
    "no host": f"https:///storage/v1/object/sign/x.zip?token={TOKEN}",
    "a bracket left open": f"https://[{HOST}{SIGNED_PATH}?token={TOKEN}",
    "a file": "file:///C:/storage/v1/object/sign/x.zip",
    "empty": "",
    "not text": None,
}


@pytest.mark.parametrize("url", GOOD_LINKS.values(), ids=GOOD_LINKS.keys())
def test_the_link_check_passes_an_https_link_to_a_signed_storage_path_on_the_services_host(url):
    assert dl._check_link(url) is None


@pytest.mark.parametrize("url", BAD_LINKS.values(), ids=BAD_LINKS.keys())
def test_the_link_check_refuses_any_other_scheme_host_user_info_or_path(url):
    assert refusal(lambda: dl._check_link(url)).code == "bad_link"


# --- the fetch --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("framing", ["length", "close", "chunked"])
def test_a_whole_package_is_written_to_a_new_file_in_the_folder_and_its_path_returned(service, tmp_path, caplog,
                                                                                       framing):
    caplog.set_level(logging.INFO, logger="coreforged.products")
    service.reply = package(framing=framing)
    path = dl.fetch_package(ticket_for(service.link()), tmp_path, timeout=5)
    assert isinstance(path, Path) and path.parent == tmp_path
    assert re.fullmatch(r"_download-[0-9a-f]{8}\.zip", path.name), path.name
    assert path.read_bytes() == PACKAGE
    assert list(tmp_path.iterdir()) == [path]
    assert f"Fetched the package: {len(PACKAGE)} bytes" in caplog.text
    (seen,) = service.seen
    assert (seen.method, seen.path, seen.body) == ("GET", service.link()[len(service.origin):], b"")
    assert not {"authorization", "apikey", "cookie"} & {name.lower() for name in seen.headers}


@pytest.mark.parametrize("framing", ["length", "close", "chunked"])
def test_a_package_of_exactly_the_cap_is_written_and_one_byte_more_is_too_big(service, tmp_path, framing):
    service.reply = package(PACKAGE[:1000], framing)
    path = dl.fetch_package(ticket_for(service.link()), tmp_path, max_bytes=1000, timeout=5)
    assert path.read_bytes() == PACKAGE[:1000]
    path.unlink()
    service.reply = package(PACKAGE[:1001], framing)
    assert refusal(lambda: dl.fetch_package(ticket_for(service.link()), tmp_path, max_bytes=1000,
                                            timeout=5)).code == "too_big"
    assert list(tmp_path.iterdir()) == []


def test_a_content_length_over_the_cap_is_refused_before_any_of_the_body_is_read(service, tmp_path):
    service.reply = head_only(service, 1001)
    assert refusal(lambda: dl.fetch_package(ticket_for(service.link()), tmp_path, max_bytes=1000,
                                            timeout=3)).code == "too_big"
    assert list(tmp_path.iterdir()) == []


def test_with_no_cap_given_the_installs_own_applies_as_it_stands_when_the_fetch_runs(service, tmp_path, monkeypatch):
    service.reply = head_only(service, products.MAX_PACKAGE_BYTES + 1)
    assert refusal(lambda: dl.fetch_package(ticket_for(service.link()), tmp_path, timeout=3)).code == "too_big"
    monkeypatch.setattr(products, "MAX_PACKAGE_BYTES", 1000)
    service.reply = package(PACKAGE[:1001], "close")
    assert refusal(lambda: dl.fetch_package(ticket_for(service.link()), tmp_path, timeout=5)).code == "too_big"
    service.reply = package(PACKAGE[:1000], "close")
    assert dl.fetch_package(ticket_for(service.link()), tmp_path, timeout=5).read_bytes() == PACKAGE[:1000]


@pytest.mark.parametrize("framing", ["close", "chunked"])
def test_a_body_with_no_content_length_is_stopped_one_byte_past_the_cap_and_leaves_no_partial_file(service, tmp_path,
                                                                                                   reads, framing):
    service.reply = endless(framing)
    assert refusal(lambda: dl.fetch_package(ticket_for(service.link()), tmp_path, max_bytes=100_000,
                                            timeout=5)).code == "too_big"
    assert sum(reads) == 100_001
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_a_bad_link_and_is_never_followed_even_to_a_signed_path_on_the_same_host(service, tmp_path,
                                                                                               status):
    elsewhere = service.link("/storage/v1/object/sign/product-downloads/elsewhere.zip")

    def reply(handler):
        if handler.path.startswith(SIGNED_PATH):
            redirect_to(elsewhere, status)(handler)
        else:
            package()(handler)

    service.reply = reply
    assert refusal(lambda: dl.fetch_package(ticket_for(service.link()), tmp_path, timeout=5)).code == "bad_link"
    assert [seen.path.split("?")[0] for seen in service.seen] == [SIGNED_PATH]
    assert list(tmp_path.iterdir()) == []


def test_a_link_that_fails_the_check_is_refused_before_anything_is_asked_for(service, tmp_path):
    # the live link: https on the real host, where the fake's links are http on 127.0.0.1
    assert refusal(lambda: dl.fetch_package(ticket_for(LINK), tmp_path, timeout=5)).code == "bad_link"
    assert service.seen == [] and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("status", [204, 206, 400, 403, 404, 500, 503])
def test_any_other_status_from_storage_is_a_server_error_and_leaves_no_file(service, tmp_path, status):
    service.reply = answer(status, {"statusCode": str(status), "error": "InvalidJWT", "message": "jwt expired"})
    assert refusal(lambda: dl.fetch_package(ticket_for(service.link()), tmp_path, timeout=5)).code == "server_error"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("framing", ["length", "chunked"])
def test_a_body_cut_off_before_its_end_is_a_network_error_and_leaves_no_partial_file(service, tmp_path, framing):
    service.reply = cut_off(framing)
    assert refusal(lambda: dl.fetch_package(ticket_for(service.link()), tmp_path,
                                            timeout=5)).code == "network_error"
    assert list(tmp_path.iterdir()) == []


def test_a_body_that_stalls_is_a_network_error_once_the_timeout_passes_and_leaves_no_partial_file(service, tmp_path):
    def reply(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(PACKAGE)))
        handler.end_headers()
        handler.wfile.write(PACKAGE[:1000])
        service.release.wait(10)

    service.reply = reply
    assert refusal(lambda: dl.fetch_package(ticket_for(service.link()), tmp_path,
                                            timeout=0.5)).code == "network_error"
    assert list(tmp_path.iterdir()) == []


def test_a_closed_port_is_a_network_error_for_the_fetch_too(tmp_path, monkeypatch):
    port = closed_port()
    monkeypatch.setattr(dl, "_LINK_SCHEME", "http")
    monkeypatch.setattr(dl, "_LINK_HOST", f"127.0.0.1:{port}")
    link = f"http://127.0.0.1:{port}{SIGNED_PATH}?token={TOKEN}"
    assert refusal(lambda: dl.fetch_package(ticket_for(link), tmp_path, timeout=5)).code == "network_error"
    assert list(tmp_path.iterdir()) == []


class FillingDisk:
    """A file that takes ``room`` bytes, then fails each write as a full disk does."""

    def __init__(self, file, room: int):
        self.file, self.room = file, room

    def write(self, data: bytes) -> int:
        if len(data) > self.room:
            raise OSError(errno.ENOSPC, "No space left on device")
        self.room -= len(data)
        return self.file.write(data)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.file.close()


def test_a_disk_that_fills_during_the_fetch_raises_its_oserror_and_leaves_no_partial_file(service, tmp_path,
                                                                                         monkeypatch):
    monkeypatch.setattr(dl, "open", lambda *args, **kwargs: FillingDisk(open(*args, **kwargs), 70_000), raising=False)
    service.reply = package()
    with pytest.raises(OSError) as failed:
        dl.fetch_package(ticket_for(service.link()), tmp_path, timeout=5)
    assert failed.value.errno == errno.ENOSPC
    assert list(tmp_path.iterdir()) == []


def test_a_folder_that_is_not_there_raises_file_not_found_and_makes_nothing(service, tmp_path):
    service.reply = package()
    with pytest.raises(FileNotFoundError):
        dl.fetch_package(ticket_for(service.link()), tmp_path / "missing", timeout=5)
    assert list(tmp_path.iterdir()) == []


# --- what leaves the module -------------------------------------------------------------------------------------------

def test_a_made_up_shard_email_and_link_turn_up_in_no_log_output_or_exception_whatever_the_outcome(service, tmp_path,
                                                                                                  caplog, capsys,
                                                                                                  monkeypatch):
    caplog.set_level(logging.DEBUG)
    link = service.link()
    texts = []

    def attempt(call):
        try:
            result = call()
        except Exception as e:  # every outcome is kept, whatever it raised
            texts.extend([str(e), repr(e), repr(vars(e)), "".join(traceback.format_exception(e))])
        else:
            texts.extend([str(result), repr(result)])

    asks = [answer(200, live_answer(link)), answer(200, upgraded_answer(link)),
            *(answer(status, body) for status, body, _ in REFUSALS.values()),
            *(answer(status, body) for status, body, _ in SERVER_ERRORS.values()),
            *(answer(200, body) for body in NOT_A_TICKET.values()),
            redirect_to(f"{service.origin}/elsewhere?token={TOKEN}"), lambda handler: None]
    for reply in asks:
        service.reply = reply
        attempt(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5))
    fetches = [package(), package(framing="chunked"), head_only(service, 100_001), endless("close"),
               redirect_to(f"{service.origin}/elsewhere?token={TOKEN}"), answer(403, {"error": "InvalidJWT"}),
               cut_off("length"), lambda handler: None]
    for reply in fetches:
        service.reply = reply
        attempt(lambda: dl.fetch_package(ticket_for(link), tmp_path, max_bytes=100_000, timeout=5))
    attempt(lambda: dl.fetch_package(ticket_for(f"https://evil.example{SIGNED_PATH}?token={TOKEN}"), tmp_path))
    attempt(lambda: dl.fetch_package(ticket_for(LINK), tmp_path))
    monkeypatch.setattr(dl, "DOWNLOAD_URL", f"http://127.0.0.1:{closed_port()}/functions/v1/generate-download-url")
    attempt(lambda: dl.request_download(SHARD, PRODUCT, EMAIL, timeout=5))

    out, err = capsys.readouterr()
    logged = caplog.text + "".join(f"{r.getMessage()} {r.args!r} {r.exc_text}" for r in caplog.records)
    sent = service.seen[0].body.decode()
    assert SHARD in sent and EMAIL in sent and any(TOKEN in seen.path for seen in service.seen), "they went out"
    lines = {r.getMessage() for r in caplog.records if r.name == "coreforged.products"}
    spoken = re.compile(r"Download refused: [a-z_]+(?: \([a-z_]+\))?|Fetched the package: \d+ bytes"
                        r"|The download service sent a link to the package")
    assert all(spoken.fullmatch(line) for line in lines), sorted(lines)
    for code in ("not_found", "email_mismatch", "server_error", "network_error", "bad_link", "too_big"):
        assert f"Download refused: {code}" in logged, code
    for secret in (SHARD, EMAIL, TOKEN, link, LINK):
        assert secret not in logged and secret not in out and secret not in err, secret
        assert not [text for text in texts if secret in text], secret
