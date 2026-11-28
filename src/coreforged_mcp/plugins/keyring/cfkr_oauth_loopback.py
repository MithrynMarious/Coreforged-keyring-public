"""OAuth installed-app loopback: consent in the browser, refresh token to the ring.

The flow a Desktop OAuth client runs (RFC 8252), cut to what a KeyRing needs:

- A listener on 127.0.0.1, on a port the OS picks. It answers exactly one HTTP request and
  then closes; a timeout ends it when no answer comes. A connection that sends nothing is
  dropped, not counted.
- A random ``state`` the answer must carry back, and PKCE with S256: the code Google returns
  is useless without the verifier, which never leaves this process.
- The code goes to the token endpoint with the client's ID and secret, over the KeyRing's
  no-redirect opener (safe_http). The endpoint must be https on the host the client secret
  is declared for, or nothing is sent.
- Nothing here prints, logs or returns the code, the verifier or the client secret, and the
  only token returned is the refresh token, which the caller stores. The handler's request
  log is silenced, because the request line carries the code.

What is provider-specific (endpoints, scope, extra parameters) comes from the caller, so the
same flow can serve another provider later. Google Ads is the first (adapters/cfkr_google_ads.py).

The refresh grant sits beside the code exchange and keeps its guards: it trades the
stored refresh token for a short-lived access token, https to the declared token host only,
over the same no-redirect opener, and a refusal is reported by Google's error code alone.

The JWT-bearer grant keeps the same guards for a service account's key: the
KeyRing signs an assertion with the key in this process, and only the assertion goes to the
token endpoint. The key never leaves, and the access token comes back to the caller alone.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets
import socket
import socketserver
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from typing import Callable

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)

from cfkr_safe_http import safe_urlopen  # noqa: E402  (no-follow opener: a secret never chases a redirect)

LOOPBACK = "127.0.0.1"
_POLL_SECONDS = 0.5  # how often the wait loop wakes, so Ctrl+C is answered promptly
_CONNECTION_TIMEOUT = 10  # a connection that sends no request line in this long is dropped
_MAX_FIELDS = 50
_ERROR_CODE = re.compile(r"[a-z_]{1,64}")


class FlowError(Exception):
    """The flow stopped. The message never carries a code, verifier, secret or token."""


class NoAnswer(FlowError):
    """Nothing came back from the browser before the time ran out. A FlowError like any other, named so the flow can
    offer the person the pasted-address route instead of ending."""


class ConsentRefused(FlowError):
    """Google answered the consent with an error instead of a code. ``error`` is Google's own code (a short name such as
    access_denied, or "an error" when it was not a name). ``owner_cancelled`` is True for access_denied: the person chose
    Cancel on Google's consent page, which comes only after a sign-in that worked."""

    def __init__(self, message: str, error: str):
        super().__init__(message)
        self.error = error
        self.owner_cancelled = error == "access_denied"


class TokenRefused(FlowError):
    """The token endpoint gave no usable access token. ``error`` names why, and neither
    it nor the message ever carries a value: Google's OAuth error code (invalid_grant,
    invalid_client, ...), 'HTTP <status>' when it answered an error or a redirect without one,
    'unusable_answer' when a 200 held no usable token, or the failure's class name when no
    answer came."""

    def __init__(self, message: str, error: str):
        super().__init__(message)
        self.error = error


@dataclass(frozen=True)
class Provider:
    name: str
    auth_endpoint: str
    token_endpoint: str
    token_host: str  # the one host the client secret is declared for
    scope: str
    extra_auth_params: tuple = ()  # ((name, value), ...) added to the consent URL


@dataclass(frozen=True)
class Grant:
    refresh_token: str = field(repr=False)
    refresh_token_expires_in: int | None = None
    granted_scope: str = ""


@dataclass(frozen=True)
class AccessToken:
    token: str = field(repr=False)
    expires_in: int = 0  # seconds Google gave it; 0 when the answer carried no usable lifetime


