"""Google Ads on the KeyRing: the five names, and where each one may go (KEYRING-220 S-70/S-71).

Each name is declared here once, with its service label, the one host it may be sent to,
where on that request it travels, and the check its value must pass before it is stored.
Intake binds a name by this table, never by how the name is spelled: a name that is not
listed here gets no Google Ads binding, whatever its prefix. S-72's request path is meant
to read the same table, so the destinations below are the contract it builds on.

This module holds names, hosts and checks. It never reads, prints or sends a value, and a
check's refusal says what was expected, never what was received.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable

SERVICE_ADS = "google-ads"
SERVICE_OAUTH = "google-oauth"

ADS_HOST = "googleads.googleapis.com"
TOKEN_HOST = "oauth2.googleapis.com"

# The OAuth installed-app flow (S-71). The client secret goes only to TOKEN_ENDPOINT, whose
# host must be the one the client is declared for (oauth_loopback refuses anything else).
AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
ADS_SCOPE = "https://www.googleapis.com/auth/adwords"
# offline: Google returns a refresh token. consent: it returns one on every run, not only the
# first, so a re-run always has a fresh token to replace the stored one with.
EXTRA_AUTH_PARAMS = (("access_type", "offline"), ("prompt", "consent"))

DEVELOPER_TOKEN = "cf-gads-developer-token"
LOGIN_CUSTOMER_ID = "cf-gads-login-customer-id"
CUSTOMER_ID = "cf-gads-customer-id"
OAUTH_CLIENT = "cf-gads-oauth-client"
REFRESH_TOKEN = "cf-gads-refresh-token"


class ValueRejected(ValueError):
    """A value failed its check. The message says what was expected, never what was received."""


@dataclass(frozen=True)
class Declared:
    name: str
    service: str
    host: str
    destination: str  # where on a request to `host` the value travels
    validate: Callable[[str], str]  # returns the value to store, or raises ValueRejected
    typed: bool  # False: only the OAuth flow writes it; intake refuses it from a prompt or a file
    label: str  # what the person at the prompt is asked for
    note: str = ""

    @property
    def hosts(self) -> list[str]:
        return [self.host]


# Separators people paste with an ID: spaces (plain and no-break) and dashes (ASCII and the
# Unicode hyphens and dashes). Nothing else is removed, so a stray letter still fails.
_ID_SEPARATORS = re.compile("[ \u00a0\\-\u2010-\u2015\u2212]")
_TEN_DIGITS = re.compile(r"[0-9]{10}")


def _customer_id(what: str) -> Callable[[str], str]:
    def check(value: str) -> str:
        digits = _ID_SEPARATORS.sub("", value.strip())
        if not _TEN_DIGITS.fullmatch(digits):
            raise ValueRejected(
                f"{what} is a 10-digit Google Ads customer ID, as the Ads UI shows it "
                "(123-456-7890); dashes and spaces are fine. What was entered is not one.")
        return digits
    return check


# Google: "a 22-character long alphanumeric string". '-' and '_' are allowed as a margin.
_DEVELOPER_TOKEN = re.compile(r"[A-Za-z0-9_-]{22}")


def _developer_token(value: str) -> str:
    token = value.strip()
    if not _DEVELOPER_TOKEN.fullmatch(token):
        raise ValueRejected(
            "a Google Ads developer token is 22 letters and digits on one line, with no spaces, "
            "as the API Center of a Google Ads manager account shows it. What was entered is not one.")
    return token


_GOOGLE_CLIENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.apps\.googleusercontent\.com")
_NO_SPACE = re.compile(r"[\x21-\x7e]+")


def _oauth_client(value: str) -> str:
    expected = ("expected the Desktop app OAuth client's JSON as Google Cloud Console downloads it: "
                "one object with an \"installed\" client that has a client_id and a client_secret.")
    try:
        doc = json.loads(value.strip().lstrip("\ufeff"))
    except ValueError:
        raise ValueRejected(expected) from None
    if not isinstance(doc, dict):
        raise ValueRejected(expected)
    if "web" in doc:
        raise ValueRejected(
            "this is a Web application client, and the loopback flow needs a Desktop app client. "
            "In Google Cloud Console, create an OAuth client of type Desktop app and use its JSON.")
    client = doc.get("installed")
    if not isinstance(client, dict):
        raise ValueRejected(expected)
    client_id, secret = client.get("client_id"), client.get("client_secret")
    if not (isinstance(client_id, str) and _GOOGLE_CLIENT_ID.fullmatch(client_id)):
        raise ValueRejected(expected + " Its client_id ends in .apps.googleusercontent.com.")
    if not (isinstance(secret, str) and _NO_SPACE.fullmatch(secret)):
        raise ValueRejected(expected)
    return json.dumps(doc, separators=(",", ":"))


_TOKEN_TEXT = re.compile(r"[\x21-\x7e]{10,4096}")


def _refresh_token(value: str) -> str:
    # Checked when the OAuth flow stores Google's answer; intake never offers this name a prompt.
    token = value.strip() if isinstance(value, str) else ""
    if not _TOKEN_TEXT.fullmatch(token):
        raise ValueRejected("Google's answer did not hold a usable refresh token "
                            "(one line of printable text).")
    return token


DECLARED: dict[str, Declared] = {d.name: d for d in (
    Declared(DEVELOPER_TOKEN, SERVICE_ADS, ADS_HOST, "the developer-token header",
             _developer_token, True, "the Google Ads developer token (22 characters)",
             note="Google sunset developer tokens on 2026-09-09: the API still accepts the "
                  "header but ignores it, and a future major version will reject it. Access "
                  "levels now come from the Google Cloud project that owns the OAuth client "
                  "(developers.google.com/google-ads/api/docs/api-policy/developer-token)."),
    Declared(LOGIN_CUSTOMER_ID, SERVICE_ADS, ADS_HOST, "the login-customer-id header",
             _customer_id("the manager (login) customer ID"), True,
             "the manager account's customer ID (10 digits)"),
    Declared(CUSTOMER_ID, SERVICE_ADS, ADS_HOST, "the request path (customers/{id})",
             _customer_id("the advertiser customer ID"), True,
             "the advertiser account's customer ID (10 digits)"),
    Declared(OAUTH_CLIENT, SERVICE_OAUTH, TOKEN_HOST, "the token endpoint's form body",
             _oauth_client, True, "the Desktop app OAuth client's JSON (one line)"),
    Declared(REFRESH_TOKEN, SERVICE_OAUTH, TOKEN_HOST, "the token endpoint's form body",
             _refresh_token, False, "the refresh token"),
)}


def declared(name: str) -> Declared | None:
    """The declaration for ``name``, exactly as spelled; None for any other name."""
    return DECLARED.get(name)
