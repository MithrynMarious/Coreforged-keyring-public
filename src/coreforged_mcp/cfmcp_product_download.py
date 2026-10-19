"""A claimed product's package, asked for and fetched: the download service's answer, and the package it links to.

request_download asks the download service for the package of the product a claimed licence is for. It sends the
licence's shard and product, and the buyer's email when there is one, the way the gateway calls verify-shard: a JSON
POST with only a Content-Type header. The service answers with a Ticket, which holds a signed link to the buyer's own
copy of the package, good for a few minutes. Any other answer raises DownloadRefused, whose code says why.

fetch_package fetches the package from a ticket's link into a new file under a size cap and a deadline, and returns
the file's path. It fetches only a link of the download service's own: https, its host, and a signed Storage path, and
it follows no redirect. Its caller can stop it between chunks. Installing the file is the caller's job
(cfmcp_product_install), and so is removing it.

The shard, the email and the link are secrets: until it expires, the link hands the buyer's package to anyone who has
it. None of them is logged, printed or put in an exception's message, and a Ticket's repr leaves the link out. The log
holds codes and byte counts.
"""
import functools
import http.client
import io
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from coreforged_mcp import cfmcp_product_install
from coreforged_mcp.cfmcp_identity import VERIFY_ENDPOINT

log = logging.getLogger("coreforged.products")

# The download service sits beside verify-shard, and its links point at the same host's Storage.
DOWNLOAD_URL = urllib.parse.urljoin(VERIFY_ENDPOINT, "generate-download-url")
_LINK_SCHEME = "https"
_LINK_HOST = urllib.parse.urlsplit(VERIFY_ENDPOINT).netloc
_LINK_PATH = "/storage/v1/object/sign/"

# The service's answer is a few hundred bytes. A longer one isn't read past this, and is no ticket.
_MAX_ANSWER_BYTES = 64 * 1024
_CHUNK = 64 * 1024
# A whole fetch's limit: a 50 MiB package, the install's cap, still arrives in time at 0.7 Mbit/s, a slow line's pace.
FETCH_DEADLINE_S = 600
# A code as the service writes one. Only text of this shape is kept as a refusal's detail, so a detail never carries
# a shard, an email or a link, whatever an answer holds.
_SERVICE_CODE = re.compile(r"[a-z][a-z_]{0,47}")

# The refusals told apart, by status and the service's code. Every other answer is server_error.
_REFUSALS = {
    (404, "shard_not_found"): "not_found",
    (404, "shard_email_mismatch"): "email_mismatch",
    (403, "shard_revoked"): "revoked",
    (403, "download_limit_exceeded"): "download_limit",
    (400, "product_mismatch"): "bad_request",
    (400, "invalid_shard"): "bad_request",
    (400, "missing_product"): "bad_request",
    (400, "invalid_json"): "bad_request",
}


@dataclass(frozen=True)
class Ticket:
    """The download service's answer: a signed link to the buyer's copy of the package, good for ``expires_in``
    seconds; the file name the service gives the package; how many times it has been downloaded, and the most it may
    be (None when the service sets no limit); and the email on file, masked. The link is a secret, so repr() and str()
    leave it out."""
    package_url: str = field(repr=False)
    expires_in: int
    filename: str
    download_count: int
    max_downloads: int | None
    email_masked: str