def open_browser(url: str) -> bool:
    """Open ``url`` in the default browser; False when none could be started, or when no window may open (a switch, a
    test
    run, a home folder that isn't the account's own: cfmcp_window_guard). A seam, so a
    test can stand in for the browser and for Google's consent page."""
    try:
        from coreforged_mcp import cfmcp_window_guard
        if cfmcp_window_guard.why_not("oauth.open_browser", "browser"):
            return False
        return bool(webbrowser.open(url, new=1, autoraise=True))
    except Exception:
        return False


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge). The verifier is 86 URL-safe characters (RFC 7636: 43-128)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def consent_url(provider: Provider, client_id: str, redirect_uri: str, state: str, challenge: str,
                login_hint: str | None = None) -> str:
    query = [("client_id", client_id), ("redirect_uri", redirect_uri), ("response_type", "code"),
             ("scope", provider.scope), ("state", state), ("code_challenge", challenge),
             ("code_challenge_method", "S256"), *provider.extra_auth_params]
    if login_hint:  # opens Google's page on the account the person named, so a second account isn't signed in by mistake
        query.append(("login_hint", login_hint))
    return f"{provider.auth_endpoint}?{urllib.parse.urlencode(query)}"


_PAGE_OK = ("<!doctype html><meta charset=\"utf-8\"><title>KeyRing</title>"
            "<p>KeyRing has Google's answer. You can close this tab and go back to your terminal.</p>"
            ).encode("utf-8")
_PAGE_REFUSED = ("<!doctype html><meta charset=\"utf-8\"><title>KeyRing</title>"
                 "<p>KeyRing could not use this answer. Your terminal says what to do next.</p>"
                 ).encode("utf-8")


class _Handler(http.server.BaseHTTPRequestHandler):
    server_version = "KeyRing"
    sys_version = ""
    timeout = _CONNECTION_TIMEOUT

    def log_message(self, format, *args):  # noqa: A002 - the stdlib's signature
        """Silenced. The default writes the request line, which carries the code, to stderr."""

    def handle_one_request(self):
        try:
            self.raw_requestline = self.rfile.readline(65537)
        except OSError:  # includes a connection that timed out before sending anything
            self.close_connection = True
            return
        if not self.raw_requestline:
            # A connection that closed without asking anything (a browser's preconnect) is
            # not the answer; the listener keeps waiting for it.
            self.close_connection = True
            return
        # From here on this is the one request the listener answers; nothing after it is read.
        self.close_connection = True
        self.server.answered = True
        if len(self.raw_requestline) > 65536 or not self.parse_request():
            self.server.outcome = ("error", "the browser's answer was not a well-formed request")
            return
        if self.command != "GET":
            self._finish(405, "error", "the browser's answer was not a GET request")
            return
        self._answer()

    def _answer(self):
        server = self.server
        parts = urllib.parse.urlsplit(self.path)
        if parts.path != "/":
            return self._finish(404, "error", "the browser's answer came to the wrong path")
        if self.headers.get("Host", "") != f"{LOOPBACK}:{server.port}":
            return self._finish(400, "error", "the browser's answer named another host")
        try:
            pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True,
                                           max_num_fields=_MAX_FIELDS)
        except ValueError:
            return self._finish(400, "error", "the browser's answer could not be read")
        params: dict[str, str] = {}
        for key, value in pairs:
            if key in params:
                return self._finish(400, "error", "the browser's answer repeated a parameter")
            params[key] = value
        state = params.get("state", "")
        if not hmac.compare_digest(state.encode("utf-8"), server.expected_state.encode("ascii")):
            return self._finish(400, "error",
                                "the browser's answer did not carry this run's state, so it was refused")
        if "error" in params:
            shown = params["error"] if _ERROR_CODE.fullmatch(params["error"]) else "an error"
            server.refused = shown
            return self._finish(200, "error", f"Google answered '{shown}' instead of a code")
        code = params.get("code", "")
        if not code:
            return self._finish(400, "error", "the browser's answer carried no code")
        self._finish(200, "code", code)

    def _finish(self, status: int, kind: str, value: str):
        self.server.outcome = (kind, value)
        body = _PAGE_OK if kind == "code" else _PAGE_REFUSED
        try:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass


class _Listener(socketserver.TCPServer):
    """One loopback listener for one answer."""

    # SO_REUSEADDR would let another socket share the port on Windows; the port is claimed
    # exclusively instead (server_bind), so no other process can bind it and take the answer.
    allow_reuse_address = False

    def __init__(self, expected_state: str):
        self.expected_state = expected_state
        self.answered = False
        self.outcome: tuple[str, str] | None = None
        self.refused: str | None = None  # Google's own error code, when its answer was an error
        super().__init__((LOOPBACK, 0), _Handler)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def verify_request(self, request, client_address) -> bool:
        return client_address[0] == LOOPBACK

    def handle_error(self, request, client_address):
        # The default prints a traceback to stderr, and a traceback can quote the request.
        if self.answered and self.outcome is None:
            self.outcome = ("error", "the browser's answer could not be handled")


