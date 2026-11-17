"""One outbound HTTP door for credentialed keyring calls.

The credential rides on the request's Authorization header. Python's default
redirect handler re-sends those headers to a 3xx target on any host, so a redirect
from a bound, SSRF-checked host would carry the credential somewhere no check saw.

``safe_urlopen`` uses an opener that does not follow redirects: a 3xx is returned
to the caller, so the credential only ever reaches the approved host.

It also chooses whose list of trusted certificate authorities checks the service's
certificate (GW-07). A freshly installed Windows fills its root-certificate store on
demand: it adds a root the first time its own HTTPS programs need one, and Python
reads the store without ever causing that, so a host whose root isn't there yet
fails with "unable to get local issuer certificate". So each request is checked
by the operating system itself where the ``truststore`` package is installed, which
makes Windows fetch a missing root as it does for its own programs; otherwise by the
system's store with the ``certifi`` bundle added; otherwise by the system's store
alone. The opener is built for each request, never at import: a context built once
keeps the certificates loaded when the gateway started, which is why a fix made while
the gateway ran still needed a restart.

The context is made for each request for a second reason, and it is never cached, shared between requests, or
handed to another thread (CipherWard's review, 2026-11-17). On Windows and macOS, while a handshake runs, truststore
0.10.1 turns the context's verification off, then puts back the values it saved, with no lock (``_configure_context``
in truststore/_windows.py, lines 558 to 567, and in truststore/_macos.py, lines 368 to 377). If two handshakes overlap
on one context, the second can save the first's "off" and restore it last, which leaves the context unverified for
every request after.
"""
from __future__ import annotations

import ssl
import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

    def http_error_301(self, req, fp, code, msg, headers):
        return fp

    http_error_302 = http_error_303 = http_error_307 = http_error_308 = http_error_301


def _tls_context() -> ssl.SSLContext:
    """The context that checks the service's certificate for one request: the operating system's own verifier
    (truststore) when it can be had, else the system's store plus certifi's bundle, else the system's store."""
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:  # not installed, or not usable on this Python: the next best store
        pass
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(cafile=certifi.where())
    except Exception:  # no certifi, or a bundle that can't be read: the system's own roots stand
        pass
    return context


def _build_opener() -> urllib.request.OpenerDirector:
    """An opener that follows no redirect and checks certificates with a context made now, for one request alone.
    Never cache the context or the opener, or share one between threads (the module's docstring says why)."""
    return urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_tls_context()))


class _PerRequestOpener:
    """Stands where the module's one opener stood: ``open`` builds the opener it uses, each time it is called."""

    def open(self, req, timeout=30):
        return _build_opener().open(req, timeout=timeout)


_opener = _PerRequestOpener()


def safe_urlopen(req, timeout: int = 30):
    """Open ``req`` without following redirects. Use for every credentialed call."""
    return _opener.open(req, timeout=timeout)


def is_certificate_error(error: BaseException) -> bool:
    """Whether ``error`` is a service's certificate that couldn't be verified: the SSL error itself, or the URLError
    urllib raises around it. A caller says so in plain words instead of naming only the exception's type."""
    return (isinstance(error, ssl.SSLCertVerificationError)
            or isinstance(getattr(error, "reason", None), ssl.SSLCertVerificationError))


def redirect_location(resp) -> str | None:
    try:
        return resp.headers.get("Location")
    except Exception:
        return None
