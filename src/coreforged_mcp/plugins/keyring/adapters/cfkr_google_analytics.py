"""GA4, Search Console and PageSpeed on the KeyRing: DAM's three names, and where each may go (BIAB-261 S-45).

Each name is declared here once, the way adapters/cfkr_google_ads.py declares the Google Ads names: its
service label, the one host it may be sent to, where on that request it travels, and the check its
value must pass before it is stored. Intake binds a name by this table, never by how the name is
spelled. The DAM route in cfkr_server.py reads the same table.

The two credential names hold a Google Cloud service-account key, and the key never leaves the
KeyRing. The route signs a JWT assertion with it, trades the assertion at TOKEN_ENDPOINT for a
short-lived access token with the one read-only scope its service is fixed to (SCOPES), and sends
only that token, only to the service's host. The PageSpeed key goes only in the key query
parameter of a runPagespeed request. The hosts are the ones DAM has always called.

This module holds names, hosts, scopes, request shapes and checks. It never reads, prints or sends
a value, and a check's refusal says what was expected, never what was received.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable

SERVICE_GA4 = "ga4"
SERVICE_GSC = "search-console"
SERVICE_PAGESPEED = "pagespeed"
SERVICES = (SERVICE_GA4, SERVICE_GSC, SERVICE_PAGESPEED)

TOKEN_HOST = "oauth2.googleapis.com"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GA4_HOST = "analyticsdata.googleapis.com"
# GA4's Admin API, where one GA4 request goes (SHAPE_BASES), under GA4's own read-only scope.
GA4_ADMIN_HOST = "analyticsadmin.googleapis.com"
# Search Console (webmasters/v3) and PageSpeed Insights (pagespeedonline/v5) share this host.
GOOGLEAPIS_HOST = "www.googleapis.com"
BASES = {
    SERVICE_GA4: f"https://{GA4_HOST}/",
    SERVICE_GSC: f"https://{GOOGLEAPIS_HOST}/",
    SERVICE_PAGESPEED: f"https://{GOOGLEAPIS_HOST}/",
}

GA4_CREDENTIALS = "cf-ga4-credentials"
GSC_CREDENTIALS = "cf-gsc-credentials"
PAGESPEED_KEY = "cf-pagespeed-api-key"

# The one scope each minting service is fixed to: the narrowest read-only scope DAM has used. A
# caller never names or widens it. Scopes don't nest, so each service mints its own token.
SCOPES = {
    SERVICE_GA4: "https://www.googleapis.com/auth/analytics.readonly",
    SERVICE_GSC: "https://www.googleapis.com/auth/webmasters.readonly",
}

# The names each service takes. Search Console also takes the GA4 credential: one service
# account usually covers both, and DAM falls back to it when there is no separate one.
SERVICE_NAMES = {
    SERVICE_GA4: (GA4_CREDENTIALS,),
    SERVICE_GSC: (GSC_CREDENTIALS, GA4_CREDENTIALS),
    SERVICE_PAGESPEED: (PAGESPEED_KEY,),
}

# The only requests the KeyRing sends for DAM: (service, method, the whole endpoint, the shape it
# is refused, shown and ledgered by). All five only read. An agent can call the KeyRing's tool
# directly, so this list, not DAM's own copy of it, is what keeps these requests read-only.
_PROPERTY = r"[0-9]{1,20}"
# One path segment: the site URL percent-encoded whole, as urllib.parse.quote(site, safe="") writes
# it. cfkr_server.py also checks what the segment decodes to.
_SITE = r"(?P<site>(?:[A-Za-z0-9._~-]|%[0-9A-F]{2}){1,2048})"
READ_ONLY = (
    (SERVICE_GA4, "POST", re.compile(rf"v1beta/properties/{_PROPERTY}:runReport"),
     "v1beta/properties/{property}:runReport"),
    (SERVICE_GA4, "POST", re.compile(rf"v1beta/properties/{_PROPERTY}:runRealtimeReport"),
     "v1beta/properties/{property}:runRealtimeReport"),
    (SERVICE_GA4, "GET", re.compile(rf"v1beta/properties/{_PROPERTY}/dataStreams"),
     "v1beta/properties/{property}/dataStreams"),
    (SERVICE_GSC, "POST", re.compile(rf"webmasters/v3/sites/{_SITE}/searchAnalytics/query"),
     "webmasters/v3/sites/{site}/searchAnalytics/query"),
    (SERVICE_GSC, "GET", re.compile(rf"webmasters/v3/sites/{_SITE}/sitemaps"),
     "webmasters/v3/sites/{site}/sitemaps"),
    (SERVICE_PAGESPEED, "GET", re.compile(r"pagespeedonline/v5/runPagespeed"),
     "pagespeedonline/v5/runPagespeed"),
)
# The one request that goes to another host than its service's BASES: a GA4 property's data streams, on the Admin
# API, which DAM reads to learn the websites a property measures. The same bearer, with GA4's scope, goes with it.
SHAPE_BASES = {"v1beta/properties/{property}/dataStreams": f"https://{GA4_ADMIN_HOST}/"}

# A decoded site: a Domain property, or a URL-prefix property with no query, fragment or user.
SITE_URL = re.compile(r"sc-domain:[A-Za-z0-9.-]{1,253}|https?://[^\s/?#@]{1,253}(?:/[^\s?#]*)?")

# PageSpeed's query: the page and how to audit it. The KeyRing adds the key itself.
PAGESPEED_PARAMS = ("url", "strategy", "category")
PAGESPEED_STRATEGIES = ("mobile", "desktop")
PAGESPEED_CATEGORIES = ("performance", "accessibility", "best-practices", "seo")
PAGE_URL = re.compile(r"https?://[\x21-\x7e]{1,2040}")
# The User-Agent DAM's dysfunction scan sent to PageSpeed before the KeyRing built its requests
# (DAM 0.1.4). The KeyRing sends it on every PageSpeed request: the scan's and the audit's.
PAGESPEED_USER_AGENT = "CoreforgedMCP-DAM/0.1 (product-scan)"


class ValueRejected(ValueError):
    """A value failed its check. The message says what was expected, never what was received."""


@dataclass(frozen=True)
class Declared:
    name: str
    service: str
    host: str
    destination: str  # where on a request to `host` the value, or what the KeyRing makes of it, travels
    validate: Callable[[str], str]  # returns the value to store, or raises ValueRejected
    typed: bool  # False: only a KeyRing flow writes it; intake refuses it from a prompt or a file
    label: str  # what the person at the prompt is asked for

    @property
    def hosts(self) -> list[str]:
        return [self.host]


_EMAIL = re.compile(r"[^@\s]{1,128}@[A-Za-z0-9.-]{1,253}")
_PEM_PRIVATE_KEY = re.compile(r"-----BEGIN (?:RSA )?PRIVATE KEY-----")


def _service_account(value: str) -> str:
    expected = ("expected a Google Cloud service account's JSON key as Cloud Console downloads it: one "
                "object with \"type\": \"service_account\", a client_email and a private_key.")
    try:
        doc = json.loads(value.strip().lstrip("\ufeff"))
    except ValueError:
        raise ValueRejected(expected) from None
    if not isinstance(doc, dict):
        raise ValueRejected(expected)
    if doc.get("type") == "authorized_user" or "refresh_token" in doc:
        raise ValueRejected(
            "this is an OAuth user credential (it holds a refresh token), and the KeyRing mints GA4 "
            "and Search Console tokens only from a service account's key. Create a JSON key for a "
            "service account in Google Cloud Console (DAM journey step 5) and add that instead.")
    if "installed" in doc or "web" in doc:
        raise ValueRejected(
            "this is an OAuth client's JSON, not a key. DAM needs a service account's JSON key: Google "
            "Cloud Console, IAM & Admin, Service Accounts, Keys, Add key, JSON.")
    email, key = doc.get("client_email"), doc.get("private_key")
    if (doc.get("type") != "service_account" or not (isinstance(email, str) and _EMAIL.fullmatch(email))
            or not (isinstance(key, str) and _PEM_PRIVATE_KEY.search(key))):
        raise ValueRejected(expected)
    return json.dumps(doc, separators=(",", ":"))


_API_KEY = re.compile(r"[A-Za-z0-9_-]{20,128}")


def _api_key(value: str) -> str:
    key = value.strip() if isinstance(value, str) else ""
    if not _API_KEY.fullmatch(key):
        raise ValueRejected("expected a Google Cloud API key as Cloud Console shows it: one word of "
                            "letters, digits, '-' and '_', usually starting with AIza.")
    return key


_MINTED = ("a JWT assertion the KeyRing signs with it, in the token endpoint's form body; the key "
           "itself is never sent, and only the token minted from it reaches the API host")

DECLARED: dict[str, Declared] = {d.name: d for d in (
    Declared(GA4_CREDENTIALS, SERVICE_GA4, TOKEN_HOST, _MINTED, _service_account, True,
             "the service account's JSON key (one line; --from-file takes the file as downloaded)"),
    Declared(GSC_CREDENTIALS, SERVICE_GSC, TOKEN_HOST, _MINTED, _service_account, True,
             "the service account's JSON key (one line; --from-file takes the file as downloaded)"),
    Declared(PAGESPEED_KEY, SERVICE_PAGESPEED, GOOGLEAPIS_HOST,
             "the key query parameter of a PageSpeed Insights runPagespeed request",
             _api_key, True, "the PageSpeed Insights API key"),
)}

RETIRED: dict[str, str] = {}


def declared(name: str) -> Declared | None:
    """The declaration for ``name``, exactly as spelled; None for any other name."""
    return DECLARED.get(name)


def services_for(name: str) -> tuple[str, ...]:
    """The services that take ``name``, in SERVICES order."""
    return tuple(s for s in SERVICES if name in SERVICE_NAMES[s])
