"""One outbound HTTP door for credentialed keyring calls (KEYRING-220 S-65 r2).

The credential rides on the request's Authorization header. Python's default
redirect handler re-sends those headers to a 3xx target on any host, so a redirect
from a bound, SSRF-checked host would carry the credential somewhere no check saw.

``safe_urlopen`` uses an opener that does not follow redirects: a 3xx is returned
to the caller, so the credential only ever reaches the approved host.
"""
from __future__ import annotations

import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

    def http_error_301(self, req, fp, code, msg, headers):
        return fp

    http_error_302 = http_error_303 = http_error_307 = http_error_308 = http_error_301


_opener = urllib.request.build_opener(_NoRedirect)


def safe_urlopen(req, timeout: int = 30):
    """Open ``req`` without following redirects. Use for every credentialed call."""
    return _opener.open(req, timeout=timeout)


def redirect_location(resp) -> str | None:
    try:
        return resp.headers.get("Location")
    except Exception:
        return None