class DownloadRefused(Exception):
    """A download that didn't happen. ``code`` says why (see request_download and fetch_package). ``detail`` is the
    service's own code for its answer when it gave one, such as "product_mismatch"; "deadline" or "stopped" for a fetch
    that ran out of time or that its caller stopped; and None otherwise. The message is the code alone, so it never
    carries the shard, the email or the link."""

    def __init__(self, code: str, detail: str | None = None):
        super().__init__(code)
        self.code = code
        self.detail = detail


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Leaves every redirect unfollowed, so it ends as an HTTPError with its 3xx status."""

    def http_error_302(self, req, fp, code, msg, headers):
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


class _Budget:
    """What one fetch may spend: ``timeout`` on any one socket wait, ``deadline_s`` on the whole fetch (None for no
    limit), and nothing more once ``should_stop`` answers True."""

    def __init__(self, timeout: float, deadline_s: float | None, should_stop: Callable[[], bool] | None):
        self._timeout = timeout
        self._end = None if deadline_s is None else time.monotonic() + deadline_s
        self._should_stop = should_stop
        self._cut = False  # the last wait was cut short to end at the deadline

    def wait(self) -> float:
        """The timeout for the next socket wait: ``timeout``, or the time left before the deadline when that is less.
        Once no time is left, it raises the deadline's refusal instead."""
        if self._end is None:
            return self._timeout
        left = self._end - time.monotonic()
        if left <= 0:
            raise _refused("network_error", "deadline")
        self._cut = left < self._timeout
        return min(self._timeout, left)

    def check(self) -> None:
        """Raise the refusal for a fetch its caller has stopped, or for one past its deadline."""
        if self._should_stop is not None and self._should_stop():
            raise _refused("network_error", "stopped")
        self.wait()

    def lost(self, error: BaseException) -> DownloadRefused:
        """The refusal for a fetch whose connection failed with ``error``: the deadline's once that has passed, or when
        the wait that timed out was one cut short to end at it, since a socket's timer can fire a moment early."""
        timed_out = isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)
        late = self._end is not None and (time.monotonic() >= self._end or (timed_out and self._cut))
        return _refused("network_error", "deadline" if late else None)


class _Paced(io.RawIOBase):
    """An answer's socket as http.client reads it, one receive at a time, with the socket's timeout set from the budget
    before each. So every read ends by the deadline, the status line's and the headers' included, and an answer that
    trickles in a byte at a time can't outlast it."""

    def __init__(self, sock, reader, budget: _Budget):
        super().__init__()
        self._sock, self._reader, self._budget = sock, reader, budget

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        self._sock.settimeout(self._budget.wait())
        return self._reader.readinto1(buffer)

    def close(self) -> None:
        if not self.closed:
            self._reader.close()
        super().close()


class _PacedResponse(http.client.HTTPResponse):
    """The answer to a fetch, read through _Paced."""

    def __init__(self, sock, *args, budget: _Budget, **kwargs):
        super().__init__(sock, *args, **kwargs)
        self.fp = io.BufferedReader(_Paced(sock, self.fp, budget))


class _Budgeted:
    """For an HTTP or HTTPS handler: a request that carries a budget, as fetch_package's does, gets an answer read
    through _Paced. Any other request opens as the handler always opens it."""

    def do_open(self, http_class, req, **http_conn_args):
        budget = getattr(req, "budget", None)
        if budget is not None:
            http_class = functools.partial(_budgeted_connection, http_class, budget)
        return super().do_open(http_class, req, **http_conn_args)


def _budgeted_connection(http_class, budget: _Budget, *args, **kwargs):
    connection = http_class(*args, **kwargs)
    connection.response_class = functools.partial(_PacedResponse, budget=budget)
    return connection


class _HTTPHandler(_Budgeted, urllib.request.HTTPHandler):
    pass


class _HTTPSHandler(_Budgeted, urllib.request.HTTPSHandler):
    pass


_OPENER = urllib.request.build_opener(_NoRedirects(), _HTTPHandler(), _HTTPSHandler())