def wait_for_code(listener: _Listener, deadline: float) -> str:
    """The code from the one request the listener answers, or FlowError."""
    while not listener.answered:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise NoAnswer("no answer came back from the browser in time")
        listener.timeout = min(_POLL_SECONDS, remaining)
        listener.handle_request()
    kind, value = listener.outcome or ("error", "the browser's answer could not be read")
    if kind != "code":
        if listener.refused is not None:
            raise ConsentRefused(value, listener.refused)
        raise FlowError(value)
    return value


def _oauth_error_name(err: urllib.error.HTTPError) -> str:
    try:
        payload = json.loads(err.read(4096).decode("utf-8", errors="replace"))
        name = payload.get("error") if isinstance(payload, dict) else None
    except Exception:
        name = None
    return name if isinstance(name, str) and _ERROR_CODE.fullmatch(name) else f"HTTP {err.code}"


def _undeclared_token_endpoint(provider: Provider) -> str | None:
    """Why nothing may be sent to the provider's token endpoint, or None. It must be https on
    the one host the client secret is declared for."""
    parts = urllib.parse.urlsplit(provider.token_endpoint)
    if parts.scheme != "https" or (parts.hostname or "").lower() != provider.token_host.lower():
        return (f"the token endpoint is not on https://{provider.token_host}, the one host "
                "the client secret is declared for, so nothing was sent")
    return None


def exchange_code(provider: Provider, client_id: str, client_secret: str, code: str,
                  verifier: str, redirect_uri: str) -> Grant:
    """Trade the code for a refresh token at the provider's token endpoint."""
    refusal = _undeclared_token_endpoint(provider)
    if refusal:
        raise FlowError(refusal)
    data = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
    }).encode("ascii")
    req = urllib.request.Request(provider.token_endpoint, data=data, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with safe_urlopen(req, timeout=30) as resp:
            if 300 <= resp.status < 400:
                raise FlowError("the token endpoint answered with a redirect, which was not followed")
            payload = json.loads(resp.read().decode("utf-8"))
    except FlowError:
        raise
    except urllib.error.HTTPError as e:
        raise FlowError(f"Google refused the exchange ({_oauth_error_name(e)})") from None
    except Exception as e:
        # Never str(e): an error from the request can quote what was sent.
        raise FlowError(f"the exchange failed ({type(e).__name__})") from None

    if not isinstance(payload, dict):
        raise FlowError("the token endpoint's answer was not a JSON object")
    refresh = payload.get("refresh_token")
    if not isinstance(refresh, str) or not refresh.strip():
        raise FlowError("Google returned no refresh token. Run the flow again; it asks for "
                        "consent each time, which is when Google issues one")
    scope = payload.get("scope")
    if isinstance(scope, str) and provider.scope not in scope.split():
        raise FlowError(f"the consent did not include {provider.scope}, so the token "
                        f"would not work for {provider.name}")
    lifetime = payload.get("refresh_token_expires_in")
    if isinstance(lifetime, str) and lifetime.isdigit():
        lifetime = int(lifetime)
    if isinstance(lifetime, bool) or not isinstance(lifetime, int) or lifetime <= 0:
        lifetime = None
    return Grant(refresh_token=refresh, refresh_token_expires_in=lifetime,
                 granted_scope=scope if isinstance(scope, str) else "")


_ACCESS_TOKEN = re.compile(r"[\x21-\x7e]{10,4096}")  # one line of printable text, as Google sends
_LIFETIME = re.compile(r"[0-9]{1,9}")
_MAX_LIFETIME = 24 * 3600  # a longer expires_in is read as a day


def refresh_access_token(provider: Provider, client_id: str, client_secret: str,
                         refresh_token: str) -> AccessToken:
    """Trade the refresh token for a short-lived access token at the provider's token endpoint
    (RFC 6749 section 6), with exchange_code's guards. Nothing here keeps, prints or logs a
    token; a refusal raises TokenRefused."""
    refusal = _undeclared_token_endpoint(provider)
    if refusal:
        raise TokenRefused(refusal, "undeclared_token_host")
    data = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
        "client_secret": client_secret,
    }).encode("ascii")
    req = urllib.request.Request(provider.token_endpoint, data=data, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with safe_urlopen(req, timeout=30) as resp:
            if 300 <= resp.status < 400:
                raise TokenRefused("the token endpoint answered with a redirect, which was not "
                                   "followed", f"HTTP {resp.status}")
            raw = resp.read()
    except FlowError:
        raise
    except urllib.error.HTTPError as e:
        name = _oauth_error_name(e)
        raise TokenRefused(f"Google refused the token refresh ({name})", name) from None
    except Exception as e:
        # Never str(e): an error from the request can quote what was sent.
        raise TokenRefused(f"the token refresh failed ({type(e).__name__})",
                           type(e).__name__) from None

    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError:  # not UTF-8, or not JSON: an answer, but not one with a token
        payload = None
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not _ACCESS_TOKEN.fullmatch(token):
        raise TokenRefused("the token endpoint's answer held no usable access token",
                           "unusable_answer")
    lifetime = payload.get("expires_in")
    if isinstance(lifetime, str) and _LIFETIME.fullmatch(lifetime):
        lifetime = int(lifetime)
    if isinstance(lifetime, bool) or not isinstance(lifetime, int) or lifetime <= 0:
        lifetime = 0
    return AccessToken(token=token, expires_in=min(lifetime, _MAX_LIFETIME))


_ASSERTION_LIFETIME = 3600  # seconds; Google takes an assertion good for an hour at most
_JWT_BEARER = "urn:ietf:params:oauth:grant-type:jwt-bearer"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def service_account_assertion(client_email: str, private_key_pem: str, scope: str, audience: str,
                              now: int | None = None) -> str:
    """A JWT assertion for the JWT-bearer grant (RFC 7523), signed RS256 with a service account's
    key. Its claims are the ones Google's token endpoint reads: iss and sub (the account), scope,
    aud (the token endpoint) and an hour from iat to exp. The scope and the audience come from
    the KeyRing's declarations, never from a caller. Nothing here prints, logs or returns the
    key. A key that can't sign raises TokenRefused('unusable_key'), with no part of the key."""
    issued = int(time.time()) if now is None else int(now)
    header = {"alg": "RS256", "typ": "JWT"}
    claims = {"iss": client_email, "sub": client_email, "scope": scope, "aud": audience,
              "iat": issued, "exp": issued + _ASSERTION_LIFETIME}
    signing_input = ".".join(_b64url(json.dumps(part, separators=(",", ":")).encode("utf-8"))
                             for part in (header, claims)).encode("ascii")
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
    except ImportError:
        raise TokenRefused("the cryptography package is missing, so no assertion could be signed",
                           "ImportError") from None
    try:
        key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise ValueError("not an RSA key")
        signature = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    except Exception:
        # Never the exception's text: an error from parsing a key can quote the key.
        raise TokenRefused("the service account's key on the ring could not sign an assertion",
                           "unusable_key") from None
    return signing_input.decode("ascii") + "." + _b64url(signature)


def jwt_bearer_access_token(provider: Provider, assertion: str) -> AccessToken:
    """Trade a signed assertion for a short-lived access token at the provider's token endpoint
    (RFC 7523 section 2.1), with refresh_access_token's guards: https to the declared token host
    only, over the no-redirect opener, and a refusal reported by Google's error code alone. Only
    the assertion travels, never the key that signed it. Nothing here keeps, prints or logs a
    token; a refusal raises TokenRefused."""
    refusal = _undeclared_token_endpoint(provider)
    if refusal:
        raise TokenRefused(refusal, "undeclared_token_host")
    data = urllib.parse.urlencode({"grant_type": _JWT_BEARER, "assertion": assertion}).encode("ascii")
    req = urllib.request.Request(provider.token_endpoint, data=data, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with safe_urlopen(req, timeout=30) as resp:
            if 300 <= resp.status < 400:
                raise TokenRefused("the token endpoint answered with a redirect, which was not "
                                   "followed", f"HTTP {resp.status}")
            raw = resp.read()
    except FlowError:
        raise
    except urllib.error.HTTPError as e:
        name = _oauth_error_name(e)
        raise TokenRefused(f"Google refused the service account's assertion ({name})", name) from None
    except Exception as e:
        # Never str(e): an error from the request can quote what was sent.
        raise TokenRefused(f"the token request failed ({type(e).__name__})",
                           type(e).__name__) from None

    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError:  # not UTF-8, or not JSON: an answer, but not one with a token
        payload = None
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not _ACCESS_TOKEN.fullmatch(token):
        raise TokenRefused("the token endpoint's answer held no usable access token",
                           "unusable_answer")
    lifetime = payload.get("expires_in")
    if isinstance(lifetime, str) and _LIFETIME.fullmatch(lifetime):
        lifetime = int(lifetime)
    if isinstance(lifetime, bool) or not isinstance(lifetime, int) or lifetime <= 0:
        lifetime = 0
    return AccessToken(token=token, expires_in=min(lifetime, _MAX_LIFETIME))


def code_from_pasted_address(text: str, expected_state: str, expected_port: int | None = None) -> str:
    """The code in the address a person copied from a browser's address bar after the consent, or FlowError.

    A browser on another computer follows Google's redirect to that computer's own 127.0.0.1, where nothing listens, so
    its page says it can't be reached. The address it ended on still holds the answer, and pasting it here is the same
    answer the listener would have taken: it must be on 127.0.0.1 or localhost at the port the redirect named, and carry this run's state. The checks
    are the listener's. What was pasted is never printed, logged or returned in a message, and only the code leaves."""
    text = (text or "").strip().strip("\"'<>")
    if not text:
        raise FlowError("no address was pasted")
    if "://" not in text:
        text = "http://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True,
                                       max_num_fields=_MAX_FIELDS)
    except ValueError:
        raise FlowError("what was pasted is not an address with Google's answer in it") from None
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in (LOOPBACK, "localhost"):
        raise FlowError("what was pasted is not the address the browser ended on after the consent "
                        "(it starts http://127.0.0.1)")
    try:
        port = parts.port
    except ValueError:
        port = None
    if expected_port is not None and port != expected_port:
        raise FlowError("the pasted address is not the one this sign-in's redirect named (its port differs), so it was "
                        "refused")
    params: dict[str, str] = {}
    for key, value in pairs:
        if key in params:
            raise FlowError("the pasted address repeated a parameter")
        params[key] = value
    state = params.get("state", "")
    if not hmac.compare_digest(state.encode("utf-8"), expected_state.encode("ascii")):
        raise FlowError("the pasted address did not carry this run's state, so it was refused (it may be from "
                        "an earlier sign-in)")
    if "error" in params:
        shown = params["error"] if _ERROR_CODE.fullmatch(params["error"]) else "an error"
        raise ConsentRefused(f"Google answered '{shown}' instead of a code", shown)
    code = params.get("code", "")
    if not code:
        raise FlowError("the pasted address carried no code")
    return code


def run(provider: Provider, client_id: str, client_secret: str, *, timeout: float,
        present: Callable[[str, int], None], login_hint: str | None = None, paste_only: bool = False,
        read_paste: Callable[[], str | None] | None = None) -> Grant:
    """Run the consent and return the grant. ``present(url, port)`` shows the consent page
    to the person at the terminal: it opens the browser or prints the address.

    The answer comes back one of two ways. A browser on this computer follows Google's redirect to the listener here. A
    browser on another computer (a virtual machine's host, a remote desktop) follows it to that computer's own
    127.0.0.1, but the address it ends on still holds the answer, and ``read_paste`` is how the person hands it back: it
    is asked when no answer has come in time or the person pressed Ctrl+C, and straight away with ``paste_only``. It
    returns the pasted text, or None for none. The same state, challenge and verifier serve both routes, so it is one
    sign-in. With no ``read_paste`` the flow ends as it always did. ``login_hint`` names the account Google opens on."""
    state = secrets.token_urlsafe(32)
    verifier, challenge = pkce_pair()
    listener = _Listener(state)
    try:
        redirect_uri = f"http://{LOOPBACK}:{listener.port}/"
        deadline = time.monotonic() + timeout
        present(consent_url(provider, client_id, redirect_uri, state, challenge, login_hint), listener.port)
        code = None
        stopped: BaseException | None = None
        if not paste_only:
            try:
                code = wait_for_code(listener, deadline)
            except (NoAnswer, KeyboardInterrupt) as e:
                if read_paste is None:
                    raise
                stopped = e
        if code is None:
            pasted = read_paste() if read_paste is not None else None
            if not (pasted or "").strip():
                if stopped is not None:
                    raise stopped
                raise FlowError("no address was pasted")
            code = code_from_pasted_address(pasted, state, listener.port)
    finally:
        listener.server_close()
    return exchange_code(provider, client_id, client_secret, code, verifier, redirect_uri)