def request_download(shard: str, product: str, email: str | None, *, timeout: float = 30.0) -> Ticket:
    """Ask the download service for the package of ``product``, the slug verify-shard gave the claimed licence whose
    shard is ``shard``. ``email``, the address the buyer bought with, goes with them when given; a service that doesn't
    check it ignores it. Returns the service's Ticket, or raises DownloadRefused with one of these codes:

    - not_found: no licence has the shard (404 shard_not_found).
    - email_mismatch: the shard and the email don't unlock a download together (404 shard_email_mismatch). A service
      that checks the email answers so for an unknown shard and a missing email too.
    - revoked: the licence isn't active (403 shard_revoked).
    - download_limit: the licence has used its downloads (403 download_limit_exceeded).
    - bad_request: the service refused the request itself (400 product_mismatch, invalid_shard, missing_product or
      invalid_json); ``detail`` says which.
    - server_error: any other answer: a 405, another 4xx, a 5xx, a redirect, or a 200 that isn't a ticket.
    - network_error: no whole answer: the service couldn't be reached, the connection was reset or cut off, or a
      connect or a read took longer than ``timeout`` seconds.
    """
    body = {"shard": shard, "product": product}
    if email:
        body["email"] = email
    request = urllib.request.Request(DOWNLOAD_URL, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    status, data = _post(request, timeout)
    answer = _json_object(data)
    ticket = _ticket(answer) if status == 200 else None
    if ticket is None:
        said = answer.get("error") if answer else None
        detail = said if isinstance(said, str) and _SERVICE_CODE.fullmatch(said) else None
        raise _refused(_REFUSALS.get((status, detail), "server_error"), detail)
    log.info("The download service sent a link to the package")
    return ticket


def fetch_package(ticket: Ticket, dest_dir: Path, *, max_bytes: int | None = None, timeout: float = 60.0,
                  deadline_s: float | None = FETCH_DEADLINE_S, should_stop: Callable[[], bool] | None = None) -> Path:
    """Fetch the package from ``ticket``'s link into a new file in ``dest_dir`` named _download-<8 hex>.zip, and return
    its path. ``max_bytes`` is the most the package may hold: the install's own cap, MAX_PACKAGE_BYTES, unless given.
    ``timeout`` bounds each socket wait: the connect, and each read. ``deadline_s`` bounds the whole fetch, or nothing
    when None: each wait is cut to the time left, and the fetch is refused once it has run out. ``should_stop``, when
    given, is asked before the fetch starts and before each chunk, and the fetch goes no further once it answers True.
    Raises DownloadRefused with one of these codes:

    - bad_link: the link isn't the download service's own (see _check_link), or it answers with a redirect, which is
      never followed.
    - too_big: the answer's Content-Length is over ``max_bytes``, refused before any of the body is read; or the body
      passed ``max_bytes`` as it came in, and the fetch stopped there.
    - server_error: a status other than 200.
    - network_error: no whole answer, as in request_download, or a body that ended short of its Content-Length. Its
      detail is "deadline" when the fetch passed ``deadline_s``, and "stopped" when ``should_stop`` answered True.

    ``dest_dir`` must exist. Once the file is made, a refusal or any other failure removes it, and a failure to write
    it raises its OSError. The caller installs the file and removes it.
    """
    _check_link(ticket.package_url)
    cap = cfmcp_product_install.MAX_PACKAGE_BYTES if max_bytes is None else max_bytes
    budget = _Budget(timeout, deadline_s, should_stop)
    budget.check()
    request = urllib.request.Request(ticket.package_url)
    request.budget = budget
    try:
        answer = _OPENER.open(request, timeout=budget.wait())
    except urllib.error.HTTPError as e:
        e.close()
        raise _refused("bad_link" if 300 <= e.code < 400 else "server_error") from None
    except (OSError, http.client.HTTPException) as e:  # URLError, a timeout, a reset
        raise budget.lost(e) from None
    with answer:
        if answer.status != 200:
            raise _refused("server_error")
        declared = _declared_length(answer)
        if declared is not None and declared > cap:
            raise _refused("too_big")
        path = Path(dest_dir) / f"_download-{secrets.token_hex(4)}.zip"
        # The buyer's own copy, so only the buyer's account may read it where the system has modes.
        out = open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))
        try:
            with out:
                written = _copy(answer, out, cap, budget)
            if declared is not None and written < declared:
                raise _refused("network_error")
        except BaseException:
            _discard(path)
            raise
    log.info("Fetched the package: %d bytes", written)
    return path


def _check_link(url: str) -> None:
    """Refuse a link that isn't the download service's own: https, no user-info, exactly its host (a port named in the
    link makes another host), and a path under its Storage's signed links. A link holding a space, a control character,
    a backslash or anything past ASCII is refused whole, and so is one whose path has a "." or ".." part, encoded or
    not."""
    if not isinstance(url, str) or not url.isascii() or any(ch <= " " or ch in "\\\x7f" for ch in url):
        raise _refused("bad_link")
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:  # a bracketed host that isn't one
        raise _refused("bad_link") from None
    path = urllib.parse.unquote(parts.path)
    segments = path.split("/")
    if (parts.scheme != _LINK_SCHEME or "@" in parts.netloc or parts.netloc.lower() != _LINK_HOST.lower()
            or not parts.path.startswith(_LINK_PATH) or "." in segments or ".." in segments or "\\" in path):
        raise _refused("bad_link")


def _refused(code: str, detail: str | None = None) -> DownloadRefused:
    """The refusal, logged with its code and the service's, and nothing of what was asked for."""
    if detail:
        log.warning("Download refused: %s (%s)", code, detail)
    else:
        log.warning("Download refused: %s", code)
    return DownloadRefused(code, detail)


def _post(request: urllib.request.Request, timeout: float) -> tuple[int, bytes]:
    """The service's status and its body, read to one byte past _MAX_ANSWER_BYTES at most."""
    try:
        try:
            answer = _OPENER.open(request, timeout=timeout)
        except urllib.error.HTTPError as e:  # a status other than 2xx, with the service's body
            answer = e
        with answer:
            declared = _declared_length(answer)
            data = answer.read(_MAX_ANSWER_BYTES + 1)
    except (OSError, http.client.HTTPException):  # URLError, a timeout, a reset
        raise _refused("network_error") from None
    if declared is not None and len(data) < min(declared, _MAX_ANSWER_BYTES + 1):
        raise _refused("network_error")  # read(n) hands back a body cut off short of its length without a word
    return answer.status, data


def _declared_length(answer) -> int | None:
    try:
        return int(answer.headers.get("Content-Length", ""))
    except ValueError:
        return None


def _json_object(data: bytes) -> dict | None:
    """``data`` as a JSON object, or None for anything else, an answer too long to be the service's included."""
    if len(data) > _MAX_ANSWER_BYTES:
        return None
    try:
        answer = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, or nested past the parser's depth
        return None
    return answer if isinstance(answer, dict) else None


def _ticket(answer: dict | None) -> Ticket | None:
    """The Ticket a 200 carries, or None when it doesn't carry one. A service with no download limit sends no
    max_downloads."""
    if answer is None:
        return None
    url, filename, masked = (answer.get(key) for key in ("package_url", "filename", "email_masked"))
    expires_in, count, limit = (answer.get(key) for key in ("expires_in", "download_count", "max_downloads"))
    if not (isinstance(url, str) and url and isinstance(filename, str) and isinstance(masked, str)
            and _is_count(expires_in) and _is_count(count) and (limit is None or _is_count(limit))):
        return None
    return Ticket(url, expires_in, filename, count, limit, masked)


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _copy(answer: http.client.HTTPResponse, out, cap: int, budget: _Budget) -> int:
    """Copy ``answer``'s body to ``out`` in chunks, counting the bytes, and stop at the first byte past ``cap``. The
    budget is checked before each chunk, so a fetch its caller stopped, or one past its deadline, goes no further."""
    written = 0
    while True:
        budget.check()
        try:
            chunk = answer.read(min(_CHUNK, cap - written + 1))
        except (OSError, http.client.HTTPException) as e:  # a timeout, a reset, a chunk cut off
            raise budget.lost(e) from None
        if not chunk:
            return written
        written += len(chunk)
        if written > cap:
            raise _refused("too_big")
        out.write(chunk)


def _discard(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        log.warning("A partial download could not be removed")
